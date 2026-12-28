"""Passing my main phase with nothing to hold mana for gets its own learnable input
(mana.nothing_to_hold_on_pass, Adam 2026-12-28), so empty passes stop sharing
credit with smart holds."""

import unittest

from showdown.boys import explain, mana
from showdown.boys.brain import DEFAULT_WEIGHTS

NOTHING = {"pass_with_nothing_to_hold": 1.0}


def land(cid, tapped=False):
    return {"id": cid, "name": f"L{cid}", "type": "Land", "cmc": 0, "produces": "G", "tapped": tapped, "oracle": ""}


def card(cid, ctype, cmc, oracle=""):
    return {"id": cid, "name": f"S{cid}", "type": ctype, "cmc": cmc, "cost": "", "oracle": oracle}


def spell(c):
    return {"is_spell": True, "card": c, "description": ""}


BEAR = card(1, "Creature — Bear", 2)
SHOCK = card(2, "Instant", 1, "Shock deals 2 damage to any target.")


class NothingToHoldTest(unittest.TestCase):
    def test_empty_pass(self):
        me = {"battlefield": [land(i) for i in range(4)], "hand": [BEAR]}
        self.assertEqual(mana.nothing_to_hold_on_pass(me, [spell(BEAR)], True), NOTHING)

    def test_not_outside_my_main_phase(self):
        me = {"battlefield": [land(i) for i in range(4)], "hand": [BEAR]}
        self.assertEqual(mana.nothing_to_hold_on_pass(me, [spell(BEAR)], False), {})

    def test_nothing_castable_is_not_a_choice(self):
        me = {"battlefield": [land(1)], "hand": []}
        self.assertEqual(mana.nothing_to_hold_on_pass(me, [], True), {})

    def test_an_instant_i_can_pay_for_is_a_real_hold(self):
        me = {"battlefield": [land(i) for i in range(4)], "hand": [BEAR, SHOCK]}
        self.assertEqual(mana.nothing_to_hold_on_pass(me, [spell(BEAR), spell(SHOCK)], True), {})

    def test_an_instant_i_cant_pay_for_is_not(self):
        me = {"battlefield": [land(1, tapped=True)], "hand": [SHOCK, card(3, "Artifact", 0)]}
        self.assertEqual(mana.nothing_to_hold_on_pass(me, [spell(card(3, "Artifact", 0))], True), NOTHING)

    def test_flash_counts_as_something_to_hold(self):
        flash = card(4, "Creature — Faerie", 2, "Flash\nFlying")
        me = {"battlefield": [land(i) for i in range(4)], "hand": [BEAR, flash]}
        self.assertEqual(mana.nothing_to_hold_on_pass(me, [spell(BEAR), spell(flash)], True), {})

    def test_an_ability_is_something_to_hold_but_a_land_ability_is_not(self):
        me = {"battlefield": [land(i) for i in range(4)], "hand": [BEAR]}
        ability = {"is_spell": False, "card": card(5, "Artifact Creature", 3), "description": "{2}: draw"}
        fetch = {"is_spell": False, "card": land(6), "description": "{T}, sacrifice: search"}
        self.assertEqual(mana.nothing_to_hold_on_pass(me, [spell(BEAR), ability], True), {})
        self.assertEqual(mana.nothing_to_hold_on_pass(me, [spell(BEAR), fetch], True), NOTHING)

    def test_learnable_start_and_explained(self):
        self.assertEqual(DEFAULT_WEIGHTS["pass_with_nothing_to_hold"], -1.5)
        self.assertIn("pass_with_nothing_to_hold", explain.LABELS)


if __name__ == "__main__":
    unittest.main()
