"""The "may" handover (step 5): Prime answers his own optional triggers."""

import unittest

from showdown.boys import may
from showdown.bots.boy_bot import BoyBot


def _state(my_life=10, opp_life=30):
    return {"you": "me", "turn": 5, "phase": "MAIN1", "players": [
        {"name": "me", "life": my_life, "battlefield": [], "hand": [], "graveyard": [], "command": []},
        {"name": "opp", "life": opp_life, "battlefield": [], "hand": [], "graveyard": [], "command": []}]}


def _decision(text, suggested=True, **kw):
    return {"kind": "confirm_trigger", "state": _state(**kw), "description": text, "suggested": suggested,
            "source": {"name": "Some Card", "oracle": text}, "deals": {}}


class MayOptionsTest(unittest.TestCase):
    def test_life_swap_when_behind(self):
        yes, no = may.may_options(_decision("you may exchange your life total with target opponent", my_life=5))
        self.assertAlmostEqual(yes["may_life_swap_gain"], 25 / 40)
        self.assertEqual(yes["forge_suggested"], 1.0)
        self.assertNotIn("forge_suggested", no)

    def test_cost_and_draw(self):
        yes, _ = may.may_options(_decision("you may pay {2}. If you do, draw a card", suggested=False))
        self.assertEqual(yes["may_has_cost"], 1.0)
        self.assertEqual(yes["may_draw"], 1.0)
        self.assertNotIn("forge_suggested", yes)


class MayHandoverTest(unittest.TestCase):
    def test_off_until_switched_on(self):
        bot = BoyBot("tester_may_off", learn=False, seed=1)
        bot.brain.forge_hint_dropout.pop("may", None)
        self.assertIsNone(bot.confirm_trigger(_decision("you may draw a card")))

    def test_on_answers_yes_or_no(self):
        bot = BoyBot("tester_may_on", learn=False, seed=1)
        bot.brain.forge_hint_dropout["may"] = 0.33
        self.assertIn(bot.confirm_trigger(_decision("you may draw a card")), (True, False))


if __name__ == "__main__":
    unittest.main()
