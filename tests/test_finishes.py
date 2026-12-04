"""Tests for the spell-finish watcher (showdown/finishes.py).

Run with:  python -m unittest tests.test_finishes -v
"""

import unittest

from showdown.finishes import FinishWatcher, annotate, best_plan
from showdown.viewer.events import make_event


def land(i, tapped=False):
    return {"id": i, "name": "Mountain", "type": "Basic Land - Mountain", "produces": "R", "tapped": tapped}


def card(i, name, type_, cost, cmc, oracle, **more):
    return {"id": i, "name": name, "type": type_, "cost": cost, "cmc": cmc, "oracle": oracle, **more}


BOLT = card(10, "Bolt", "Instant", "{R}", 1, "Bolt deals 3 damage to any target.")
BLAST = card(11, "Blast", "Sorcery", "{X}{R}", 1, "Blast deals X damage to any target.")
CHARM = card(12, "Charm", "Instant", "{R}", 1, "Draw a card.")
PINGER = card(20, "Pinger Token", "Creature - Wizard", "", 0,
              "Whenever you cast a noncreature spell, this token deals 1 damage to each opponent.",
              power=0, toughness=1)
DOUBLER = card(21, "Doubler", "Enchantment", "{2}{R}", 3,
               "If a Wizard you control would deal damage to a permanent or player, it deals double that damage instead.")


def table(hand, battlefield, opp_lives=(5, 30)):
    me = {"name": "1-Me", "life": 40, "hand": hand, "battlefield": battlefield}
    opps = [{"name": f"{n + 2}-Opp", "life": life, "hand": [], "battlefield": []}
            for n, life in enumerate(opp_lives)]
    return {"turn": 5, "active_player": "1-Me", "phase": "MAIN1", "stack_size": 0, "players": [me] + opps}


class BestPlanTests(unittest.TestCase):
    def test_burn_finishes_low_player(self):
        # 4 mana: Blast alone (X=3) is 3 < 5, but Bolt + Blast (X=2) is 3 + 2 = 5.
        plan = best_plan(table([BOLT, BLAST], [land(1), land(2), land(3), land(4)]))
        self.assertEqual(plan.kills, ["2-Opp"])
        self.assertEqual(sorted(e.name for e in plan.spells), ["Blast", "Bolt"])

    def test_nothing_when_not_enough(self):
        self.assertIsNone(best_plan(table([BOLT], [land(1)], opp_lives=(10, 10))))

    def test_engine_and_doubler_hit_everyone(self):
        # 3 pingers, doubled: each noncreature spell = 6 damage to every opponent.
        pingers = [dict(PINGER, id=30 + i) for i in range(3)]
        plan = best_plan(table([CHARM, dict(CHARM, id=13)], [land(1), land(2), DOUBLER] + pingers,
                               opp_lives=(12, 11)))
        self.assertEqual(sorted(plan.kills), ["2-Opp", "3-Opp"])
        self.assertEqual(len(plan.spells), 2)
        self.assertTrue(plan.doublers)

    def test_combat_alone_is_not_a_spell_finish(self):
        bear = card(40, "Bear", "Creature - Bear", "{1}{G}", 2, "", power=6, toughness=2)
        self.assertIsNone(best_plan(table([CHARM], [land(1), bear], opp_lives=(5, 30))))

    def test_blockers_chump_biggest(self):
        bear = card(40, "Bear", "Creature - Bear", "{1}{G}", 2, "", power=4, toughness=2)
        st = table([BOLT], [land(1), bear], opp_lives=(7, 30))
        st["players"][1]["battlefield"] = [card(50, "Wall", "Creature - Wall", "", 1, "", power=0, toughness=4)]
        self.assertIsNone(best_plan(st))  # bear is blocked, bolt alone is 3 < 7


class CopyAndXTests(unittest.TestCase):
    def test_copier_and_x_shown(self):
        copier = card(60, "Copier", "Enchantment", "{3}{U}", 4,
                      "Whenever you cast your first instant or sorcery spell each turn, copy that spell.")
        drain = card(61, "Drain", "Sorcery", "{X}{B}{B}", 2, "Each opponent loses X life.")
        # 5 mana: X=3, copied once = 6 to each opponent.
        plan = best_plan(table([drain], [land(i) for i in range(5)] + [copier], opp_lives=(6, 6)))
        self.assertEqual(sorted(plan.kills), ["2-Opp", "3-Opp"])
        self.assertIn("Drain with X=3", plan.describe())
        self.assertIn("copied 1x (Copier)", plan.describe())


class WatcherTests(unittest.TestCase):
    def test_finish_story_and_missed(self):
        pingers = [dict(PINGER, id=30 + i, controller="1-Me") for i in range(2)]
        st = table([CHARM], [land(1)] + pingers, opp_lives=(2, 30))
        events = [
            make_event("log", "Turn 5 (1-Me)", turn=5, category="TURN"),
            make_event("log", "1-Me's Main phase, precombat", turn=5, category="PHASE", state=st),
            make_event("log", "1-Me cast Charm", turn=5, category="STACK_ADD"),
            make_event("log", "Pinger Token (30) deals 1 non-combat damage to 2-Opp.", turn=5, category="DAMAGE"),
            make_event("log", "Life: 2-Opp 2 > 1", turn=5, category="LIFE"),
            make_event("log", "Pinger Token (31) deals 1 non-combat damage to 2-Opp.", turn=5, category="DAMAGE"),
            make_event("log", "Life: 2-Opp 1 > 0", turn=5, category="LIFE"),
            make_event("game_over", "Game over", turn=5),
        ]
        out = annotate(events)
        kinds = [e["kind"] for e in out]
        self.assertIn("finish_chance", kinds)
        fin = next(e for e in out if e["kind"] == "finish")
        self.assertTrue(fin["text"].startswith("1-Me finished 2-Opp!"))
        self.assertIn("Charm", fin["text"])
        self.assertNotIn("finish_missed", kinds)
        self.assertEqual(kinds[-1], "game_over")
        self.assertEqual([e["seq"] for e in out], list(range(len(out))))
        self.assertIs(annotate(out), out)  # running twice adds nothing

    def test_missed_chance(self):
        w = FinishWatcher()
        st = table([BOLT], [land(1)], opp_lives=(3, 30))
        w.feed(make_event("log", "Turn 5 (1-Me)", turn=5, category="TURN"))
        w.feed(make_event("log", "1-Me's Main phase, precombat", turn=5, category="PHASE", state=st))
        new = w.with_event(make_event("log", "Turn 6 (2-Opp)", turn=6, category="TURN"))
        self.assertEqual([e["kind"] for e in new], ["finish_missed", "log"])  # missed line before "Turn 6"


if __name__ == "__main__":
    unittest.main()
