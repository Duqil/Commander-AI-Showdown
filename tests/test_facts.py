"""Tests for card-text facts (showdown/boys/facts.py). No Forge needed.

Run with:  python -m unittest tests.test_facts -v
"""

from __future__ import annotations

import unittest

from showdown.boys import cards, facts
from showdown.boys.brain import CARD_SHRINK, Brain, Step


def card(name, type_line, cmc, oracle, power=None, toughness=None):
    c = {"name": name, "type": type_line, "cmc": cmc, "oracle": oracle}
    if power is not None:
        c.update(power=power, toughness=toughness)
    return c


FLIER = card("Serra Angel", "Creature - Angel", 5, "Flying, vigilance", 4, 4)
DRAWER = card("Elvish Visionary", "Creature - Elf Shaman", 2,
              "When Elvish Visionary enters, draw a card.", 1, 1)
WIPE = card("Damnation", "Sorcery", 4, "Destroy all creatures. They can't be regenerated.")
ENGINE = card("Talrand, Sky Summoner", "Legendary Creature - Merfolk Wizard", 4,
              "Whenever you cast an instant or sorcery spell, create a 2/2 blue Drake creature token with flying.", 2, 2)
GIVER = card("Kuja, Genome Sorcerer", "Legendary Creature - Human Wizard", 4,
             "At the beginning of your end step, create a tapped 0/1 black Wizard creature token with "
             "\"Whenever you cast a noncreature spell, this token deals 1 damage to each opponent.\"", 3, 4)


class FactsTest(unittest.TestCase):
    def test_keywords_and_size(self):
        self.assertEqual(facts.facts(FLIER), ("creature", "big_spell", "big_body", "flying", "vigilance"))

    def test_own_name_counts_as_this_card(self):
        f = facts.facts(DRAWER)
        self.assertIn("enters_trigger", f)
        self.assertIn("draws", f)
        self.assertIn("small_body", f)

    def test_board_wipe(self):
        f = facts.facts(WIPE)
        self.assertIn("destroys", f)
        self.assertIn("hits_all", f)
        self.assertNotIn("protects", f)   # "can't be regenerated" is not protection

    def test_engine(self):
        f = facts.facts(ENGINE)
        self.assertIn("cast_trigger", f)
        self.assertIn("tokens", f)
        self.assertIn("engine", f)
        self.assertNotIn("flying", f)     # the token flies, not Talrand

    def test_text_given_to_a_token_is_not_this_cards(self):
        f = facts.facts(GIVER)
        self.assertIn("each_turn", f)     # Kuja's own trigger
        self.assertNotIn("cast_trigger", f)   # the token's quoted ability
        self.assertNotIn("deals_damage", f)

    def test_lands_get_only_their_type(self):
        self.assertEqual(facts.facts(card("Forest", "Basic Land - Forest", 0, "({T}: Add {G}.)")), ())

    def test_unknown_card(self):
        self.assertEqual(facts.facts({}), ())
        self.assertEqual(facts.facts({"name": "Sol Ring"}), ())          # no text, no type: nothing known
        self.assertEqual(facts.facts({"name": "X", "face_down": True, "type": "Creature"}), ())

    def test_features_per_verb(self):
        f = facts.features("attack", FLIER)
        self.assertEqual(f["card:fact:attack:flying"], 1.0)
        self.assertTrue(all(cards.is_card_feature(k) and cards.is_shared(k) for k in f))

    def test_card_memory_includes_facts(self):
        f = cards.features("hurt", ENGINE)
        self.assertIn("card:hurt:talrand_sky_summoner", f)   # this card's own number
        self.assertIn("card:fact:hurt:engine", f)            # shared with every engine


class CurrentKeywordsTest(unittest.TestCase):
    """The bridge sends the keywords a card has right now ("keywords")."""

    def test_attack_uses_keywords_right_now(self):
        hammered = dict(FLIER, keywords=["vigilance"])          # lost flying to Colossus Hammer
        f = facts.features("attack", hammered)
        self.assertNotIn("card:fact:attack:flying", f)
        self.assertIn("card:fact:attack:vigilance", f)
        greaves = dict(DRAWER, keywords=["haste", "shroud"])    # got them from Lightning Greaves
        self.assertIn("card:fact:attack:haste", facts.features("attack", greaves))

    def test_casting_keeps_the_printed_card(self):
        self.assertIn("card:fact:cast:flying", facts.features("cast", dict(FLIER, keywords=[])))

    def test_old_bridge_falls_back_to_printed_text(self):
        self.assertIn("card:fact:attack:flying", facts.features("attack", FLIER))

    def test_blocking_follows_current_keywords(self):
        from showdown.boys import threat
        bear = {"name": "Bear", "oracle": "", "power": 2, "toughness": 2}
        self.assertFalse(threat.can_block(bear, FLIER))                          # printed flying
        self.assertFalse(threat.can_block(bear, dict(FLIER, keywords=["flying"])))
        self.assertTrue(threat.can_block(bear, dict(FLIER, keywords=["vigilance"])))  # lost it
        self.assertTrue(threat.has_keyword(dict(bear, keywords=["reach"]), "reach"))


class SharedLearningTest(unittest.TestCase):
    def options(self):
        return [{"spell": 1.0, **cards.features("cast", DRAWER)}, {"pass": 1.0}]

    def test_facts_learn_at_full_speed_and_never_shrink(self):
        brain = Brain("prime", card_memory=True)
        brain.games, brain.critic["bias"] = 1, 0.5
        brain.learn([Step("play", self.options(), [0.5, 0.5], picked=0, turn=5)], reward=1.5)
        w = brain.weights["play"]
        general = w["spell"]
        self.assertGreater(general, 0)
        self.assertAlmostEqual(w["card:fact:cast:draws"], general)          # same as a general weight
        self.assertAlmostEqual(w["card:cast:elvish_visionary"], general * 0.5 * (1 - CARD_SHRINK))

    def test_plain_brain_ignores_facts(self):
        brain = Brain("plain")
        brain.weights["play"]["card:fact:cast:draws"] = 5.0
        self.assertEqual(brain.score("play", self.options()[0]), 0.0)

    def test_a_new_card_gets_the_facts_learned_from_others(self):
        """The point of it all: a card never seen before starts with an opinion."""
        brain = Brain("prime", card_memory=True)
        brain.weights["play"]["card:fact:cast:draws"] = 0.8
        unseen = card("Brand New Seer", "Creature - Human", 3, "When this creature enters, draw two cards.", 2, 2)
        self.assertAlmostEqual(brain.score("play", cards.features("cast", unseen)), 0.8)


if __name__ == "__main__":
    unittest.main()
