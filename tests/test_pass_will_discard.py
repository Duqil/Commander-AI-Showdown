"""Passing my last main phase with more than 7 cards means discarding at the end of
the turn (mana.discard_on_pass, Adam 2026-12-28 Anhelo replay): a learnable input."""

import unittest

from showdown.boys import explain, mana
from showdown.boys.brain import DEFAULT_WEIGHTS


def card(cid, ctype="Creature — Human", cmc=2, oracle=""):
    return {"id": cid, "name": f"C{cid}", "type": ctype, "cmc": cmc, "cost": "", "oracle": oracle}


CONCIERGE = {"is_spell": True, "card": card(1), "description": ""}


def me(hand_size, battlefield=()):
    return {"hand": [card(i) for i in range(hand_size)], "battlefield": list(battlefield)}


class DiscardOnPassTest(unittest.TestCase):
    def test_eight_cards_last_main(self):
        self.assertEqual(mana.discard_on_pass(me(8), [CONCIERGE], "MAIN2", True), {"pass_will_discard": 1.0})

    def test_counts_cards_up_to_three(self):
        self.assertEqual(mana.discard_on_pass(me(9), [CONCIERGE], "MAIN2", True), {"pass_will_discard": 2.0})
        self.assertEqual(mana.discard_on_pass(me(12), [CONCIERGE], "MAIN2", True), {"pass_will_discard": 3.0})

    def test_seven_is_fine(self):
        self.assertEqual(mana.discard_on_pass(me(7), [CONCIERGE], "MAIN2", True), {})

    def test_only_my_second_main_phase(self):
        self.assertEqual(mana.discard_on_pass(me(8), [CONCIERGE], "MAIN1", True), {})  # combat and main 2 still to come
        self.assertEqual(mana.discard_on_pass(me(8), [CONCIERGE], "MAIN2", False), {})

    def test_nothing_playable_from_hand(self):
        ability = {"is_spell": False, "card": card(20, "Artifact"), "description": "{2}: draw"}
        self.assertEqual(mana.discard_on_pass(me(8), [ability], "MAIN2", True), {})

    def test_a_land_drop_counts_as_playable(self):
        land = {"is_land": True, "card": card(21, "Land", 0), "description": ""}
        self.assertEqual(mana.discard_on_pass(me(8), [land], "MAIN2", True), {"pass_will_discard": 1.0})

    def test_no_maximum_hand_size(self):
        tower = card(30, "Land", 0, "You have no maximum hand size.\n{T}: Add {C}.")
        self.assertEqual(mana.discard_on_pass(me(9, [tower]), [CONCIERGE], "MAIN2", True), {})

    def test_learnable_start_and_explained(self):
        self.assertEqual(DEFAULT_WEIGHTS["pass_will_discard"], -1.0)
        self.assertIn("pass_will_discard", explain.LABELS)


if __name__ == "__main__":
    unittest.main()
