import sys
import time
import cv2

from state_finder import READ_PLACE_GAMEMODES, get_state, is_underdog, selected_showdown
from trophy_observer import TrophyObserver, MatchResult
from utils import sleep_ui, find_template_center, load_toml_as_dict, notify_user, save_brawler_data

# Brawlidays presents (Daily Wins): swiped open, see StageManager.handle_daily_wins. Coordinates in 1920x1080.
PRESENT_CENTER = (960, 590)
PRESENT_SWIPE_HALF_LENGTH = 260
PRESENT_SWIPE_DIRECTIONS = ((0, -1), (0, 1), (1, 0), (-1, 0))   # up, down, right, left
PRESENT_SWIPE_SECONDS = 0.15
PRESENT_SWIPES_PER_ROUND = 6
PRESENT_LOST_SECONDS = 10.0
# Where an unknown screen is tapped after a present: a reward goes on with a tap anywhere, and in the lobby this is empty
# background. The middle is the brawler there, and a tap on it opens the brawler menu.
PRESENT_SAFE_TAP = (300, 720)
# A present being swiped: itself, its screen's title alone, or neither once its effects cover both.
PRESENT_SCREENS = ("present", "daily_wins", "match")
RESELECT_ATTEMPTS = 3
BRAWLER_MENU_GRACE_SECONDS = 5.0
# Buffie claw machine: its button is held while the claw drops, then the ball it brings up is tapped open.
CLAW_HOLD_MAX_SECONDS = 12.0
CLAW_RELEASE_AFTER_GONE = 1.0
BUFFIE_MAX_TAPS = 30
BUFFIE_TAP_INTERVAL = 0.4

def load_image(image_path, scale_factor):
    image = cv2.imread(image_path)
    if image is None:
        return None
    orig_height, orig_width = image.shape[:2]

    new_width = int(orig_width * scale_factor)
    new_height = int(orig_height * scale_factor)

    resized_image = cv2.resize(image, (new_width, new_height))
    return resized_image


class StageManager:
    def __init__(self, brawlers_data, lobby_automator, window_controller, playstyle_info, state_getting, runtime_control=None):
        self.Lobby_automation = lobby_automator
        self.lobby_config = load_toml_as_dict("./cfg/lobby_config.toml")
        self.close_popup_icon = None
        self.brawlers_pick_data = brawlers_data
        self.Trophy_observer = TrophyObserver()
        self.time_since_last_stat_change = time.time()
        self.play_again_on_win = load_toml_as_dict("./cfg/bot_config.toml")["play_again_on_win"] == "yes"
        self.window_controller = window_controller
        self.last_handled_state = None
        self.brawler_in_doubt = False       # a stray tap may have selected another brawler: reselect in the lobby
        self.brawler_menu_used_at = 0.0     # the bot itself was last in the brawler menu
        self.match_started = False
        self._reselect_failures = 0
        self.showdown_mode = None       # the Showdown selected in the lobby at the last match start
        self.states = {
            'shop': self.quit_shop,
            'brawler_selection': self.leave_brawler_selection,
            'popup': self.close_pop_up,
            'match': lambda: 0,
            'match_making': lambda: 0,
            'loading': lambda: 0,     # wait: a tap now may reach the lobby (the friend menu's "+" slot, Play)
            'lobby': self.start_game,
            'star_drop_regular': lambda: self.click_star_drop("regular"),
            'star_drop_angelic': lambda: self.click_star_drop("angelic"),
            'star_drop_demonic': lambda: self.click_star_drop("demonic"),
            'star_drop_starr_nova': lambda: self.click_star_drop("starr_nova"),
            'daily_wins': self.handle_daily_wins,
            'present': self.handle_daily_wins,
            'buffie_machine': self.click_buffie_machine,
            'buffie': self.open_buffie,
            'exit_showdown': self.exit_showdown,
            'friend_menu': self.close_friend_menu,
            'trophy_reward': lambda: self.window_controller.press("proceed"),
            'prestige_milestone': lambda: self.window_controller.press("continue_or_equip"),
            'end_draw': self.end_game,
            'end_victory': self.end_game,
            'end_defeat': self.end_game,
            'end_trio_showdown_0': self.end_game,
            'end_trio_showdown_1': self.end_game,
            'end_trio_showdown_2': self.end_game,
            'end_trio_showdown_3': self.end_game,
            **{f'end_{mode}_{place}': self.end_game for mode, places in READ_PLACE_GAMEMODES.items()
               for place in range(places)},
        }
        self.matches_since_last_webhook_ping = 0
        self.ping_every_x_match = load_toml_as_dict("cfg/webhook_config.toml")['ping_every_x_match']
        self.runtime_control = runtime_control
        self.ping_when_stuck = load_toml_as_dict("cfg/webhook_config.toml")["ping_when_stuck"]
        self.playstyle_info = playstyle_info
        self.get_latest_state = state_getting

    def _should_stop(self):
        return bool(self.runtime_control and self.runtime_control.should_stop())

    def _should_pause(self):
        return bool(self.runtime_control and self.runtime_control.should_pause())

    def _sleep_interruptible(self, duration, allow_pause=True, poll_interval=0.1):
        end_time = time.time() + duration
        while time.time() < end_time:
            if self._should_stop():
                return True
            if allow_pause and self._should_pause():
                return True
            time.sleep(min(poll_interval, max(end_time - time.time(), 0)))
        return False

    @staticmethod
    def validate_trophies(trophies_string):
        trophies_string = trophies_string.lower()
        while "s" in trophies_string:
            trophies_string = trophies_string.replace("s", "5")
        numbers = ''.join(filter(str.isdigit, trophies_string))

        if not numbers:
            return False

        trophy_value = int(numbers)
        return trophy_value

    def start_game(self):
        if self._should_stop() or self._should_pause():
            return

        if self.brawler_in_doubt and not self._reselect_brawler():
            return
        print("state is lobby, starting game")
        self.showdown_mode = selected_showdown(self.window_controller.screenshot())
        values = {
            "trophies": self.Trophy_observer.current_trophies,
            "wins": self.Trophy_observer.current_wins
        }

        type_of_push = self.brawlers_pick_data[0]['type']
        value = values[type_of_push]
        push_current_brawler_till = self.brawlers_pick_data[0]['push_until']

        if value >= push_current_brawler_till:
            if len(self.brawlers_pick_data) <= 1:
                print("Brawler reached required trophies/wins. No more brawlers selected for pushing in the menu. "
                      "Bot will now pause itself until closed.", value, push_current_brawler_till)
                screenshot = self.window_controller.screenshot()
                notify_user("completed", screenshot, self)
                print("Bot stopping: all targets completed with no more brawlers.")
                self.window_controller.release_movement()
                self.window_controller.close()
                sys.exit(0)
            ping_when_target_is_reached = load_toml_as_dict("cfg/webhook_config.toml")["ping_when_target_is_reached"]
            if ping_when_target_is_reached:
                screenshot = self.window_controller.screenshot()
                notify_user("brawler_goal", screenshot, self)
            print(f'Bot has reached the target trophies/wins for {self.brawlers_pick_data[0]["brawler"]}, moving on to the next one in the list.', value, push_current_brawler_till)
            self.brawlers_pick_data.pop(0)
            next_brawler_name = self.brawlers_pick_data[0]['brawler']
            if self.brawlers_pick_data[0]["automatically_pick"]:
                select_brawler = self.Lobby_automation.select_brawler(next_brawler_name, self.get_latest_state, runtime_control=self.runtime_control)
                while select_brawler in ["failed", "error"]:
                    if self.ping_when_stuck:
                        screenshot = self.window_controller.screenshot()
                        notify_user("bot_failed_brawler_selection", screenshot, self)
                        print(f"Skipping {select_brawler}")
                    if self._should_stop() or self._should_pause():
                        return
                    current_brawler = self.brawlers_pick_data.pop(0)
                    self.brawlers_pick_data.append(current_brawler)
                    next_brawler_name = self.brawlers_pick_data[0]['brawler']
                    self.quit_shop()
                    select_brawler = self.Lobby_automation.select_brawler(next_brawler_name, self.get_latest_state, runtime_control=self.runtime_control)
                self.brawler_menu_used_at = time.time()
                if select_brawler == "aborted" or select_brawler == "stuck":
                    return
                if select_brawler == "success":
                    self.Trophy_observer.change_trophies(self.brawlers_pick_data[0]['trophies'])
                    self.Trophy_observer.current_wins = self.brawlers_pick_data[0]['wins'] if self.brawlers_pick_data[0]['wins'] != "" else 0
                    self.Trophy_observer.win_streak = self.brawlers_pick_data[0]['win_streak']
            else:
                self.Trophy_observer.change_trophies(self.brawlers_pick_data[0]['trophies'])
                self.Trophy_observer.current_wins = self.brawlers_pick_data[0]['wins'] if self.brawlers_pick_data[0]['wins'] != "" else 0
                self.Trophy_observer.win_streak = self.brawlers_pick_data[0]['win_streak']
                print("Next brawler is in manual mode, waiting 10 seconds to let user switch.")
                if self._sleep_interruptible(10):
                    return
        save_brawler_data(self.brawlers_pick_data)
        self.matches_since_last_webhook_ping += 1
        if self.ping_every_x_match and self.matches_since_last_webhook_ping >= self.ping_every_x_match:
            screenshot = self.window_controller.screenshot()
            notify_user("regular_matches_ping", screenshot, self)
            self.matches_since_last_webhook_ping = 0

        if self._should_stop() or self._should_pause():
            return
        self.window_controller.release_movement()
        self.window_controller.press("proceed")
        self.match_started = True
        print("Pressed to start a match")
        sleep_ui(2)

    def _should_leave_screen(self):
        return self._should_stop() or self._should_pause()

    def _current_screen(self):
        """(frame, state) of the latest frame, read now; (None, None) when the feed is stale."""
        frame, frame_time = self.window_controller.get_latest_frame()
        if (frame is None or frame_time <= 0 or
                time.time() - frame_time > self.window_controller.FRAME_STALE_TIMEOUT):
            return None, None
        return frame, get_state(frame)

    def handle_daily_wins(self):
        """Daily Wins rewards, opened with a tap each, and the Brawlidays presents among them, ripped open by
        swiping. A present grows with every swipe until its effects cover most of the screen and neither it nor the
        Daily Wins title can be told any more, so the swipes go on through an unrecognised screen ('match') for
        PRESENT_LOST_SECONDS after the present was last seen. Also the handler of the 'present' state."""
        present_seen_at = None
        swipe_round = 0
        while not self._should_leave_screen():
            frame, state = self._current_screen()
            if frame is None:
                return
            now = time.time()
            if state == "present":
                if present_seen_at is None:
                    print("Present on screen, swiping it open")
                present_seen_at = now
            ripping = present_seen_at is not None and now - present_seen_at < PRESENT_LOST_SECONDS
            if state != "present" and state != "daily_wins" and not (ripping and state == "match"):
                if present_seen_at is not None and state in ("match", "brawler_selection"):
                    # The present led somewhere unknown instead of back to the lobby: a tap may have hit a menu.
                    self.brawler_in_doubt = True
                return
            # This loop holds the frame loop, so its idle check cannot run: a dialog over the screen would keep it
            # here forever.
            self.Lobby_automation.check_for_idle(frame)
            if ripping:
                self.rip_present(swipe_round)
                swipe_round += 1
            else:
                self.window_controller.press("middle")
                if self._sleep_interruptible(1):
                    return

    def rip_present(self, swipe_round=0):
        """One round of PRESENT_SWIPES_PER_ROUND swipes across the present, then a tap for whatever it left (its
        reward, or the next Daily Wins reward). Which way the game wants the swipes isn't known, so the round turns
        through all four directions, starting one further each round. The screen is read again before every touch: once
        the present is gone, the rest of the round would land in the lobby and the menus behind it."""
        wc = self.window_controller
        cx, cy = PRESENT_CENTER
        for i in range(PRESENT_SWIPES_PER_ROUND):
            if self._should_leave_screen() or self._current_screen()[1] not in PRESENT_SCREENS:
                return
            dx, dy = PRESENT_SWIPE_DIRECTIONS[(swipe_round + i) % len(PRESENT_SWIPE_DIRECTIONS)]
            wc.swipe((cx - dx * PRESENT_SWIPE_HALF_LENGTH) * wc.width_ratio,
                     (cy - dy * PRESENT_SWIPE_HALF_LENGTH) * wc.height_ratio,
                     (cx + dx * PRESENT_SWIPE_HALF_LENGTH) * wc.width_ratio,
                     (cy + dy * PRESENT_SWIPE_HALF_LENGTH) * wc.height_ratio,
                     duration=PRESENT_SWIPE_SECONDS)
            time.sleep(0.05)
        state = self._current_screen()[1]
        if state == "match":
            wc.click(PRESENT_SAFE_TAP[0] * wc.width_ratio, PRESENT_SAFE_TAP[1] * wc.height_ratio)
        elif state in PRESENT_SCREENS:
            wc.press("middle")
        self._sleep_interruptible(0.3)

    def _claw_held(self):
        return hasattr(self, '_buffie_thread') and self._buffie_thread.is_alive()

    def click_buffie_machine(self):
        """Hold the claw machine's button (it drops the claw while held) until the machine's screen has been gone
        for CLAW_RELEASE_AFTER_GONE seconds, at most CLAW_HOLD_MAX_SECONDS. In a thread, so the frame loop and its
        state checker go on and tell when the screen changes."""
        if self._claw_held():
            return

        def _hold_claw_button():
            wc = self.window_controller
            started = time.time()
            gone_since = None
            print("Claw machine on screen, holding its button")
            wc.press("buffie_machine", touch_up=False)
            try:
                while time.time() - started < CLAW_HOLD_MAX_SECONDS and not self._should_leave_screen():
                    time.sleep(0.2)
                    if self.get_latest_state() == "buffie_machine":
                        gone_since = None
                    elif gone_since is None:
                        gone_since = time.time()
                    elif time.time() - gone_since >= CLAW_RELEASE_AFTER_GONE:
                        break
            finally:
                wc.press("buffie_machine", touch_down=False)

        import threading
        self._buffie_thread = threading.Thread(target=_hold_claw_button, daemon=True)
        self._buffie_thread.start()

    def open_buffie(self):
        """Tap the Buffie ball the claw brought up until it opens: its text counts down up to five taps."""
        # The claw button's hold and these taps share a touch pointer: a tap now would end the hold.
        if self._claw_held():
            return
        for _ in range(BUFFIE_MAX_TAPS):
            if self._should_leave_screen():
                return
            frame, state = self._current_screen()
            if state != "buffie":
                return
            self.Lobby_automation.check_for_idle(frame)
            self.window_controller.press("middle")
            if self._sleep_interruptible(BUFFIE_TAP_INTERVAL):
                return

    def exit_showdown(self):
        print("Player is out of the Showdown match, pressing Exit")
        self.window_controller.press("exit_showdown")
        sleep_ui(1)

    def close_friend_menu(self):
        # Its Quick Join button would put the bot in a stranger's team. Logged with the screen handled before it,
        # to find out how the menu gets opened.
        print(f"Friend menu is open (previous screen: {self.last_handled_state}), closing it")
        self.window_controller.press("exit_friend_menu")
        sleep_ui(1)

    def click_star_drop(self, drop_type="regular"):
        if hasattr(self, '_star_drop_thread') and self._star_drop_thread.is_alive():
            return

        def _handle_drop():
            if drop_type in ["angelic", "demonic", "starr_nova"]:
                self.window_controller.press("proceed", 8)
            else:
                for _ in range(8):
                    self.window_controller.press("proceed", 0.05)
                    sleep_ui(0.1)

        import threading
        self._star_drop_thread = threading.Thread(target=_handle_drop, daemon=True)
        self._star_drop_thread.start()

    def end_game(self):
        screenshot = self.window_controller.screenshot()

        # With the mode: "Rank: 2" is the same screen in every Showdown mode, but not the same result.
        current_state = get_state(screenshot, gamemode=self.showdown_mode)
        button_pressed = False
        end_screen_time = time.time()
        parsed_result = None
        while current_state.startswith("end") and time.time() - end_screen_time < 35:

            if time.time() - self.time_since_last_stat_change > 25 and parsed_result is None :
                raw_found_result = '_'.join(current_state.split("_")[1:])
                parsed_result = self.Trophy_observer.parse_game_result(raw_found_result)

                current_brawler = self.brawlers_pick_data[0]['brawler']
                power_level = None
                underdog = is_underdog(screenshot)
                if underdog:
                    print("Underdog detected for this match.")
                self.Trophy_observer.add_trophies(parsed_result, current_brawler, self.playstyle_info, underdog, power_level)
                self.Trophy_observer.add_win(parsed_result)
                self.time_since_last_stat_change = time.time()
                values = {
                    "trophies": self.Trophy_observer.current_trophies,
                    "wins": self.Trophy_observer.current_wins
                }
                type_to_push = self.brawlers_pick_data[0]['type']
                value = values[type_to_push]
                self.brawlers_pick_data[0][type_to_push] = value
                self.brawlers_pick_data[0]['win_streak'] = self.Trophy_observer.win_streak
                save_brawler_data(self.brawlers_pick_data)

            if not button_pressed and self.play_again_on_win and parsed_result and parsed_result.result == MatchResult.VICTORY and not self._should_pause() and not self._should_stop():
                self.window_controller.press("play_again")
                button_pressed = True
            elif not button_pressed:
                print("Game has ended, proceeding")
                self.window_controller.press("proceed")

            sleep_ui(3)
            screenshot = self.window_controller.screenshot()
            current_state = get_state(screenshot, gamemode=self.showdown_mode)

        if self.play_again_on_win and parsed_result and parsed_result.result == MatchResult.VICTORY and not self._should_pause():
            print("Waiting for match to start...")
            start_wait_time = time.time()
            interrupted = False
            while time.time() - start_wait_time < 25:
                if self._should_stop() or self._should_pause():
                    interrupted = True
                    break
                screenshot = self.window_controller.screenshot()
                current_state = get_state(screenshot)
                if current_state == "match":
                    print("Match started successfully!")
                    return
                if self._sleep_interruptible(0.5):
                    interrupted = True
                    break

            if interrupted:
                print("Play-again wait interrupted by stop or pause; skipping game restart.")
                return
            print("Match did not start within 25s, restarting the game.")
            self.window_controller.restart_brawl_stars()
            sleep_ui(2)
        elif time.time() - end_screen_time > 35:
            print("End screen timeout reached, restarting the game.")
            self.window_controller.restart_brawl_stars()
        print("Game has ended", current_state)

    def _reselect_brawler(self):
        """Select the queue's brawler again after a sign that another one got selected. False: not done, try again on
        the next lobby check (after RESELECT_ATTEMPTS it plays on)."""
        brawler = self.brawlers_pick_data[0]['brawler']
        print(f"Reselecting {brawler}: another brawler may be selected.")
        result = self.Lobby_automation.select_brawler(brawler, self.get_latest_state, runtime_control=self.runtime_control)
        self.brawler_menu_used_at = time.time()
        if result != "success":
            self._reselect_failures += 1
            if result == "aborted" or self._reselect_failures < RESELECT_ATTEMPTS:
                return False
            print(f"Could not reselect {brawler} ({result}).")
        self._reselect_failures = 0
        self.brawler_in_doubt = False
        return True

    def leave_brawler_selection(self):
        """The brawler menu is open although the bot did not open it: a stray tap may have picked another brawler."""
        if self.match_started and time.time() - self.brawler_menu_used_at > BRAWLER_MENU_GRACE_SECONDS:
            print("The brawler menu is open unexpectedly; the brawler will be selected again.")
            self.brawler_in_doubt = True
        self.quit_shop()

    def quit_shop(self):
        self.window_controller.click(100 * self.window_controller.width_ratio, 60 * self.window_controller.height_ratio)
        sleep_ui(1)

    def close_pop_up(self):
        screenshot = self.window_controller.screenshot()
        if self.close_popup_icon is None:
            self.close_popup_icon = load_image("images/states/close_popup.png", self.window_controller.scale_factor)
        if self.close_popup_icon is None:
            return
        popup_location = find_template_center(screenshot, self.close_popup_icon)
        if popup_location:
            self.window_controller.click(*popup_location)

    def do_state(self, state, data=None):
        action = self.states.get(state)
        if action is None:
            return
        if data is not None:
            action(data)
        else:
            action()
        if state != "friend_menu":
            self.last_handled_state = state
