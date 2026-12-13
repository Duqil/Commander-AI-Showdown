"""Tests for what a bounce really takes away (bounce.py), the bigger good-answer
reward and the one-off fair start for answers (scripts/fair_start_answers.py). No Forge needed."""

from __future__ import annotations

import copy
import importlib.util
import unittest
from pathlib import Path

from showdown.boys import bounce, brain, features, reward

UNSUMMON = {"id": 90, "name": "Unsummon", "type": "Instant", "cmc": 1, "cost": "{U}",
            "oracle": "Return target creature to its owner's hand."}
DISMISSAL = {"id": 91, "name": "Stern Dismissal", "type": "Instant", "cmc": 1, "cost": "{U}",
             "oracle": "Return target creature or enchantment you don't control to its owner's hand."}
BLINK = {"id": 92, "name": "Flicker", "type": "Instant", "cmc": 1, "cost": "{W}",
         "oracle": "Exile target creature you control, then return it to the battlefield under its owner's control."}
BOLT = {"id": 93, "name": "Lightning Bolt", "type": "Instant", "cmc": 1, "cost": "{R}",
        "oracle": "Lightning Bolt deals 3 damage to any target."}

BEAR = {"id": 1, "name": "Bear", "type": "Creature", "cmc": 2, "power": 2, "toughness": 2, "controller": "2-B"}
TOKEN = dict(BEAR, id=2, name="Knight", token=True)
BIG = dict(BEAR, id=3, name="Hydra", counters={"P1P1": 6})
CMDR = dict(BEAR, id=4, name="Boss", commander=True)
THEIR_AURA = {"id": 5, "name": "Rancor", "type": "Enchantment - Aura", "attached_to": 1, "controller": "2-B"}
MY_AURA = {"id": 6, "name": "Pacifism", "type": "Enchantment - Aura", "attached_to": 1, "controller": "1-A"}


def state(theirs=(), mine=(), my_turn=False):
    return {"turn": 5, "you": "1-A", "active_player": "1-A" if my_turn else "2-B", "phase": "END_OF_TURN",
            "stack_size": 0,
            "players": [{"name": "1-A", "life": 40, "hand": [], "battlefield": list(mine), "graveyard": []},
                        {"name": "2-B", "life": 40, "battlefield": list(theirs), "graveyard": []}]}


def option(card):
    return {"index": 0, "card": card, "is_spell": True, "is_land": False, "description": card["name"]}


class BounceValueTest(unittest.TestCase):
    def value(self, card, theirs=(), mine=()):
        return bounce.bounce_value(option(card), state(theirs, mine))

    def test_plain_creature_adds_nothing(self):
        self.assertEqual(self.value(UNSUMMON, [BEAR]), 0.0)

    def test_token_is_gone_for_good(self):
        self.assertEqual(self.value(UNSUMMON, [BEAR, TOKEN]), bounce.TOKEN)

    def test_counters_and_commander_count(self):
        self.assertEqual(self.value(UNSUMMON, [BIG]), 1.0)          # 6 counters, capped at 1
        self.assertEqual(self.value(UNSUMMON, [CMDR]), bounce.COMMANDER)

    def test_auras_fall_off_their_own_counts_mine_frees_it(self):
        self.assertEqual(self.value(UNSUMMON, [BEAR, THEIR_AURA]), bounce.AURA)
        self.assertEqual(self.value(UNSUMMON, [BEAR], [MY_AURA]), 0.0)   # never below 0

    def test_only_bounce_spells_aimed_at_others(self):
        self.assertEqual(self.value(BLINK, [TOKEN]), 0.0)
        self.assertEqual(self.value(BOLT, [TOKEN]), 0.0)
        self.assertEqual(self.value(DISMISSAL, [TOKEN]), bounce.TOKEN)
        self.assertEqual(self.value(UNSUMMON, [], [dict(TOKEN, controller="1-A")]), 0.0)  # only mine around

    def test_play_input_and_default(self):
        decision = {"state": state([TOKEN]), "options": [option(UNSUMMON)]}
        feats = features.play_options(decision)
        self.assertEqual(feats[0].get("bounce_value"), bounce.TOKEN)
        self.assertNotIn("bounce_value", feats[-1])                       # not on "pass"
        self.assertEqual(brain.DEFAULT_WEIGHTS["bounce_value"], 1.0)

    def test_good_answer_reward_raised(self):
        self.assertEqual(reward.GOOD_ANSWER, 0.1)


def load_script():
    path = Path(__file__).resolve().parents[1] / "scripts" / "fair_start_answers.py"
    spec = importlib.util.spec_from_file_location("fair_start_answers", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class FairStartTest(unittest.TestCase):
    BRAIN = {"weights": {"play": {"spell": -2.8, "instant_speed_spell": -1.3, "instant_on_my_main": -0.2,
                                  "reactive_spell": -0.9, "reactive_on_my_main": 0.1, "spell_off_turn": -0.6,
                                  "what_if_known": 0.4, "respond_to_opponent": -0.3,
                                  "pass_with_opponent_stack": 0.3}},
             "cards": {"play": {"role:bounce": -1.0, "fact:cast:destroys": -1.1, "fact:cast:deals_damage": 0.7}}}

    def test_reset(self):
        fs = load_script()
        b = copy.deepcopy(self.BRAIN)
        fs.fair_start(b)
        w = b["weights"]["play"]
        # Own main phase: same total as before for an instant / a reactive spell.
        self.assertAlmostEqual(w["instant_speed_spell"] + w["instant_on_my_main"], -1.5)
        self.assertAlmostEqual(w["reactive_spell"] + w["reactive_on_my_main"], -0.8)
        # Off-turn spell starts at -2 without look-ahead, about -0.3 with it.
        self.assertAlmostEqual(w["spell"] + w["spell_off_turn"], fs.OFF_TURN_BASE)
        self.assertEqual(w["what_if_known"], fs.LOOK_AHEAD_KNOWN)
        self.assertEqual(b["cards"]["play"]["role:bounce"], 0.0)
        self.assertEqual(b["cards"]["play"]["fact:cast:deals_damage"], 0.7)   # liked stays
        self.assertEqual(fs.fair_start(b), [])                                # running twice changes nothing


if __name__ == "__main__":
    unittest.main()
