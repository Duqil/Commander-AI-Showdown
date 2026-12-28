"""Teaming up WITH the table's leader costs reward; hitting them during a gang-up pays a bit
(reward.py, "Teaming up with the leader", Adam 2026-12-27)."""

import unittest

from showdown.boys.brain import Step
from showdown.boys.reward import (DAMAGE, GANG_HIT_LEADER, GANG_WITH_LEADER, GANG_WITH_LEADER_LEAD,
                                  OFFER_MADE, gang_with_leader_cost)


def state(you="1-A", lives=(30, 40, 20, 25), turn=9):
    # Threat scores (hand 3 each): 4.5, 5.5, 3.5, 4.0 -> 2-B leads, by (5.5/4.5 - 1.1) / 0.9.
    names = ["1-A", "2-B", "3-C", "4-D"]
    return {"turn": turn, "active_player": you, "you": you, "phase": "MAIN1", "stack_size": 0,
            "players": [{"name": n, "life": l, "hand_size": 3, "battlefield": [], "hand": []}
                        for n, l in zip(names, lives)]}


LEAD = (5.5 / 4.5 - 1.1) / 0.9
DEALS = {"active": [], "trust": {}, "protected": [], "gang_targets": [], "grudges": []}


class CostTest(unittest.TestCase):
    def test_cost_grows_with_the_lead(self):
        self.assertAlmostEqual(gang_with_leader_cost(0.0), GANG_WITH_LEADER)
        self.assertAlmostEqual(gang_with_leader_cost(1.0), GANG_WITH_LEADER + GANG_WITH_LEADER_LEAD)
        self.assertLess(gang_with_leader_cost(1.0), gang_with_leader_cost(0.5) < 0)

    def test_only_the_leader_and_never_me(self):
        from showdown.bots.boy_bot import _with_leader_cost
        self.assertAlmostEqual(_with_leader_cost(state(), "2-B"), gang_with_leader_cost(LEAD))
        self.assertEqual(_with_leader_cost(state(), "3-C"), 0.0)
        self.assertEqual(_with_leader_cost(state(you="2-B"), "2-B"), 0.0)  # I lead: not "teaming with the leader"

    def test_answering_a_gang_up_with_a_2v2_is_free(self):
        from showdown.bots.boy_bot import _with_leader_cost
        others = {"gangs": [{"members": ["4-D", "3-C"], "against": "2-B"}]}
        self.assertEqual(_with_leader_cost(state(), "2-B", others), 0.0)  # 3-C + 4-D teamed up: me + leader = 2v2
        mine = {"gangs": [{"members": ["1-A", "3-C"], "against": "4-D"}]}
        self.assertLess(_with_leader_cost(state(), "2-B", mine), 0.0)  # not "the other two"
        three = state(lives=(30, 40, 20, 0))
        three["players"][3]["lost"] = True
        lone = {"gangs": [{"members": ["3-C", "4-D"], "against": "2-B"}]}
        self.assertLess(_with_leader_cost(three, "2-B", lone), 0.0)  # 4-D is out: no 2v2 to answer

    def test_no_free_2v2_with_a_runaway_leader(self):
        from showdown.bots.boy_bot import _with_leader_cost
        runaway = state(lives=(30, 40, 20, 25))
        runaway["players"][1]["hand_size"] = 9  # 2-B: 8.5 vs next 4.5 -> 1.5x+
        others = {"gangs": [{"members": ["3-C", "4-D"], "against": "2-B"}]}
        cost = _with_leader_cost(runaway, "2-B", others)
        self.assertLess(cost, 0.0)
        self.assertEqual(cost, _with_leader_cost(runaway, "2-B"))  # same as with no gang-up around


class BoyTest(unittest.TestCase):
    def setUp(self):
        from showdown.bots.boy_bot import BoyBot
        self.boy = BoyBot("gang-leader-test", learn=False, explore=False)

    def offer(self, to):
        w = self.boy.brain.weights
        w["offer_whether"]["make_offer"] = 10.0
        w["offer_type"]["type_gang_up"] = 10.0
        w["offer"]["gang_pointless"] = 0.0
        w["offer"]["gang_to_threat_rank"] = 0.0
        w["offer"]["gang_with_leader_lead"] = 0.0
        w["offer"]["gang_to_is_leader"] = 20.0 if to == "2-B" else -20.0
        offer = self.boy.offer_deal({"state": state(), "deals": DEALS})
        return offer, self.boy.steps[-1]

    def test_offer_to_the_leader_pays(self):
        offer, which = self.offer("2-B")
        self.assertEqual((offer["type"], offer["to"]), ("gang_up", "2-B"))
        self.assertAlmostEqual(which.deal_bonus, gang_with_leader_cost(LEAD))
        self.assertAlmostEqual(self.boy.steps[-3].deal_bonus, OFFER_MADE)  # "offer at all?" unchanged

    def test_offer_to_someone_else_is_free(self):
        offer, which = self.offer("3-C")
        self.assertNotEqual(offer["to"], "2-B")
        self.assertEqual(which.deal_bonus, 0.0)

    def answer(self, offerer):
        self.boy.brain.weights["answer"]["accept"] = 20.0
        view = {"state": state(you="3-C"), "deals": DEALS,
                "offer": {"id": 4, "kind": "gang_up", "a": offerer, "b": "3-C", "against": "4-D", "rounds": 2}}
        self.assertTrue(self.boy.answer_deal(view))
        return self.boy.steps[-1]

    def test_accepting_the_leaders_gang_up_pays(self):
        self.assertAlmostEqual(self.answer("2-B").deal_bonus, gang_with_leader_cost(LEAD))

    def test_accepting_the_leaders_2v2_answer_is_free(self):
        self.boy.brain.weights["answer"]["accept"] = 20.0
        deals = {**DEALS, "gangs": [{"members": ["1-A", "4-D"], "against": "2-B"}]}
        view = {"state": state(you="3-C"), "deals": deals,
                "offer": {"id": 5, "kind": "gang_up", "a": "2-B", "b": "3-C", "against": "1-A", "rounds": 2}}
        self.assertTrue(self.boy.answer_deal(view))
        self.assertEqual(self.boy.steps[-1].deal_bonus, 0.0)

    def test_accepting_someone_elses_gang_up_is_free(self):
        self.assertEqual(self.answer("1-A").deal_bonus, 0.0)

    def test_hitting_the_leader_in_a_gang_up_pays_extra(self):
        def bonus(gang_targets):
            self.boy.gang_leader, self.boy.combat_hits, self.boy.attacked = {}, {}, {}
            decision = {"kind": "attack", "state": state(), "deals": {**DEALS, "gang_targets": gang_targets},
                        "defenders": [{"index": 1, "name": "2-B", "is_player": True}],
                        "attackers": [{"id": 7, "name": "Bear", "power": 3, "can_attack": [1]}]}
            self.boy.brain.weights["attack"]["attack"] = 50.0  # make sure it attacks
            self.boy.declare_attackers(decision)
            self.boy.combat_hits[(9, 7, "2-B")] = 3
            return self.boy._attack_bonus(self.boy.steps[-1])
        plain, ganging = bonus([]), bonus(["2-B"])
        self.assertGreater(plain, 0)
        self.assertAlmostEqual(ganging - plain, 3 * GANG_HIT_LEADER)
        self.assertLess(GANG_HIT_LEADER, DAMAGE)  # a small extra, not a new main goal


if __name__ == "__main__":
    unittest.main()
