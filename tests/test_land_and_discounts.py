"""Land drops that unlock plays, and discounts from card text (Adam, 2026-12-08)."""

from __future__ import annotations

import unittest

from showdown.boys import discounts, mana


def land(cid, produces="R", tapped=False, oracle=""):
    return {"id": cid, "name": f"L{cid}", "type": "Land", "cmc": 0, "produces": produces,
            "tapped": tapped, "oracle": oracle}


LIGHTNING = {"id": 10, "name": "Bolt-ish", "type": "Instant", "cmc": 3, "cost": "{2}{R}",
             "oracle": "This spell costs {2} less to cast if you control a Wizard.\nIt deals 3 damage to any target."}
MAGE = {"id": 11, "name": "Mage", "type": "Legendary Creature — Human Wizard", "cmc": 3, "cost": "{2}{B}",
        "oracle": "Deathtouch\nWhenever you cast a noncreature spell, it deals 1 damage to each opponent."}


class DiscountTest(unittest.TestCase):
    def test_discount_from_text(self):
        me = {"battlefield": [land(i, "BR") for i in range(4)], "hand": [LIGHTNING, MAGE]}
        self.assertEqual(discounts.cost(LIGHTNING, me), 3)
        self.assertEqual(discounts.cost(LIGHTNING, me, (MAGE,)), 1)  # colored {R} stays
        self.assertEqual(discounts.enables(MAGE, LIGHTNING, me), 2)
        me["battlefield"].append(MAGE)
        self.assertEqual(discounts.cost(LIGHTNING, me), 1)

    def test_for_each_affinity_and_reducers(self):
        golem = {"id": 1, "type": "Artifact Creature", "cmc": 7, "cost": "{7}",
                 "oracle": "This spell costs {1} less to cast for each artifact you control."}
        rocks = [{"id": i, "type": "Artifact", "oracle": ""} for i in range(2, 5)]
        self.assertEqual(discounts.discount(golem, rocks), 3)
        nahiri = {"id": 9, "type": "Legendary Creature", "cmc": 6, "cost": "{4}{R}{W}", "oracle": "Affinity for Equipment"}
        self.assertEqual(discounts.discount(nahiri, [{"id": 5, "type": "Artifact — Equipment"}]), 1)
        electro = {"id": 6, "type": "Creature — Goblin Wizard",
                   "oracle": "Instant and sorcery spells you cast cost {1} less to cast."}
        self.assertEqual(discounts.discount({"id": 7, "type": "Sorcery", "cmc": 2}, [electro]), 1)
        self.assertEqual(discounts.discount({"id": 8, "type": "Creature", "cmc": 2}, [electro]), 0)
        # Affinity with its reminder text counts once, not twice.
        gambit = {"id": 20, "type": "Sorcery", "cmc": 7, "cost": "{5}{R}{R}", "oracle": "Affinity for Equipment "
                  "(This spell costs {1} less to cast for each Equipment you control.)\nCreate five 2/2 tokens."}
        self.assertEqual(discounts.discount(gambit, [{"id": 5, "type": "Artifact — Equipment"}]), 1)
        crystal = {"id": 21, "type": "Legendary Artifact", "oracle": "Red spells you cast cost {1} less to cast."}
        anarcho = {"id": 22, "type": "Creature", "oracle": "Each spell you cast that's red or green costs {1} less to cast."}
        shock = {"id": 23, "type": "Instant", "cmc": 1, "cost": "{R}"}
        self.assertEqual(discounts.discount(shock, [crystal, anarcho]), 2)
        self.assertEqual(discounts.cost(shock, {"battlefield": [crystal]}), 1)  # never below its colored symbols

    def test_kuja_replay_order(self):
        # 4 mana: Mage (3) then Lightning (1) both fit. Lightning first at 3 doesn't leave 3.
        me = {"battlefield": [land(i, "BR") for i in range(4)], "hand": [LIGHTNING, MAGE]}
        play_mage = {"is_spell": True, "card": MAGE, "description": ""}
        play_bolt = {"is_spell": True, "card": LIGHTNING, "description": ""}
        self.assertEqual(mana.combo_timing_features(play_mage, me, True), {"engine_first_fits": 1.0})
        self.assertEqual(mana.combo_timing_features(play_bolt, me, True), {"fuel_before_engine_fits": 1.0})
        self.assertEqual(mana.discount_features(play_mage, me, True), {"discount_enabler_first_fits": 1.0})
        self.assertEqual(mana.discount_features(play_bolt, me, True), {"discount_waits_for_enabler": 1.0})
        me["battlefield"].append(dict(MAGE, id=12))
        self.assertAlmostEqual(mana.discount_features(play_bolt, me, True)["spell_discounted"], 2 / 3)


class LandUnlockTest(unittest.TestCase):
    NELLY = {"id": 30, "name": "Nelly", "type": "Legendary Creature", "cmc": 3, "cost": "{1}{R}{R}",
             "commander": True, "commander_tax": 0, "oracle": ""}

    def test_nelly_replay(self):
        # Two lands out (one red, one colorless); hand of red cards and a Mountain and a colorless land.
        mountain = land(20, "R")
        wastes = land(21, "", oracle="{T}: Add {C}.")
        shock = {"id": 22, "type": "Instant", "cmc": 2, "cost": "{R}{R}", "oracle": ""}
        me = {"battlefield": [land(1, "R"), land(2, "", oracle="{T}: Add {C}.")],
              "hand": [mountain, wastes, shock], "command": [self.NELLY]}
        self.assertEqual(mana.land_unlocks(mountain, me), {"land_unlocks_play": 2 / 3, "land_unlocks_commander": 1.0})
        self.assertEqual(mana.land_unlocks(wastes, me), {})

    def test_tapped_land_and_treasure(self):
        tapland = land(20, "R", oracle="This land enters tapped.\n{T}: Add {R}.")
        treasure = {"id": 3, "type": "Token Artifact — Treasure", "produces": "WUBRG",
                    "oracle": "{T}, Sacrifice this token: Add one mana of any color."}
        bear = {"id": 4, "type": "Creature", "cmc": 3, "cost": "{2}{R}", "oracle": ""}
        me = {"battlefield": [land(1, "G"), treasure], "hand": [tapland, bear]}
        self.assertEqual(mana.land_unlocks(tapland, me), {})            # no mana this turn
        self.assertEqual(mana.land_unlocks(land(5, "G"), me), {"land_unlocks_play": 1 / 3})  # Treasure pays the {R}


if __name__ == "__main__":
    unittest.main()
