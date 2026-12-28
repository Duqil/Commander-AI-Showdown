"""Crack fetch lands late (Adam's replay notes, 2026-12-28): a fetch used
before the end step of the player just before me gets fetch_can_wait, and its
look-ahead gain moves to what_if_gain_can_wait. No Forge needed."""

from __future__ import annotations

import unittest

from showdown.boys import features

WILDS = {"id": 10, "name": "Evolving Wilds", "type": "Land", "cmc": 0, "tapped": False,
         "oracle": "{T}, Sacrifice Evolving Wilds: Search your library for a basic land card, "
                   "put it onto the battlefield tapped, then shuffle."}


def state(active, phase, stack=0):
    players = [{"name": n, "life": 40, "battlefield": [WILDS] if n == "B" else [], "hand": [], "command": []}
               for n in ("A", "B", "C", "D")]
    return {"turn": 5, "active_player": active, "you": "B", "phase": phase, "stack_size": stack,
            "stack": [], "players": players}


def wilds_option(what_if=None):
    o = {"index": 0, "card": WILDS, "is_land": False, "is_spell": False, "is_ability": True,
         "zone": "Battlefield", "api": "ChangeZone", "forge_would_play": True, "effects": [],
         "description": "Evolving Wilds - {T}, Sacrifice Evolving Wilds: Search your library for a basic "
                        "land card, put it onto the battlefield tapped, then shuffle."}
    if what_if is not None:
        o["what_if"] = what_if
    return o


def feats(st, option):
    return features.play_options({"state": st, "options": [option], "deals": {}})[0]


class FetchTiming(unittest.TestCase):
    def test_my_main_can_wait(self):
        f = feats(state("B", "MAIN1"), wilds_option())
        self.assertEqual(f.get("fetch_can_wait"), 1.0)

    def test_end_step_before_mine_is_the_moment(self):
        f = feats(state("A", "END_OF_TURN"), wilds_option(what_if=200))
        self.assertNotIn("fetch_can_wait", f)
        self.assertGreater(f.get("what_if_gain", 0), 0)

    def test_look_ahead_gain_moves_when_it_can_wait(self):
        st = state("C", "END_OF_TURN")  # C's end step: D comes before me, not yet the moment
        f = feats(st, wilds_option(what_if=200))
        self.assertEqual(f.get("fetch_can_wait"), 1.0)
        self.assertNotIn("what_if_gain", f)
        self.assertGreater(f.get("what_if_gain_can_wait", 0), 0)

    def test_untapped_fetch_or_other_ability_untouched(self):
        other = dict(wilds_option(), card=dict(WILDS, oracle="{T}: Add {C}."), description="Add {C}")
        self.assertNotIn("fetch_can_wait", feats(state("B", "MAIN1"), other))


if __name__ == "__main__":
    unittest.main()
