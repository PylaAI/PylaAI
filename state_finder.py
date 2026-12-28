import os
import sys
import cv2
import numpy as np
import time
sys.path.append(os.path.abspath('/'))
from result_reader import read_place
from utils import load_toml_as_dict, config_bool

last_debug_print_time = 0.0
should_print_debug_info = False

orig_screen_width, orig_screen_height = 1920, 1080

states_path = r"./images/states/"

star_drops_path = r"./images/star_drop_types/"
images_with_star_drop = []
for file in os.listdir(star_drops_path):
    if "star_drop" in file:
        images_with_star_drop.append(file)

end_results_path = r"./images/end_results/"

region_data = load_toml_as_dict("./cfg/lobby_config.toml")['template_matching']
match_result_crop_region = region_data['match_result']


def is_template_in_region(image, template_path, region, threshold=None):
    if threshold is None:
        threshold = load_toml_as_dict("cfg/bot_config.toml").get("state_detection_confidence", 0.75)
    current_height, current_width = image.shape[:2]
    orig_x, orig_y, orig_width, orig_height = region
    width_ratio, height_ratio = current_width / orig_screen_width, current_height / orig_screen_height

    new_x, new_y = int(orig_x * width_ratio), int(orig_y * height_ratio)
    new_width, new_height = int(orig_width * width_ratio), int(orig_height * height_ratio)
    cropped_image = image[new_y:new_y + new_height, new_x:new_x + new_width]
    loaded_template = load_template(template_path, current_width, current_height)
    if loaded_template is None or cropped_image.size == 0:
        return False
    if (
        cropped_image.shape[0] < loaded_template.shape[0]
        or cropped_image.shape[1] < loaded_template.shape[1]
    ):
        return False

    try:
        result = cv2.matchTemplate(cropped_image, loaded_template, cv2.TM_CCOEFF_NORMED)
    except cv2.error as e:
        if should_print_debug_info:
            print(f"Template matching failed for {template_path}: {e}")
        return False

    min_val, max_val, min_loc, max_loc = cv2.minMaxLoc(result)
    if should_print_debug_info:
        print(f"Template matching for {template_path} in region {region} yielded max_val: {max_val}")
    return max_val > threshold


cached_templates = {}
def load_template(image_path, width, height):
    if (image_path, width, height) in cached_templates:
        return cached_templates[(image_path, width, height)]
    image = cv2.imread(image_path)
    if image is None:
        print(f"Could not load template: {image_path}")
        return None
    orig_height, orig_width = image.shape[:2]
    current_width_ratio, current_height_ratio = width / orig_screen_width, height / orig_screen_height
    resized_image = cv2.resize(image, (int(orig_width * current_width_ratio), int(orig_height * current_height_ratio)))
    resized_colored_image = cv2.cvtColor(resized_image, cv2.COLOR_BGR2RGB)
    cached_templates[(image_path, width, height)] = resized_colored_image
    return resized_colored_image

SHOWDOWN_PLACE_THRESHOLD = 0.9
showdown_place_templates = {
    0: ["1st.png"],
    1: ["2nd.png"],
    2: ["3rd.png", "3rd_alt.png"],
    3: ["4th.png"]
}

# Showdown modes with more placements than Trio's four: their placement is read from the title (result_reader.py).
READ_PLACE_GAMEMODES = {"solo_showdown": 10, "duo_showdown": 5}
SHOWDOWN_GAMEMODES = ("solo_showdown", "duo_showdown", "trio_showdown")


def selected_showdown(image):
    """The Showdown mode selected in the lobby, or None."""
    region = region_data.get('gamemode_selected', [730, 925, 200, 140])
    return next((mode for mode in SHOWDOWN_GAMEMODES
                 if is_template_in_region(image, f"./images/gamemodes/{mode}_selected.png", region)), None)


def find_showdown_place(screenshot, gamemode=None):
    """"trio_showdown_<place>", "solo_showdown_<place>" or "duo_showdown_<place>" (0 = 1st), or None. Trio's placement
    templates come first, except in the modes they don't cover; the title reader does the rest."""
    if gamemode in READ_PLACE_GAMEMODES:
        place = read_place(screenshot)
        return f"{gamemode}_{place - 1}" if place and place <= READ_PLACE_GAMEMODES[gamemode] else None
    for place, template_files in showdown_place_templates.items():
        for template_file in template_files:
            if is_template_in_region(
                    screenshot,
                    end_results_path + template_file,
                    match_result_crop_region,
                    threshold=SHOWDOWN_PLACE_THRESHOLD
            ):
                return f"trio_showdown_{place}"
    place = read_place(screenshot)
    if place is None or (place > 4 and gamemode is not None):
        return None
    # An unrecognised gamemode with a 5th place or lower is not Trio.
    return f"{'trio' if place <= 4 else 'solo'}_showdown_{place - 1}"


def find_game_result(screenshot, gamemode=None):
    placement = find_showdown_place(screenshot, gamemode)
    if placement:
        return placement
    is_victory = is_template_in_region(screenshot, end_results_path + 'victory.png', match_result_crop_region)
    if is_victory:
        return "victory"

    is_defeat = is_template_in_region(screenshot, end_results_path + 'defeat.png', match_result_crop_region)
    if is_defeat:
        return "defeat"

    is_draw = is_template_in_region(screenshot, end_results_path + 'draw.png', match_result_crop_region)
    if is_draw:
        return "draw"
    return False


def get_in_game_state(image, playing=False, gamemode=None):
    """playing: the player is on screen in a match, so only the end of the match can come next (the other screens
    are not checked; the caller still runs a full check now and then)."""
    global last_debug_print_time, should_print_debug_info
    state_finder_debug = config_bool(load_toml_as_dict("cfg/debug_settings.toml").get('state_finder_debug'), False)
    current_time = time.time()
    should_print_debug_info = state_finder_debug and (current_time - last_debug_print_time >= 1.0)
    if should_print_debug_info:
        last_debug_print_time = current_time

    try:
        if should_print_debug_info: print("Checking for match result...")
        game_result = is_in_end_of_a_match(image, gamemode)
        if game_result: return f"end_{game_result}"
        if playing: return "match"
        if should_print_debug_info: print("Checking for loading screen...")
        if is_in_loading_screen(image): return "loading"
        if should_print_debug_info: print("Checking for lobby...")
        if is_in_lobby(image): return "lobby"
        # After the lobby: its close button covers the lobby menu icon, so an open friend menu is never the lobby,
        # and a lobby that also shows the friends icon is still the lobby.
        if should_print_debug_info: print("Checking for friend menu...")
        if is_in_friend_menu(image): return "friend_menu"
        if should_print_debug_info: print("Checking for match making...")
        if is_in_match_making(image): return "match_making"
        if should_print_debug_info: print("Checking for brawler selection...")
        if is_in_brawler_selection(image): return "brawler_selection"
        if should_print_debug_info: print("Checking for shop")
        if is_in_shop(image): return "shop"
        if should_print_debug_info: print("Checking for offer popup...")
        if is_in_offer_popup(image): return "popup"
        if should_print_debug_info: print("Checking for brawl pass or star road (shop state)...")
        if is_in_brawl_pass(image) or is_in_star_road(image): return "shop"
        if should_print_debug_info: print("Checking for prestige milestone...")
        if is_in_prestige_milestone(image): return "prestige_milestone"
        if should_print_debug_info: print("Checking for star drop...")
        star_drop_type = is_in_star_drop(image)
        if star_drop_type:
            return f"star_drop_{star_drop_type}"
        # Before Daily Wins: a present is one of its rewards, under the same title.
        if should_print_debug_info: print("Checking for present...")
        if is_in_present(image): return "present"
        if should_print_debug_info: print("Checking for daily wins...")
        if is_in_daily_wins(image): return "daily_wins"
        if should_print_debug_info: print("Checking for buffie machine...")
        if is_in_buffie_machine(image): return "buffie_machine"
        if should_print_debug_info: print("Checking for buffie...")
        if is_in_buffie(image): return "buffie"
        if should_print_debug_info: print("Checking for trophy reward...")
        if is_in_trophy_reward(image):
            return "trophy_reward"
        # Last: the gamemode is not known here, and only Showdown shows this button. press_showdown_exit (debug
        # setting, default on): off skips it, e.g. in friendly matches, whose in-match Exit button looks the same and
        # would end the match.
        if press_showdown_exit():
            if should_print_debug_info: print("Checking for showdown exit...")
            if is_in_showdown_exit(image): return "exit_showdown"

        return "match"
    finally:
        should_print_debug_info = False


def is_in_shop(image) -> bool:
    return is_template_in_region(image, states_path + 'powerpoint.png', region_data["powerpoint"])


def is_in_brawler_selection(image) -> bool:
    return is_template_in_region(image, states_path + 'brawler_menu_heart.png', region_data["brawler_menu_heart"]) or is_template_in_region(image, states_path + 'brawler_menu_search.png', region_data["brawler_menu_search"])


def is_in_offer_popup(image) -> bool:
    return is_template_in_region(image, states_path + 'close_popup.png', region_data["close_popup"])


def is_in_lobby(image) -> bool:
    return is_template_in_region(image, states_path + 'lobby_menu.png', region_data["lobby_menu"])


def is_in_end_of_a_match(image, gamemode=None):
    return find_game_result(image, gamemode)


def is_in_trophy_reward(image):
    return is_template_in_region(image, states_path + 'trophies_screen.png', region_data["trophies_screen"])


def is_in_brawl_pass(image):
    return is_template_in_region(image, states_path + 'brawl_pass_house.png', region_data['brawl_pass_house'])


def is_in_star_road(image):
    return is_template_in_region(image, states_path + "go_back_arrow.png", region_data['go_back_arrow'])


def is_in_match_making(image):
    return is_template_in_region(image, states_path + "exit_match_making.png", region_data['exit_match_making'])


def is_in_prestige_milestone(image):
    return is_template_in_region(image, states_path + "prestige_continue.png", region_data['prestige_continue'])


def is_in_star_drop(image):
    for image_filename in images_with_star_drop:
        if is_template_in_region(image, star_drops_path + image_filename, region_data['star_drop']):
            if "angelic" in image_filename.lower(): return "angelic"
            if "demonic" in image_filename.lower(): return "demonic"
            if "starr_nova" in image_filename.lower(): return "starr_nova"
            return "regular"
    return False


def is_underdog(image):
    return is_template_in_region(image, end_results_path + "underdog.png", region_data['underdog'])


# Buffies (the Bling claw machine). The machine's look follows the brawler trio of its Buffies (lever topper, button,
# machine colours), so its screens are told by what every trio shares: the pale sky in both top corners, the yellow
# Buffie balls along the bottom of the claw screen, and the big yellow ball in the middle of the opening screen. That
# screen's text counts the taps down ("Tap, tap, tap, tap, tap" ... "Tap to open!", TID_RANDOM_REWARD_TAP_1..5), so
# it can't be the test on its own. On 166 other game screenshots the sky covers at most 45 % of a corner, against
# 94-100 % on the Buffie screens. The claw (one look for every trio, it only moves up and down) and the text are
# template backups, and the first templates (the July 2026 machine) still cover that theme.
_SKY_HSV = (np.array((90, 30, 205), np.uint8), np.array((110, 160, 255), np.uint8))
_YELLOW_HSV = (np.array((18, 120, 170), np.uint8), np.array((34, 255, 255), np.uint8))
_BUFFIE_SKY_BOXES = ((0, 0, 420, 330), (1500, 40, 1880, 330))      # x0, y0, x1, y1; clear of MuMu's FPS counter
_BUFFIE_MIDDLE_BOX = (700, 180, 1250, 560)                          # the ball to open; empty sky on the claw screen
_BUFFIE_BOTTOM_BOX = (0, 700, 1920, 1080)                           # the balls under the claw
BUFFIE_SKY_MIN = 0.8
CAPSULE_YELLOW_MIN = 0.25           # opening screen: 46-47 % (claw screens 0 %)
CLAW_BALLS_MIN = 0.15               # claw screen: 29-37 % (opening screens 4-7 %)
CLAW_MIDDLE_MAX = 0.1


def _hsv_fraction(image, box, bounds, step=4):
    """Share of the pixels of box (1920x1080 coordinates) inside the HSV bounds, on every step-th pixel."""
    height, width = image.shape[:2]
    sx, sy = width / orig_screen_width, height / orig_screen_height
    x0, y0, x1, y1 = box
    crop = image[int(y0 * sy):int(y1 * sy):step, int(x0 * sx):int(x1 * sx):step]
    if crop.size == 0:
        return 0.0
    mask = cv2.inRange(cv2.cvtColor(np.ascontiguousarray(crop), cv2.COLOR_RGB2HSV), *bounds)
    return float(np.count_nonzero(mask)) / mask.size


def buffie_scene(image):
    """'claw' (the machine, before the claw drops), 'capsule' (the Buffie ball to tap open) or None, from colours.
    Most screens stop at the first sky corner, a few hundred sampled pixels."""
    if not all(_hsv_fraction(image, box, _SKY_HSV) >= BUFFIE_SKY_MIN for box in _BUFFIE_SKY_BOXES):
        return None
    middle = _hsv_fraction(image, _BUFFIE_MIDDLE_BOX, _YELLOW_HSV)
    if middle >= CAPSULE_YELLOW_MIN:
        return "capsule"
    if middle < CLAW_MIDDLE_MAX and _hsv_fraction(image, _BUFFIE_BOTTOM_BOX, _YELLOW_HSV) >= CLAW_BALLS_MIN:
        return "claw"
    return None


def is_in_buffie_machine(image):
    return (buffie_scene(image) == "claw"
            or is_template_in_region(image, states_path + "buffie_claw.png",
                                     region_data.get('buffie_claw', [860, 0, 300, 720]))
            or is_template_in_region(image, states_path + "buffie_lever.png",
                                     region_data.get('buffie_machine', [160, 850, 200, 220])))


def is_in_buffie(image):
    return (buffie_scene(image) == "capsule"
            or is_template_in_region(image, states_path + "buffie_tap_to_open.png",
                                     region_data.get('buffie_tap_to_open', [740, 940, 440, 135]))
            or is_template_in_region(image, states_path + "buffie.png",
                                     region_data.get('buffie', [780, 335, 230, 190])))


def is_in_present(image):
    """A Brawlidays present (Daily Wins rewards): opened by swiping it, not tapping ("RIP IT OPEN!",
    TID_PRESENT_RIP_IT_OPEN). Known by the star on top of the room's Christmas tree: part of the room, not of the
    present, whose colour follows its rarity. It grows and its effects cover the screen as it is swiped, so it is
    only seen at the start (StageManager.handle_daily_wins keeps swiping through that)."""
    return is_template_in_region(image, states_path + "present_tree_star.png",
                                 region_data.get('present_tree_star', [380, 0, 380, 300]))


def is_in_daily_wins(image):
    """A rewards screen opened with a tap per reward, told by its title: Daily Wins, or Mega Quests (its "MEGA" only,
    the rest of the title lies over the scene behind it)."""
    return (is_template_in_region(image, states_path + "daily_wins.png", region_data['daily_wins'])
            or is_template_in_region(image, states_path + "mega_quests.png",
                                     region_data.get('mega_quests', [90, 15, 280, 115])))


def is_in_loading_screen(image):
    """Brawl Stars' loading screen (app start): its logo. Taps sent while it shows can reach the lobby behind it."""
    return is_template_in_region(image, states_path + "loading_logo.png", region_data['loading_logo'])


def is_in_friend_menu(image):
    """The side friend menu, whose Quick Join button joins a random team."""
    return is_template_in_region(image, states_path + "friend_menu_icon.png", region_data['friend_menu_icon'])


def press_showdown_exit():
    """Debug setting press_showdown_exit; on when missing (configs older than the setting)."""
    return config_bool(load_toml_as_dict("cfg/debug_settings.toml").get("press_showdown_exit"), True)


def is_in_showdown_exit(image):
    """The Exit button shown after dying in Showdown, while the match goes on without the player."""
    return is_template_in_region(image, states_path + "exit_outline.png", region_data['showdown_exit'])


def get_state(screenshot, playing=False, gamemode=None):
    state = get_in_game_state(screenshot, playing, gamemode)
    if config_bool(load_toml_as_dict("cfg/debug_settings.toml").get('state_finder_debug'), False): cv2.imwrite(f"./debug_frames/state_screenshot_{state}_{len(os.listdir('./debug_frames'))}.png", cv2.cvtColor(screenshot, cv2.COLOR_BGR2RGB))
    return state
