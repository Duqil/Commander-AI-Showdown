"""Card TYPE labels ("creature_spell", "card:fact:cast:creature"...) drift back
towards their start after every game (brain.TYPE_PULL, Adam 2026-12-28), and
scripts/fair_start_types.py puts them back at the start once."""

import importlib.util
import unittest
from pathlib import Path

from showdown.boys import cards
from showdown.boys.brain import CARD_SHRINK, TYPE_PULL, Brain, Step


def load_script():
    path = Path(__file__).resolve().parent.parent / "scripts" / "fair_start_types.py"
    spec = importlib.util.spec_from_file_location("fair_start_types", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TypeLabelTest(unittest.TestCase):
    def test_which_names_are_type_labels(self):
        for name in ("creature_spell", "card:fact:cast:creature", "card:fact:cast_combat:instant",
                     "card:fact:cast_their_turn:creature", "card:fact:cast:enchantment",
                     "card:fact:cast:legendary", "card:fact:cast_respond:artifact"):
            self.assertTrue(cards.is_type_label(name), name)
        # What a card DOES, its own number, abilities, and other kinds of input are not types.
        for name in ("card:fact:cast:big_body", "card:fact:cast:draws", "card:cast:sinister_concierge",
                     "card:fact:use:creature", "card:role:removal", "spell", "cast_commander",
                     "instant_speed_spell"):
            self.assertFalse(cards.is_type_label(name), name)


class PullTest(unittest.TestCase):
    def quiet_game(self, brain):
        """A game exactly as expected: advantage 0, so only the pulls act."""
        brain.games, brain.critic["bias"], brain.bonus_baseline = 1, 1.5, 0.1
        options = [{"spell": 1.0, "land_drop": 0.0}, {"land_drop": 1.0}]
        brain.learn([Step("play", options, [0.5, 0.5], picked=0, turn=5, bonus=0.1)], reward=1.5)

    def test_type_labels_drift_back_a_little(self):
        brain = Brain("prime", card_memory=True)
        play = brain.weights["play"]
        play.update({"creature_spell": -4.0, "card:fact:cast:creature": -2.0, "card:fact:cast:enchantment": 1.5,
                     "card:fact:cast:draws": 1.0, "spell": -3.0, "card:cast:sinister_concierge": 0.4})
        self.quiet_game(brain)
        self.assertAlmostEqual(play["creature_spell"], -4.0 * (1 - TYPE_PULL))
        self.assertAlmostEqual(play["card:fact:cast:creature"], -2.0 * (1 - TYPE_PULL))
        self.assertAlmostEqual(play["card:fact:cast:enchantment"], 1.5 * (1 - TYPE_PULL))
        # Not type labels: unchanged (a card number only shrinks when its card came up).
        self.assertEqual(play["card:fact:cast:draws"], 1.0)
        self.assertEqual(play["spell"], -3.0)
        self.assertEqual(play["card:cast:sinister_concierge"], 0.4)

    def test_about_a_quarter_per_round(self):
        # A training round is about 5,000 learned games (3 Prime seats a game).
        left = (1 - TYPE_PULL) ** 5000
        self.assertGreater(left, 0.7)
        self.assertLess(left, 0.85)
        self.assertLess(TYPE_PULL, CARD_SHRINK)  # gentler than the per-card forget step

    def test_learning_still_moves_them(self):
        """Not a ban: a game that went well after casting a creature still raises the label."""
        brain = Brain("prime", card_memory=True)
        brain.games, brain.critic["bias"], brain.bonus_baseline = 1, 0.5, 0.1
        options = [{"spell": 1.0, "creature_spell": 1.0}, {"land_drop": 1.0}]
        brain.learn([Step("play", options, [0.5, 0.5], picked=0, turn=5, bonus=0.1)], reward=1.5)
        self.assertGreater(brain.weights["play"]["creature_spell"], 0.0)

    def test_card_labels_skipped_without_card_memory(self):
        brain = Brain("plain")
        brain.weights["play"]["card:fact:cast:creature"] = -2.0  # ignored by a Boy without card memory
        self.quiet_game(brain)
        self.assertEqual(brain.weights["play"]["card:fact:cast:creature"], -2.0)


class FairStartScriptTest(unittest.TestCase):
    def test_resets_type_labels_only(self):
        script = load_script()
        brain = {"weights": {"play": {"creature_spell": -4.56, "spell": -3.06}},
                 "cards": {"play": {"fact:cast:creature": -1.81, "fact:cast:enchantment": 1.38,
                                    "fact:cast:big_body": 0.86, "cast:sinister_concierge": -0.01}}}
        changes = script.fair_start(brain)
        self.assertEqual({c[0] for c in changes},
                         {"creature_spell", "card:fact:cast:creature", "card:fact:cast:enchantment"})
        self.assertEqual(brain["weights"]["play"], {"creature_spell": 0.0, "spell": -3.06})
        self.assertEqual(brain["cards"]["play"], {"fact:cast:creature": 0.0, "fact:cast:enchantment": 0.0,
                                                  "fact:cast:big_body": 0.86, "cast:sinister_concierge": -0.01})
        self.assertEqual(script.fair_start(brain), [])  # running it twice changes nothing


if __name__ == "__main__":
    unittest.main()
