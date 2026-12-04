"""Tests for whose side gains or loses abilities (showdown/boys/sides.py). No Forge needed.

Run with:  python -m unittest tests.test_sides -v
"""

from __future__ import annotations

import unittest

from showdown.boys import features, modes, sides
from showdown.boys.brain import Brain


def creature(name, power, keywords=(), oracle="", controller="1-A"):
    return {"name": name, "type": "Creature", "power": power, "toughness": power, "oracle": oracle,
            "keywords": list(keywords), "controller": controller}


def state(mine, theirs):
    return {"turn": 9, "active_player": "1-A", "phase": "MAIN1", "you": "1-A", "stack_size": 0,
            "players": [{"name": "1-A", "life": 40, "hand": [], "battlefield": mine},
                        {"name": "2-B", "life": 40, "hand": [], "battlefield": theirs}]}


ARCHETYPE = {"name": "Archetype of Imagination", "type": "Enchantment Creature - Human Wizard", "cmc": 6,
             "oracle": "Creatures you control have flying.\nCreatures your opponents control lose flying "
                       "and can't have or gain flying."}
WIPE_MODE = {"index": 0, "description": "All creatures lose all abilities until end of turn."}


class EffectsTest(unittest.TestCase):
    def test_reads_sides(self):
        text = sides.play_text({"is_spell": True, "card": ARCHETYPE})
        self.assertEqual(sides.effects(text), [("mine", None, set(), {"flying"}), ("theirs", None, {"flying"}, set())])
        self.assertEqual(sides.effects("all creatures lose all abilities until end of turn"),
                         [("both", None, None, set())])
        self.assertEqual(sides.effects("other knights you control have flying"), [("mine", "knight", set(), {"flying"})])

    def test_single_creatures_are_left_to_the_target_decision(self):
        self.assertEqual(sides.effects("target creature you control gains flying until end of turn"), [])
        self.assertEqual(sides.effects("equipped creature gets +10/+10 and loses flying"), [])

    def test_modes_are_not_counted_when_casting(self):
        charm = {"name": "Charm", "type": "Instant", "oracle": "Choose one —\n• Creatures you control gain lifelink until end of turn.\n• Draw a card."}
        self.assertEqual(sides.effects(sides.play_text({"is_spell": True, "card": charm})), [])


class BoardTest(unittest.TestCase):
    def test_archetype_makes_my_board_unblockable(self):
        st = state([creature("Bear", 3)], [creature("Drake", 4, ["flying"], controller="2-B")])
        f = sides.play_features({"is_spell": True, "card": ARCHETYPE}, st)
        self.assertEqual(f["side_gains_mine"], 1 / 5)
        self.assertEqual(f["side_loses_theirs"], 1 / 5)
        self.assertAlmostEqual(f["evasion_gain_mine"], 3 / 10)       # my 3 power, nothing can block it
        self.assertAlmostEqual(f["evasion_gain_theirs"], -4 / 10)    # their flyer is grounded

    def test_reach_stops_evasion(self):
        st = state([creature("Bear", 3)], [creature("Spider", 2, ["reach"], controller="2-B")])
        f = sides.play_features({"is_spell": True, "card": ARCHETYPE}, st)
        self.assertNotIn("evasion_gain_mine", f)

    def test_wipe_abilities_counts_both_sides(self):
        mine = [creature("Bear", 2)]
        theirs = [creature("Angel", 4, ["flying", "lifelink"], "Flying, lifelink\nWhenever this attacks, draw a card.",
                           controller="2-B")]
        d = {"state": state(mine, theirs), "modes": [WIPE_MODE], "min": 1, "max": 1}
        f = sides.mode_features(WIPE_MODE, d)
        self.assertNotIn("side_loses_mine", f)                # my plain bear loses nothing
        self.assertEqual(f["side_loses_theirs"], 3 / 5)       # two keywords and a trigger
        feats, _ = modes.mode_options(d, [])
        self.assertEqual(feats[0]["side_loses_theirs"], 3 / 5)

    def test_starting_guess_likes_the_good_side(self):
        brain = Brain("prime", card_memory=True)
        good = {"side_loses_theirs": 0.6}
        bad = {"side_loses_mine": 0.6}
        self.assertGreater(brain.score("mode", good), brain.score("mode", bad))

    def test_in_play_options(self):
        st = state([creature("Bear", 3)], [])
        d = {"state": st, "options": [{"index": 0, "card": dict(ARCHETYPE, id=9), "description": "Archetype",
                                       "is_land": False, "is_spell": True, "effects": []}]}
        self.assertIn("side_gains_mine", features.play_options(d)[0])


if __name__ == "__main__":
    unittest.main()
