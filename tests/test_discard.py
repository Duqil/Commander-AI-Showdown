"""Discard handover (step 4, Adam 2026-12-21). No Forge needed."""

from __future__ import annotations

import unittest

from showdown.boys import discard
from showdown.boys.brain import Brain
from showdown.bots.boy_bot import BoyBot


def land(cid, produces="G", index=None):
    c = {"id": cid, "name": f"L{cid}", "type": "Land", "cmc": 0, "produces": produces}
    if index is not None:
        c["index"] = index
    return c


def spell(cid, cmc, cost, index=None):
    c = {"id": cid, "name": f"S{cid}", "type": "Creature", "cmc": cmc, "cost": cost}
    if index is not None:
        c["index"] = index
    return c


def decision(lands_out, hand, suggested=(), lo=1, hi=1):
    me = {"name": "2-R", "life": 40, "battlefield": [land(100 + i) for i in range(lands_out)],
          "hand": list(hand), "command": []}
    state = {"turn": 5, "you": "2-R", "active_player": "2-R", "phase": "MAIN1", "players": [me]}
    return {"kind": "choose_discard", "state": state, "candidates": list(hand), "suggested": list(suggested),
            "min": lo, "max": hi}


class DiscardInputs(unittest.TestCase):
    def test_land_when_short_vs_flooded(self):
        short = decision(1, [land(1, index=0), spell(2, 6, "{5}{G}", index=1)])
        o = discard.discard_options(short["candidates"], short)
        self.assertAlmostEqual(o[0]["discard_land_when_short"], 0.6)
        self.assertEqual(o[0]["discard_land_flooded"], 0.0)
        self.assertGreater(o[1]["discard_spell_expensive"], 0)
        flood = decision(7, [land(1, index=0), land(3, index=1), spell(2, 2, "{1}{G}", index=2)])
        o = discard.discard_options(flood["candidates"], flood)
        self.assertEqual(o[0]["discard_land_flooded"], 1.0)
        self.assertEqual(o[2]["discard_spell_castable"], 1.0)

    def test_fresh_brain_keeps_land_when_short_without_forge(self):
        dec = decision(1, [land(1, index=0), spell(2, 7, "{6}{G}", index=1)], suggested=[0])
        opts = [{k: v for k, v in o.items() if k != "forge_suggested"}
                for o in discard.discard_options(dec["candidates"], dec)]
        self.assertGreater(Brain(name="t").probabilities("discard", opts)[1], 0.8)


class DiscardSwitch(unittest.TestCase):
    def test_off_without_brain_share(self):
        bot = BoyBot("tester_discard_off", learn=False, seed=1)
        bot.brain.forge_hint_dropout.pop("discard", None)
        dec = decision(3, [land(1, index=0), spell(2, 3, "{2}{G}", index=1)], suggested=[1])
        self.assertIsNone(bot.choose_discard(dec))

    def test_on_picks_as_many_as_forge(self):
        bot = BoyBot("tester_discard_on", learn=False, seed=1)
        bot.brain.forge_hint_dropout["discard"] = 0.33
        hand = [land(1, index=0), spell(2, 3, "{2}{G}", index=1), spell(3, 8, "{7}{G}", index=2)]
        got = bot.choose_discard(decision(3, hand, suggested=[0, 2], lo=2, hi=2))
        self.assertEqual(len(got), 2)
        self.assertEqual(len(set(got)), 2)


if __name__ == "__main__":
    unittest.main()


class ReanimatorDiscardTest(unittest.TestCase):
    """Adam, 2026-12-21: in a deck that brings creatures back from the
    graveyard, discarding a creature (even the commander) is fuel."""

    def test_graveyard_deck_marks_wanted_cards(self):
        from showdown.boys import discard
        prof = {"graveyard_use": 0.8, "wants_in_graveyard": {"creature": 3.0}}
        creature = {"index": 0, "name": "Big", "type": "Creature — Dragon", "commander": True, "cmc": 6}
        instant = {"index": 1, "name": "Zap", "type": "Instant", "cmc": 1}
        state = {"you": "me", "players": [{"name": "me", "battlefield": [], "hand": [creature, instant]}]}
        opts = discard.discard_options([creature, instant], {"state": state, "deck_profile": prof})
        self.assertAlmostEqual(opts[0]["discard_graveyard_wanted"], 0.8)
        self.assertAlmostEqual(opts[0]["discard_commander_graveyard_deck"], 0.8)
        self.assertNotIn("discard_graveyard_wanted", opts[1])
        none = discard.discard_options([creature], {"state": state})
        self.assertNotIn("discard_commander_graveyard_deck", none[0])
