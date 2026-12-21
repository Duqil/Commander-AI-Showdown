"""The trigger-order handover (step 5): Prime orders his own simultaneous triggers."""

import unittest

from showdown.boys import order
from showdown.bots.boy_bot import BoyBot

STATE = {"you": "me", "turn": 5, "phase": "MAIN1", "players": [
    {"name": "me", "life": 40, "battlefield": [], "hand": [], "graveyard": [], "command": []}]}
CANDS = [
    {"index": 0, "name": "Anthem Maker", "description": "Creatures you control get +1/+1 until end of turn."},
    {"index": 1, "name": "Token Maker", "description": "Create a 1/1 white Soldier creature token."},
]


class OrderOptionsTest(unittest.TestCase):
    def test_inputs(self):
        opts = order.order_options(CANDS, {"state": STATE}, forge_next=1)
        self.assertEqual(opts[0]["order_pumps_all"], 1.0)
        self.assertEqual(opts[1]["order_makes_things"], 1.0)
        self.assertEqual(opts[1]["forge_suggested"], 1.0)


class OrderHandoverTest(unittest.TestCase):
    def test_off_until_switched_on(self):
        bot = BoyBot("tester_order_off", learn=False, seed=1)
        bot.brain.forge_hint_dropout.pop("order", None)
        self.assertIsNone(bot.order_triggers({"state": STATE, "candidates": CANDS}))

    def test_on_returns_every_index_once(self):
        bot = BoyBot("tester_order_on", learn=False, seed=1)
        bot.brain.forge_hint_dropout["order"] = 0.33
        got = bot.order_triggers({"state": STATE, "candidates": CANDS})
        self.assertEqual(sorted(got), [0, 1])


if __name__ == "__main__":
    unittest.main()
