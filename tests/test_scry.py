"""Scry handover (step 5) and the look-ahead's card-quality input
(Adam, 2026-12-18). No Forge needed."""

from __future__ import annotations

import unittest

from showdown.boys import features, scry
from showdown.boys.brain import Brain
from showdown.bots.boy_bot import BoyBot

FORTIFICATION = {"id": 5, "name": "Vastwood Fortification", "type": "Instant", "cmc": 2, "cost": "{1}{G}",
                 "back": {"name": "Vastwood Thicket", "type": "Land"}, "index": 0}


def land(cid, produces="G"):
    return {"id": cid, "name": f"L{cid}", "type": "Land", "cmc": 0, "produces": produces}


def spell(cid, cmc, cost):
    return {"id": cid, "name": f"S{cid}", "type": "Creature", "cmc": cmc, "cost": cost}


def decision(lands_out=2, hand=(), cands=(FORTIFICATION,), suggested=()):
    me = {"name": "2-R", "life": 40, "battlefield": [land(100 + i) for i in range(lands_out)],
          "hand": list(hand), "command": []}
    state = {"turn": 5, "you": "2-R", "active_player": "2-R", "phase": "MAIN1", "players": [me]}
    return {"kind": "scry", "state": state, "candidates": list(cands), "suggested": list(suggested)}


class ScryInputs(unittest.TestCase):
    def test_back_face_land_when_short(self):
        keep, bottom = scry.scry_options(FORTIFICATION, decision(hand=[spell(9, 5, "{4}{U}")]))
        self.assertEqual(keep["scry_land"], 1.0)
        self.assertAlmostEqual(keep["scry_land_when_short"], 0.6)
        self.assertEqual(keep["scry_land_none_in_hand"], 1.0)
        self.assertEqual(keep["scry_land_flooded"], 0.0)
        self.assertEqual(keep["forge_suggested"], 0.0)  # Forge bottomed it
        self.assertEqual(bottom, {"scry_bottom": 1.0, "forge_suggested": 1.0})

    def test_flooded(self):
        keep, _ = scry.scry_options(dict(land(7), index=0), decision(lands_out=7, hand=[land(8), land(9)]))
        self.assertEqual(keep["scry_land_flooded"], 1.0)
        self.assertEqual(keep["scry_land_when_short"], 0.0)

    def test_spells(self):
        cheap = dict(spell(3, 2, "{1}{G}"), index=0)
        big = dict(spell(4, 8, "{6}{G}{G}"), index=1)
        dec = decision(lands_out=3, cands=[cheap, big])
        self.assertEqual(scry.scry_options(cheap, dec)[0]["scry_spell_castable"], 1.0)
        self.assertAlmostEqual(scry.scry_options(big, dec)[0]["scry_spell_expensive"], 0.8)

    def test_fresh_brain_keeps_land_when_short_without_forge(self):
        """Riku's spot: two lands out, none in hand, Forge bottoms the land-backed card."""
        brain = Brain(name="t")
        opts = [{k: v for k, v in o.items() if k != "forge_suggested"}
                for o in scry.scry_options(FORTIFICATION, decision(hand=[spell(9, 5, "{4}{U}")]))]
        self.assertGreater(brain.probabilities("scry", opts)[0], 0.9)


class BoyScry(unittest.TestCase):
    def bot(self, dropout):
        bot = BoyBot.__new__(BoyBot)
        bot.brain = Brain(name="t", forge_hint_dropout=dropout)
        bot.steps, bot.reasons, bot.learn, bot.explore = [], [], False, False
        bot.deck, bot.last_state = None, None
        import random
        bot.rng = random.Random(1)
        bot._observe = lambda state: setattr(bot, "last_state", state)
        return bot

    def test_old_boys_keep_forges_pick(self):
        self.assertIsNone(self.bot({}).choose_scry(decision()))

    def test_prime_keeps_the_land(self):
        dec = decision(hand=[spell(9, 5, "{4}{U}")])
        self.assertEqual(self.bot({"scry": 0.33}).choose_scry(dec), [0])


class CardQuality(unittest.TestCase):
    def test_quality(self):
        self.assertEqual(features.card_quality({"effects": [{"api": "Draw"}]}), 1.0)
        self.assertEqual(features.card_quality({"effects": [{"api": "Scry"}, {"api": "Pump"}]}), 0.5)
        self.assertEqual(features.card_quality({"effects": [{"api": "Pump"}]}), 0.0)

    def test_scry_ability_is_not_no_impact(self):
        f = features.ability_impact_features({"ability_what_if": 0, "effects": [{"api": "Scry"}]})
        self.assertEqual(f["ability_no_impact"], 0.0)
        self.assertEqual(f["what_if_card_quality"], 0.5)

    def test_what_if_sees_draw(self):
        f = features.what_if_features({"what_if": 5, "effects": [{"api": "Draw"}]})
        self.assertEqual(f["what_if_card_quality"], 1.0)


if __name__ == "__main__":
    unittest.main()
