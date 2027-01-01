"""Tests for recent-damage tracking (showdown/damage.py). No Forge needed."""

from __future__ import annotations

import unittest

from showdown.boys import features, threat
from showdown.damage import DamageTracker


def kuja_table(turn=10):
    """B (Kuja) has only a 0/1 Wizard token; D has a 5/5. You are A."""
    wizard = {"id": 441, "name": "Wizard Token", "type": "Creature Wizard", "cmc": 0,
              "power": 0, "toughness": 1, "token": True, "controller": "2-B"}
    beast = {"id": 30, "name": "Beast", "type": "Creature", "cmc": 5, "power": 5, "toughness": 5,
             "controller": "4-D"}
    return {"turn": turn, "you": "1-A", "active_player": "1-A", "phase": "MAIN1", "stack_size": 0,
            "players": [
                {"name": "1-A", "life": 30, "hand_size": 3, "battlefield": []},
                {"name": "2-B", "life": 40, "hand_size": 3, "battlefield": [wizard]},
                {"name": "3-C", "life": 30, "hand_size": 3, "battlefield": []},
                {"name": "4-D", "life": 30, "hand_size": 3, "battlefield": [beast]},
            ]}


class DamageTrackerTest(unittest.TestCase):
    def ping_everyone(self, tracker, times):
        for _ in range(times):
            for who in ("1-A", "3-C", "4-D"):
                tracker.see_log(f"Wizard Token (441) deals 2 non-combat damage to {who}.")

    def test_counts_damage_by_player_and_card(self):
        tracker = DamageTracker()
        tracker.annotate(kuja_table(turn=9))
        self.ping_everyone(tracker, 3)
        tracker.see_log("Wizard Token (441) deals 2 damage to Beast (30).")  # creatures don't count
        state = kuja_table(turn=10)
        tracker.annotate(state)
        kuja = state["players"][1]
        self.assertEqual(kuja["recent_damage_to"], {"1-A": 6, "3-C": 6, "4-D": 6})
        self.assertEqual(kuja["battlefield"][0]["recent_damage"], 18)

    def test_old_damage_is_forgotten(self):
        tracker = DamageTracker()
        tracker.annotate(kuja_table(turn=5))
        self.ping_everyone(tracker, 1)
        state = kuja_table(turn=9)   # 4 players: turn 5 is more than a round ago
        tracker.annotate(state)
        self.assertEqual(state["players"][1]["recent_damage_to"], {})

    def test_kuja_engine_is_seen_as_a_threat(self):
        state = kuja_table()
        self.assertEqual(threat.leader(state), "4-D")          # power alone: the 5/5 looks scarier
        tracker = DamageTracker()
        tracker.annotate(kuja_table(turn=9))
        self.ping_everyone(tracker, 4)                          # 8 to each of us last round
        tracker.annotate(state)
        self.assertEqual(threat.leader(state), "2-B")
        self.assertAlmostEqual(threat.danger_to_me(state), 8 / 30)

    def test_boys_like_removing_the_pinger(self):
        tracker = DamageTracker()
        tracker.annotate(kuja_table(turn=9))
        self.ping_everyone(tracker, 3)
        state = kuja_table()
        tracker.annotate(state)
        wizard, beast = state["players"][1]["battlefield"][0], state["players"][3]["battlefield"][0]
        decision = {"state": state, "description": "Destroy target creature.", "api": "Destroy",
                    "params": {}, "suggested": [1], "min": 1, "max": 1,
                    "candidates": [{**wizard, "index": 0, "is_player": False},
                                   {**beast, "index": 1, "is_player": False}]}
        feats = features.target_options(decision)
        self.assertEqual(feats[0]["hurt_damage_dealer"], 1.0)
        self.assertEqual(feats[1]["hurt_damage_dealer"], 0.0)

    def test_combat_hits_per_creature_and_turn(self):
        """Each creature's combat damage, so a Boy can judge each attack on its own."""
        tracker = DamageTracker()
        tracker.annotate(kuja_table(turn=10))
        tracker.see_log("Beast (30) deals 5 combat damage to 2-B.")
        tracker.see_log("Beast (30) deals 2 combat damage to 2-B.")        # double strike: two lines
        tracker.see_log("Wizard Token (441) deals 1 non-combat damage to 4-D.")  # not combat
        state = kuja_table(turn=11)
        tracker.annotate(state)
        self.assertEqual(state["players"][3]["combat_hits"], [[10, 30, "2-B", 7]])
        self.assertEqual(state["players"][1]["combat_hits"], [])

    def test_healing_over_the_last_two_rounds(self):
        """Every rise in life counts as healing, for two rounds (8 turns with 4 players)."""
        tracker = DamageTracker()
        tracker.annotate(kuja_table(turn=3))
        tracker.see_log("Life: 3-C 30 > 36")      # turn 3: more than two rounds ago at turn 11
        tracker.annotate(kuja_table(turn=4))
        tracker.see_log("Life: Life: 3-C 36 > 40")  # as the live feed sends it
        tracker.see_log("Life: 3-C 40 > 37")      # losing life isn't negative healing
        tracker.see_log("Life: 2-B 40 > 43")
        state = kuja_table(turn=11)
        tracker.annotate(state)
        by_name = {p["name"]: p["recent_life_gain"] for p in state["players"]}
        self.assertEqual(by_name, {"1-A": 0, "2-B": 3, "3-C": 4, "4-D": 0})
        state = kuja_table(turn=12)             # turn 4 is now too old as well
        tracker.annotate(state)
        self.assertEqual(state["players"][2]["recent_life_gain"], 0)

    def test_healing_is_a_small_capped_threat(self):
        state = kuja_table()
        plain = threat.threat_score(state["players"][2])
        state["players"][2]["recent_life_gain"] = 8
        self.assertAlmostEqual(threat.threat_score(state["players"][2]) - plain, 2.0)  # 4 life = 1 power
        state["players"][2]["recent_life_gain"] = 100   # one huge heal (a life swap)
        self.assertAlmostEqual(threat.threat_score(state["players"][2]) - plain, 5.0)  # capped
        self.assertEqual(threat.leader(state), "4-D")   # still behind the 5/5

    def test_attack_and_spell_targets_see_healing(self):
        state = kuja_table()
        state["players"][2]["recent_life_gain"] = 10
        self.assertEqual(features.heal_input(state["players"][2]), 0.5)
        self.assertEqual(features.heal_input(state["players"][3]), 0.0)
        self.assertEqual(features.heal_input(state["players"][0] | {"recent_life_gain": 50}), 1.0)


if __name__ == "__main__":
    unittest.main()
