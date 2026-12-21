"""The blocking handover (step 3): Prime declares his own blocks."""

import unittest

from showdown.boys import block
from showdown.bots.boy_bot import BoyBot


def _decision(attackers, blockers, life=20):
    state = {"you": "me", "turn": 6, "phase": "COMBAT_DECLARE_BLOCKERS", "players": [
        {"name": "me", "life": life, "battlefield": blockers, "hand": [], "graveyard": [], "command": []},
        {"name": "opp", "life": 40, "battlefield": attackers, "hand": [], "graveyard": [], "command": []}]}
    return {"kind": "block", "state": state, "attackers": attackers, "blockers": blockers}


BEAR = {"id": 1, "name": "Bear", "power": 2, "toughness": 2, "cmc": 2, "can_block": [10, 11], "forge_blockers": [10]}
WALL = {"id": 10, "name": "Wall", "power": 0, "toughness": 5, "cmc": 2}
ELF = {"id": 11, "name": "Elf", "power": 1, "toughness": 1, "cmc": 1}


class FightTest(unittest.TestCase):
    def test_fights(self):
        table = {}
        self.assertEqual(block.fight(BEAR, WALL, table), (False, False))
        self.assertEqual(block.fight(BEAR, ELF, table), (False, True))
        fs = dict(ELF, power=2, keywords=["first strike"])
        self.assertEqual(block.fight(BEAR, fs, {}), (True, False))
        dt = dict(ELF, keywords=["deathtouch"])
        self.assertEqual(block.fight(BEAR, dt, {}), (True, True))

    def test_options(self):
        d = _decision([BEAR], [WALL, ELF], life=2)
        opts = block.block_options(BEAR, [WALL, ELF], d, incoming=2)
        self.assertEqual(opts[0]["block_none_lethal"], 1.0)
        self.assertEqual(opts[1]["forge_suggested"], 1.0)
        self.assertEqual(opts[1]["block_free"], 1.0)
        self.assertEqual(opts[2]["block_chump"], 1.0)


class BlockHandoverTest(unittest.TestCase):
    def test_off_until_switched_on(self):
        bot = BoyBot("tester_block_off", learn=False, seed=1)
        bot.brain.forge_hint_dropout.pop("block", None)
        self.assertIsNone(bot.declare_blockers(_decision([BEAR], [WALL, ELF])))

    def test_on_gives_legal_blocks(self):
        bot = BoyBot("tester_block_on", learn=False, seed=1)
        bot.brain.forge_hint_dropout["block"] = 0.33
        got = bot.declare_blockers(_decision([BEAR], [WALL, ELF]))
        self.assertTrue(set(got) <= {"10", "11"})
        self.assertTrue(all(v == 1 for v in got.values()))

    def test_menace_not_blocked_alone(self):
        bot = BoyBot("tester_block_menace", learn=False, seed=1)
        bot.brain.forge_hint_dropout["block"] = 0.33
        m = dict(BEAR, keywords=["menace"])
        self.assertEqual(bot.declare_blockers(_decision([m], [WALL, ELF])), {})


if __name__ == "__main__":
    unittest.main()
