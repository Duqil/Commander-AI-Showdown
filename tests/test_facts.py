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


class OddWordingTest(unittest.TestCase):
    """Wordings that look like a keyword or an effect but mean the opposite."""

    def test_loses_flying_is_not_flying(self):
        hammer = card("Colossus Hammer", "Artifact - Equipment", 1,
                      "Equipped creature gets +10/+10 and loses flying.\nEquip {8}")
        f = facts.facts(hammer)
        self.assertIn("removes_abilities", f)
        self.assertIn("pumps", f)
        self.assertNotIn("flying", f)
        self.assertNotIn("gives_keyword", f)

    def test_loses_indestructible_is_not_protection(self):
        salvo = card("Rebel Salvo", "Instant", 3, "Rebel Salvo deals 5 damage to target creature or planeswalker. "
                     "That permanent loses indestructible until end of turn.")
        f = facts.facts(salvo)
        self.assertIn("deals_damage", f)
        self.assertNotIn("protects", f)

    def test_damage_to_me_is_a_cost(self):
        talisman = card("Talisman of Progress", "Artifact", 2,
                        "{T}: Add {C}.\n{T}: Add {W} or {U}. Talisman of Progress deals 1 damage to you.")
        arena = card("Phyrexian Arena", "Enchantment", 3,
                     "At the beginning of your upkeep, you draw a card and you lose 1 life.")
        for c in (talisman, arena):
            f = facts.facts(c)
            self.assertIn("costs_me_life", f)
            self.assertNotIn("deals_damage", f)
            self.assertNotIn("drains", f)

    def test_own_keyword_is_not_given_away(self):
        ghast = card("Bloodghast", "Creature - Vampire Spirit", 2,
                     "Bloodghast can't block.\nBloodghast has haste as long as an opponent has 10 or less life.", 2, 1)
        f = facts.facts(ghast)
        self.assertIn("haste", f)
        self.assertNotIn("gives_keyword", f)

    def test_for_each_is_not_a_board_wipe(self):
        aura = card("Strength of the Harvest", "Enchantment - Aura", 3,
                    "Enchant creature\nEnchanted creature gets +1/+1 for each creature and/or enchantment you control.")
        self.assertNotIn("hits_all", facts.facts(aura))


class KeywordsTakenTest(unittest.TestCase):
    """Colossus Hammer on a flyer vs on a ground creature (Adam, 2026-12-04)."""
    HAMMER = card("Colossus Hammer", "Artifact - Equipment", 1,
                  "Equipped creature gets +10/+10 and loses flying.\nEquip {8}")
    BEAR = card("Grizzly Bears", "Creature - Bear", 2, "", 2, 2)

    def decision(self, *cands):
        from showdown.boys import features
        st = {"turn": 9, "active_player": "1-A", "phase": "MAIN1", "you": "1-A", "stack_size": 0,
              "players": [{"name": n, "life": 40, "hand": [], "battlefield": []} for n in ("1-A", "2-B")]}
        d = {"state": st, "source": self.HAMMER, "api": "Attach", "params": {},
             "candidates": [dict(c, index=i, id=i + 1) for i, c in enumerate(cands)]}
        return features.target_options(d)

    def test_counts_only_keywords_the_target_has(self):
        self.assertEqual(facts.keywords_taken(self.HAMMER, FLIER), 1)
        self.assertEqual(facts.keywords_taken(self.HAMMER, self.BEAR), 0)
        self.assertEqual(facts.keywords_taken(self.BEAR, FLIER), 0)   # no "loses" at all

    def test_loses_all_abilities(self):
        elk = card("Kenrith's Transformation", "Enchantment - Aura", 2,
                   "Enchanted creature loses all abilities and is a green Elk creature with base power and toughness 3/3.")
        self.assertEqual(facts.keywords_taken(elk, FLIER), 2)          # flying and vigilance
        self.assertEqual(facts.keywords_taken(elk, self.BEAR), 0)

    def test_target_inputs(self):
        mine_flier, mine_bear = dict(FLIER, controller="1-A"), dict(self.BEAR, controller="1-A")
        theirs = dict(FLIER, controller="2-B")
        f = self.decision(mine_flier, mine_bear, theirs)
        self.assertEqual(f[0].get("help_takes_my_keyword"), 1.0)
        self.assertNotIn("help_takes_my_keyword", f[1])
        self.assertEqual(f[2].get("hurt_takes_their_keyword"), 1.0)
        brain = Brain("prime", card_memory=True)
        self.assertLess(brain.score("target", f[0]), brain.score("target", f[1]))  # starts out preferring the bear


class LiveKeywordsTakenTest(unittest.TestCase):
    def test_uses_keywords_right_now(self):
        hammer = KeywordsTakenTest.HAMMER
        self.assertEqual(facts.keywords_taken(hammer, dict(FLIER, keywords=["vigilance"])), 0)  # already lost it
        bear_with_wings = dict(KeywordsTakenTest.BEAR, keywords=["flying"])                    # given by an aura
        self.assertEqual(facts.keywords_taken(hammer, bear_with_wings), 1)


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
