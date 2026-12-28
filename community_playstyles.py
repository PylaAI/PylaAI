"""The Community tab's requests to the Pyla API. Browsing and installing need no key; sharing, liking and reporting
playstyles do, so they are only in the paid versions."""
import requests

from utils import SAFE_GLOBALS, api_base_url

AVAILABLE = api_base_url != "localhost"     # a build from source has no API
API = f"https://{api_base_url}/community/playstyles"
UNAVAILABLE = "The Community tab can't be reached right now. Check your connection and try again."

# What a playstyle can use here besides SAFE_GLOBALS: the names play.py's loop gives it.
HELPERS = frozenset("""
    JOYSTICK_RADIUS TILE_SIZE attack brawler brawlers_info bushes current_brawler debug enemy_brawler_data enemy_data
    enemy_spawnable_data find_closest_enemy find_closest_enemy_spawnable find_closest_teammate get_actual_player_box
    get_brawler_range get_distance get_entity_pos get_random_movement height height_ratio ignored_spawnable_data
    is_enemy_hittable is_enemy_spawnable is_gadget_ready is_hypercharge_ready is_path_blocked is_super_ready
    is_there_enemy is_there_enemy_spawnable is_there_poison_gas last_movement last_movement_change_time
    must_brawler_hold_attack normalize_move persistent_data player_data random rotate_movement
    seconds_to_hold_attack_after_reaching_max teammate_data teammate_spawnable_data time use_gadget use_hypercharge
    use_super walls width width_ratio
""".split())


def missing_helpers(playstyle):
    """The helpers a community playstyle uses that this Pyla doesn't have: it would stand still with an error."""
    return [name for name in playstyle.get("uses") or () if name not in HELPERS and name not in SAFE_GLOBALS]


def community_request(path=""):
    """The API's answer. Raises ValueError with a message to show."""
    if not AVAILABLE:
        raise ValueError(UNAVAILABLE)
    try:
        response = requests.get(API + path, headers={"Accept": "application/json"}, timeout=(3.05, 15),
                                allow_redirects=False)
        data = response.json()
    except (requests.RequestException, ValueError):
        raise ValueError(UNAVAILABLE) from None
    if not isinstance(data, dict):
        raise ValueError(UNAVAILABLE)
    if response.status_code != 200 or data.get("ok") is not True:
        raise ValueError(str(data.get("message") or UNAVAILABLE))
    return data
