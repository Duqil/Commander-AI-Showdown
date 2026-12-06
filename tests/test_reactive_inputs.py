"""Holding a counter while ahead, card-text facts by timing, and spells with only my own targets."""
import unittest

from showdown.boys import cards, features, mana, removal


def creature(cid, power=2):
    return {"id": cid, "name": f"C{cid}", "type": "Creature", "cmc": 2, "power": power, "toughness": power}


def state(you="1-A", active="1-A", phase="MAIN1", stack=0, mine=None, theirs=None):
    return {"turn": 5, "you": you, "active_player": active, "phase": phase, "stack_size": stack,
            "players": [{"name": "1-A", "life": 40, "battlefield": mine or []},
                        {"name": "2-B", "life": 40, "battlefield": theirs or []},
                        {"name": "3-C", "life": 40, "battlefield": []}]}


STALL_OUT = {"name": "Stall Out", "type": "Sorcery", "cmc": 2,
             "oracle": "Tap target creature or Vehicle, then put three stun counters on it."}
GIANT_GROWTH = {"name": "Giant Growth", "type": "Instant", "cmc": 1, "oracle": "Target creature gets +3/+3 until end of turn."}
SWORDS = {"name": "Swords to Plowshares", "type": "Instant", "cmc": 1,
          "oracle": "Exile target creature. Its controller gains life equal to its power."}
BOLT = {"name": "Lightning Bolt", "type": "Instant", "cmc": 1, "oracle": "Lightning Bolt deals 3 damage to any target."}


class OnlyMyTargets(unittest.TestCase):
    def test_stall_out_with_only_my_creature(self):
        opt = {"is_spell": True, "card": STALL_OUT}
        self.assertTrue(removal.only_my_targets(opt, state(mine=[creature(1)])))
        self.assertFalse(removal.only_my_targets(opt, state(mine=[creature(1)], theirs=[creature(9)])))

    def test_friendly_and_player_spells_dont_count(self):
        self.assertFalse(removal.only_my_targets({"is_spell": True, "card": GIANT_GROWTH}, state(mine=[creature(1)])))
        self.assertFalse(removal.only_my_targets({"is_spell": True, "card": BOLT}, state(mine=[creature(1)])))

    def test_removal_with_only_my_creature(self):
        self.assertTrue(removal.only_my_targets({"is_spell": True, "card": SWORDS}, state(mine=[creature(1)])))


class LeadHold(unittest.TestCase):
    def test_counter_ahead_scales_with_lead(self):
        me = {"name": "1-A", "hand": [{"id": 5, "name": "Counterspell", "type": "Instant", "cmc": 2,
                                        "oracle": "Counter target spell."}],
              "battlefield": [{"name": "Island", "type": "Land", "tapped": False}] * 4}
        big = {"is_spell": True, "card": {"id": 6, "name": "Whale", "type": "Creature", "cmc": 3}}
        behind = mana.tap_out_features(big, me, True, None)
        self.assertNotIn("taps_out_holding_counter_ahead", behind)
        self.assertEqual(mana.tap_out_features(big, me, True, 0.0)["taps_out_holding_counter_ahead"], 0.5)
        self.assertEqual(mana.tap_out_features(big, me, True, 1.0)["taps_out_holding_counter_ahead"], 1.0)


class FactsByTiming(unittest.TestCase):
    def test_verb_follows_the_moment(self):
        self.assertEqual(cards.fact_verb("cast", []), "cast")
        self.assertEqual(cards.fact_verb("cast", ["their_turn", "combat"]), "cast_combat")
        self.assertEqual(cards.fact_verb("cast", ["their_turn", "combat", "respond"]), "cast_respond")
        self.assertEqual(cards.fact_verb("use", ["their_turn"]), "use_their_turn")

    def test_answer_gets_respond_facts_only(self):
        opt = {"is_spell": True, "card": SWORDS}
        mine = cards.play_features(opt, state())
        answer = cards.play_features(opt, state(active="2-B", stack=1))
        self.assertTrue(any(k.startswith("card:fact:cast:") for k in mine))
        self.assertFalse(any(k.startswith("card:fact:cast:") for k in answer))
        self.assertTrue(any(k.startswith("card:fact:cast_respond:") for k in answer))
        self.assertIn("card:cast:swords_to_plowshares", answer)  # the card's own number stays


if __name__ == "__main__":
    unittest.main()
