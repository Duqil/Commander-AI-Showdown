"""Tests for "does this spell do anything now?" (showdown/boys/cast_value.py). No Forge needed."""

from __future__ import annotations

import unittest

from showdown.boys import brain, cast_value, features

RECONSTRUCT = {"name": "Reconstruct History", "type": "Sorcery", "cmc": 4, "cost": "{2}{R}{W}",
               "oracle": "Return up to one target artifact card ... from your graveyard to your hand."}
BOLT = {"name": "Lightning Bolt", "type": "Instant", "cmc": 1, "cost": "{R}"}
BEAR = {"name": "Bear", "type": "Creature", "cmc": 2, "cost": "{1}{G}", "power": 2, "toughness": 2}
AURA = {"name": "Pacifism", "type": "Enchantment - Aura", "cmc": 2, "cost": "{1}{W}"}

WIZARD = {"name": "Wizard Token", "type": "Token Creature - Wizard", "keywords": [],
          "oracle": "Whenever you cast a noncreature spell, this token deals 1 damage to each opponent."}
MAGECRAFT = {"name": "Storm-Kiln Artist", "type": "Creature", "keywords": [],
             "oracle": "Magecraft — Whenever you cast or copy an instant or sorcery spell, create a Treasure token."}
PROWESS = {"name": "Monk", "type": "Creature", "keywords": ["Prowess"],
           "oracle": "Prowess (Whenever you cast a noncreature spell, this creature gets +1/+1 until end of turn.)"}
SECOND = {"name": "Clarion Spirit", "type": "Enchantment", "keywords": [],
          "oracle": "Whenever you cast your second spell each turn, create a 1/1 white Spirit creature token with flying."}
SRAM = {"name": "Sram", "type": "Creature", "keywords": [],
        "oracle": "Whenever you cast an Aura, Equipment, or Vehicle spell, draw a card."}
FROM_EXILE = {"name": "Quintorius", "type": "Creature", "keywords": [],
              "oracle": "Whenever you cast a spell from exile, Quintorius deals 2 damage to each opponent."}
ON_TARGET = {"name": "Colleen", "type": "Creature", "keywords": [],
             "oracle": "Whenever you cast a spell that targets a creature you control, put a +1/+1 counter on it."}
MY_CMDR = dict(WIZARD, name="Kuja", commander=True)


def state(battlefield=(), cast_before=0, my_turn=True):
    return {"turn": 5, "you": "1-A", "active_player": "1-A" if my_turn else "2-B", "phase": "MAIN1",
            "stack_size": 0,
            "players": [{"name": "1-A", "life": 40, "hand": [], "battlefield": list(battlefield),
                         "graveyard": [], "spells_cast_this_turn": cast_before},
                        {"name": "2-B", "life": 40, "battlefield": [], "graveyard": []}]}


def option(i, card, **extra):
    return {"index": i, "card": card, "is_spell": True, "is_land": False, "is_ability": False,
            "zone": "Hand", "description": card["name"], **extra}


class CastTriggerTest(unittest.TestCase):
    def test_wizards_count_for_noncreature_spells_only(self):
        s = state([WIZARD, WIZARD, MAGECRAFT])
        self.assertEqual(cast_value.cast_triggers(RECONSTRUCT, s), 3)
        self.assertEqual(cast_value.cast_triggers(BEAR, s), 0)

    def test_prowess_counts_once(self):
        # The keyword, not also its reminder text.
        self.assertEqual(cast_value.cast_triggers(BOLT, state([PROWESS])), 1)

    def test_second_spell_needs_one_cast_before(self):
        self.assertEqual(cast_value.cast_triggers(BEAR, state([SECOND], cast_before=0)), 0)
        self.assertEqual(cast_value.cast_triggers(BEAR, state([SECOND], cast_before=1)), 1)
        self.assertEqual(cast_value.cast_triggers(BEAR, state([SECOND], cast_before=2)), 0)

    def test_type_lists_and_conditions(self):
        self.assertEqual(cast_value.cast_triggers(AURA, state([SRAM])), 1)
        self.assertEqual(cast_value.cast_triggers(BOLT, state([SRAM])), 0)
        self.assertEqual(cast_value.cast_triggers(BOLT, state([FROM_EXILE])), 0)
        self.assertEqual(cast_value.cast_triggers(BOLT, state([FROM_EXILE]), zone="Exile"), 1)
        self.assertEqual(cast_value.cast_triggers(BOLT, state([ON_TARGET])), 0)  # can't tell: not counted

    def test_commander_left_to_its_own_input(self):
        self.assertEqual(cast_value.cast_triggers(BOLT, state([MY_CMDR])), 0)


class PlayInputTest(unittest.TestCase):
    def test_dead_spell_is_disliked_but_triggers_can_save_it(self):
        dead = option(0, RECONSTRUCT, hits_nothing=True)
        alone = features.play_options({"state": state(), "options": [dead]})[0]
        self.assertEqual(alone["spell_hits_nothing"], 1.0)
        self.assertNotIn("cast_triggers_mine", alone)
        wizards = features.play_options({"state": state([WIZARD, WIZARD, WIZARD]), "options": [dead]})[0]
        self.assertEqual(wizards["spell_hits_nothing"], 1.0)
        self.assertEqual(wizards["cast_triggers_mine"], 1.0)  # 3 triggers
        b = brain.Brain(name="t")
        self.assertGreater(b.score("play", wizards), b.score("play", alone))
        self.assertLess(brain.DEFAULT_WEIGHTS["spell_hits_nothing"], 0)

    def test_no_flag_for_lands_and_live_spells(self):
        feats = features.play_options({"state": state(), "options": [option(0, BOLT)]})[0]
        self.assertNotIn("spell_hits_nothing", feats)


if __name__ == "__main__":
    unittest.main()
