"""Emotes and spinning, for fun and off by default (bot_config emotes, spin_when_safe). Part of Play (play.py).

Emotes: now and then while no enemy is around, sooner next to a teammate, never from a bush (an emote gives a hidden
brawler away).
Two taps: the speech bubble, then a pin once the wheel is seen open. The second tap must not be blind: on the right side
of the screen a tap that hits no button fires an auto-aimed shot.

Spinning: small circles with the stick, for as long as the playstyle stands still in a bush, and in short bursts next
to a teammate."""
import math
import random
import time

import numpy as np

from utils import JOYSTICK_RADIUS, load_toml_as_dict

SAFE_S = 2.0                    # no enemy seen for this long
FRIEND_TILES = 3.0
EMOTE_GAP_S = (25.0, 60.0)      # between two emotes
FRIEND_EMOTE_GAP_S = (14.0, 30.0)
NEW_LIFE_S = 4.0                # not playing for this long: a new match or a respawn
WHEEL_DELAY_S = 0.12            # the wheel takes a moment to open
WHEEL_TIMEOUT_S = 1.2
WHEEL_MAX_MISSES = 3            # the bubble is not where it should be: leave it alone for WHEEL_REST_S
WHEEL_REST_S = 300.0
TAP_S = 0.05
TAP_JITTER = 6

SPIN_PERIOD_S = 0.6             # one circle: ~0.2 tiles of radius at walking speed
SPIN_BURST_S = (1.0, 1.6)
SPIN_BURST_GAP_S = (8.0, 16.0)
SPIN_FRIEND_TILES = 2.5

BUTTONS = load_toml_as_dict("cfg/buttons_config.toml")
EMOTE_BUTTON = BUTTONS.get("emote_button", [1777, 533])
# Smile, thumbs up, and the player's own four.
EMOTE_PINS = BUTTONS.get("emote_pins", [[1387, 308], [1322, 415], [1708, 422], [1385, 522], [1515, 522], [1645, 522]])
# The five reactions sit on white bubbles: both sides of each one are white while the wheel is open.
REACTION_BUBBLES = ((1387, 316), (1517, 316), (1647, 316), (1322, 423), (1452, 423))
BUBBLE_SIDE_PX = 45
WHITE = 235


def emote_wheel_open(frame):
    """Is the emote wheel open on this frame?"""
    height, width = frame.shape[:2]
    white = 0
    for x, y in REACTION_BUBBLES:
        sides = [frame[int((y + 8) * height / 1080), int((x + side) * width / 1920)] for side in (-BUBBLE_SIDE_PX, BUBBLE_SIDE_PX)]
        white += int(np.min(sides) >= WHITE)
    return white >= 4


class EmotesMixin:
    """Uses Play's context, window controller and get_player_hit_circle / is_there_poison_gas."""
    emotes_enabled = False
    spin_enabled = False
    in_showdown = False
    _emote = None               # the emote being sent: {"pin", "opened"}
    _emote_since = 0.0          # the wait for the next emote counts from here
    _emote_patience = 0.0       # where in the gap it comes, 0 to 1
    _emote_rest_until = 0.0
    _wheel_misses = 0
    _emotes_ran_at = 0.0
    _enemy_seen_at = 0.0
    _spin = None                # {"kind", "since", "until"}
    _next_spin_at = 0.0

    def _no_enemy_for(self, now):
        """Seconds since an enemy was last seen."""
        if self.context["enemy_data"]:
            self._enemy_seen_at = now
        return now - self._enemy_seen_at

    def _friend_nearby(self, tiles):
        """Is a teammate within this many tiles?"""
        reach = tiles * self.TILE_SIZE * (self.window_controller.scale_factor or 1)
        player = self.get_player_hit_circle(self.context["player_data"])[0]
        return any(math.dist(player, self.get_player_hit_circle(box)[0]) <= reach for box in self.context["teammate_data"])

    def _in_bush(self):
        x, y = self.get_player_hit_circle(self.context["player_data"])[0]
        return any(x1 <= x <= x2 and y1 <= y <= y2 for x1, y1, x2, y2 in (box[:4] for box in self.context["bushes"]))

    # ---- emotes ----------------------------------------------------------------------------------------------------

    def update_emotes(self, frame, now=None):
        """Once per played frame, after the playstyle."""
        if not self.emotes_enabled:
            return
        now = time.time() if now is None else now
        if now - self._emotes_ran_at > NEW_LIFE_S:
            self._emote_since, self._emote_patience = now - random.uniform(0, EMOTE_GAP_S[0]), random.random()
        self._emotes_ran_at = now
        safe_for = self._no_enemy_for(now)
        if self._emote is not None:
            self._finish_emote(frame, now)
        elif safe_for >= SAFE_S and now >= self._emote_rest_until and self._emote_due(now) and not self._in_bush():
            if not emote_wheel_open(frame):
                self._tap(EMOTE_BUTTON)
            self._emote = {"pin": random.choice(EMOTE_PINS), "opened": now}

    def _emote_due(self, now):
        shortest, longest = FRIEND_EMOTE_GAP_S if self._friend_nearby(FRIEND_TILES) else EMOTE_GAP_S
        return now - self._emote_since >= shortest + self._emote_patience * (longest - shortest)

    def _finish_emote(self, frame, now):
        waited = now - self._emote["opened"]
        if waited < WHEEL_DELAY_S:
            return
        if waited <= WHEEL_TIMEOUT_S and emote_wheel_open(frame):
            self._tap(self._emote["pin"])
            self._emote, self._wheel_misses = None, 0
            self._emote_since, self._emote_patience = now, random.random()
        elif waited > WHEEL_TIMEOUT_S:
            self._emote = None
            self._emote_since = now
            self._wheel_misses += waited < 2 * WHEEL_TIMEOUT_S      # longer: the player was gone meanwhile
            if self._wheel_misses >= WHEEL_MAX_MISSES:
                self._wheel_misses = 0
                self._emote_rest_until = now + WHEEL_REST_S
                print("The emote wheel did not open: is the emote button at its default place (Edit Controls)?")

    def _tap(self, point):
        """Tap a 1920x1080 point with a finger of its own: the stick and a held attack stay down."""
        wc = self.window_controller
        x = (point[0] + random.randint(-TAP_JITTER, TAP_JITTER)) * wc.width_ratio
        y = (point[1] + random.randint(-TAP_JITTER, TAP_JITTER)) * wc.height_ratio
        wc.touch_down(x, y, pointer_id=wc.PID_EMOTE)
        time.sleep(TAP_S)
        wc.touch_up(x, y, pointer_id=wc.PID_EMOTE)

    # ---- spinning --------------------------------------------------------------------------------------------------

    def spin_movement(self, wanted, now=None):
        """The stick vector of a spin to send instead of the playstyle's movement (wanted), or None for no spin."""
        if not self.spin_enabled:
            return None
        now = time.time() if now is None else now
        kind = self._spin_kind(wanted, now)
        if kind is None:
            self._spin = None
            return None
        if self._spin is None or self._spin["kind"] != kind:
            self._spin = {"kind": kind, "since": now, "until": now + random.uniform(*SPIN_BURST_S)}
            if kind == "friend":
                self._next_spin_at = self._spin["until"] + random.uniform(*SPIN_BURST_GAP_S)
        angle = 2 * math.pi * (now - self._spin["since"]) / SPIN_PERIOD_S
        return JOYSTICK_RADIUS * math.cos(angle), JOYSTICK_RADIUS * math.sin(angle)

    def _spin_kind(self, wanted, now):
        """"bush" (standing still in one), "friend" (a burst next to a teammate) or None."""
        if self._no_enemy_for(now) < SAFE_S:
            return None
        resting = wanted is None or math.hypot(*wanted) < 1
        kind = None
        if resting and self._in_bush():
            kind = "bush"
        elif (resting or self.in_showdown) and self._friend_nearby(SPIN_FRIEND_TILES):
            # Only Showdown bursts interrupt a walk: elsewhere the player may be carrying the ball.
            bursting = self._spin is not None and self._spin["kind"] == "friend" and now < self._spin["until"]
            kind = "friend" if resting or bursting or now >= self._next_spin_at else None
        if kind is None or any(self.is_there_poison_gas(self.context["player_data"]).values()):
            return None
        return kind
