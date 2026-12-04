"""Look-ahead inputs ("what happens if I play this instead of passing?") and
the stack inputs that tell my own spell apart from an opponent's. No Forge needed."""

from __future__ import annotations

import unittest

from showdown.boys import features


def state(stack_controller=None):
    st = {"turn": 9, "you": "1-A", "active_player": "2-B", "phase": "MAIN1", "stack_size": 0,
          "players": [{"name": "1-A", "life": 40, "battlefield": [], "hand": []},
                      {"name": "2-B", "life": 40, "battlefield": []}]}
    if stack_controller:
        st["stack_size"] = 1
        st["stack"] = [{"name": "Big Spell", "controller": stack_controller}]
    return st


def counter(what_if=None):
    o = {"index": 0, "is_spell": True, "is_land": False, "api": "Counter",
         "card": {"name": "Counterspell", "type": "Instant", "cmc": 2}}
    if what_if is not None:
        o["what_if"] = what_if
    return o


def feats(st, option):
    *plays, passing = features.play_options({"state": st, "options": [option]})
    return plays[0], passing


class WhatIfTest(unittest.TestCase):
    def test_gain_scaled_and_split(self):
        play, _ = feats(state("2-B"), counter(what_if=300))
        self.assertEqual(play["what_if_known"], 1.0)
        self.assertAlmostEqual(play["what_if_gain"], 1.5)   # 300 / 200
        self.assertEqual(play["what_if_loss"], 0.0)

    def test_loss_and_cap(self):
        play, _ = feats(state("2-B"), counter(what_if=-5000))
        self.assertEqual(play["what_if_gain"], 0.0)
        self.assertEqual(play["what_if_loss"], features.WHAT_IF_CAP)

    def test_no_look_ahead_no_inputs(self):
        play, _ = feats(state("2-B"), counter())
        self.assertNotIn("what_if_known", play)


class StackSplitTest(unittest.TestCase):
    def test_opponent_spell_is_not_my_own_stack(self):
        play, passing = feats(state("2-B"), counter())
        self.assertEqual(play.get("respond_to_stack", 0.0), 0.0)
        self.assertEqual(play.get("respond_to_opponent", 0.0), 1.0)
        self.assertEqual(passing.get("pass_with_stack", 0.0), 0.0)
        self.assertEqual(passing.get("pass_with_opponent_stack", 0.0), 1.0)

    def test_my_own_spell_on_the_stack(self):
        play, passing = feats(state("1-A"), counter())
        self.assertEqual(play.get("respond_to_stack", 0.0), 1.0)
        self.assertEqual(play.get("respond_to_opponent", 0.0), 0.0)
        self.assertEqual(passing.get("pass_with_stack", 0.0), 1.0)
        self.assertEqual(passing.get("pass_with_opponent_stack", 0.0), 0.0)


if __name__ == "__main__":
    unittest.main()
