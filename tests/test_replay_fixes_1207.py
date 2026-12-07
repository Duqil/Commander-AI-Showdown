"""Fixes from Adam's replay notes (2026-12-07): attack taxes (Ghostly Prison)
and staying home when blockers could keep me alive. No Forge needed."""

from __future__ import annotations

import unittest

from showdown.boys import features, mana, threat
from showdown.bots.boy_bot import BoyBot
from showdown.bots.simple_bot import SimpleBot

PRISON = {"id": 90, "name": "Prison", "type": "Enchantment", "cmc": 3,
          "oracle": "Creatures can't attack you unless their controller pays {2} for each creature they "
                    "control that's attacking you."}


def land(cid, tapped=False):
    return {"id": cid, "name": f"L{cid}", "type": "Land", "cmc": 0, "produces": "W", "tapped": tapped, "oracle": ""}


def creature(cid, power, oracle="", **extra):
    return {"id": cid, "name": f"C{cid}", "type": "Creature", "cmc": 3, "power": power, "toughness": power,
            "oracle": oracle, **extra}


def table(mine=(), lands=3, b_board=(), c_board=(), my_life=40, hand=()):
    me = {"name": "1-A", "life": my_life, "battlefield": list(mine) + [land(100 + i) for i in range(lands)],
          "hand": list(hand), "hand_size": len(hand)}
    b = {"name": "2-B", "life": 40, "battlefield": list(b_board), "hand": [], "hand_size": 3}
    c = {"name": "3-C", "life": 40, "battlefield": list(c_board), "hand": [], "hand_size": 3}
    return {"turn": 9, "active_player": "1-A", "you": "1-A", "phase": "MAIN1", "stack_size": 0,
            "players": [me, b, c]}


def attack_decision(state, attackers, mana_open):
    return {"kind": "attack", "state": state, "attackers": attackers, "mana_open": mana_open,
            "defenders": [{"index": 0, "name": "2-B", "is_player": True},
                          {"index": 1, "name": "3-C", "is_player": True}]}


class AttackTaxTest(unittest.TestCase):
    def test_only_pay_what_we_can(self):
        # 2-B has a Prison: {2} per attacker. 3 mana open: one creature can go there.
        attackers = [dict(creature(i, 4), can_attack=[0, 1], attack_tax={"0": 2}) for i in (1, 2, 3)]
        state = table(mine=attackers, b_board=[PRISON, creature(50, 9)], c_board=[creature(51, 9)])
        d = attack_decision(state, attackers, 3)
        attacks = SimpleBot().declare_attackers(d)
        self.assertLessEqual(sum(1 for t in attacks.values() if t == 0), 1)
        for seed in range(5):
            attacks = BoyBot("tester_tax", learn=False, seed=seed).declare_attackers(d)
            self.assertLessEqual(sum(1 for t in attacks.values() if t == 0), 1)

    def test_tax_feature(self):
        attacker = dict(creature(1, 4), can_attack=[0, 1], attack_tax={"0": 2})
        d = attack_decision(table(mine=[attacker], b_board=[PRISON]), [attacker], 4)
        feats, targets = features.attack_options(attacker, d, features.attack_context(d))
        self.assertEqual(feats[targets.index(0)]["attack_tax"], 0.5)   # 2 of my 4 mana
        self.assertEqual(feats[targets.index(1)]["attack_tax"], 0.0)
        d["mana_open"] = 1                                             # can't pay: not offered
        feats, targets = features.attack_options(attacker, d, features.attack_context(d))
        self.assertNotIn(0, targets)

    def test_main_phase_spell_eats_the_tax(self):
        ready = creature(1, 4)
        big = {"id": 7, "name": "Big", "type": "Creature", "cmc": 3, "oracle": ""}
        small = {"id": 8, "name": "Small", "type": "Creature", "cmc": 1, "oracle": ""}
        state = table(mine=[ready], lands=3, b_board=[PRISON])
        self.assertEqual(mana.attack_tax_on(state["players"][1]), 2)
        self.assertEqual(mana.eats_attack_tax({"is_spell": True, "card": big}, state), {"spell_eats_attack_tax": 1.0})
        self.assertEqual(mana.eats_attack_tax({"is_spell": True, "card": small}, state), {})  # 2 left: enough
        state["phase"] = "MAIN2"
        self.assertEqual(mana.eats_attack_tax({"is_spell": True, "card": big}, state), {})


class LethalRangeTest(unittest.TestCase):
    def test_blocks_can_save_me(self):
        # The replay: at 6 life, the table hits for 9 next round. Two blockers
        # stop the 5 and the 3: 1 gets through. Worth staying home.
        mine = [creature(1, 3), creature(2, 2)]
        state = table(mine=mine, my_life=6, b_board=[creature(50, 5), creature(51, 1)], c_board=[creature(52, 3)])
        self.assertTrue(threat.blocks_can_save_me(state))
        # Hopeless: far too much even with both blockers.
        state = table(mine=mine, my_life=6, b_board=[creature(50, 9), creature(51, 9)], c_board=[creature(52, 9)])
        self.assertFalse(threat.blocks_can_save_me(state))
        # Safe anyway.
        state = table(mine=mine, my_life=30, b_board=[creature(50, 5)])
        self.assertFalse(threat.blocks_can_save_me(state))
        # A creature that can't block doesn't count.
        mine = [creature(1, 3, oracle="This creature can't block.")]
        state = table(mine=mine, my_life=6, b_board=[creature(50, 5), creature(51, 1)], c_board=[creature(52, 3)])
        self.assertFalse(threat.blocks_can_save_me(state))

    def test_stay_home_feature(self):
        attacker = dict(creature(1, 3), can_attack=[0, 1])
        state = table(mine=[attacker, creature(2, 2)], my_life=6, b_board=[creature(50, 5), creature(51, 1)],
                      c_board=[creature(52, 3)])
        d = attack_decision(state, [attacker], 0)
        feats, targets = features.attack_options(attacker, d, features.attack_context(d))
        self.assertEqual(feats[0]["home_blocks_save_me"], 1.0)


if __name__ == "__main__":
    unittest.main()
