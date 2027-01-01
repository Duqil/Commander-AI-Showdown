"""Tests for The Boys (learning bots) and the batch runner. No Forge needed.

Run with:  python -m unittest discover -s tests -v
"""

from __future__ import annotations

import random
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from showdown.bots.boy_bot import BoyBot
from showdown.boys import combat, critic, features, storage, threat
from showdown.boys.brain import Brain
from showdown.boys.reward import CREATURE_LOST, DAMAGE_TAKEN, GOOD_ANSWER, creature_value, game_reward, turn_bonus


def creature(cid, power, toughness=None, tapped=False, **extra):
    return {"id": cid, "name": f"C{cid}", "type": "Creature", "cmc": 2, "power": power,
            "toughness": power if toughness is None else toughness, "tapped": tapped, **extra}


def _picked(i, options):
    from showdown.boys.brain import Step
    return Step(kind="play", options=list(options), picked=i, probs=[1.0 / len(options)] * len(options))


def table(you="1-A", active="1-A", phase="MAIN1"):
    """Four players: B has a big board (the leader), C is at 6 life with nothing, D is average."""
    return {
        "turn": 5, "active_player": active, "phase": phase, "you": you, "stack_size": 0,
        "players": [
            {"name": "1-A", "life": 30, "hand_size": 3, "hand": [], "battlefield": [creature(1, 3), creature(2, 2)]},
            {"name": "2-B", "life": 40, "hand_size": 5, "battlefield": [creature(10, 6), creature(11, 5)]},
            {"name": "3-C", "life": 4, "hand_size": 0, "battlefield": []},
            {"name": "4-D", "life": 25, "hand_size": 2, "battlefield": [creature(30, 2)]},
        ],
    }


def attack_decision(state=None):
    return {
        "kind": "attack", "player": "1-A", "state": state or table(),
        "defenders": [{"index": 0, "name": "2-B", "is_player": True},
                      {"index": 1, "name": "3-C", "is_player": True},
                      {"index": 2, "name": "4-D", "is_player": True}],
        "attackers": [{**creature(1, 3), "can_attack": [0, 1, 2]},
                      {**creature(2, 2), "can_attack": [0, 1, 2]}],
    }


class ThreatTest(unittest.TestCase):
    def test_leader_is_biggest_board(self):
        self.assertEqual(threat.leader(table()), "2-B")

    def test_threat_rank(self):
        state = table()
        self.assertEqual(threat.threat_rank(state, "2-B"), 0.0)
        self.assertEqual(threat.threat_rank(state, "3-C"), 1.0)

    def test_can_kill(self):
        self.assertTrue(threat.can_kill({"life": 4}, 5))
        self.assertFalse(threat.can_kill({"life": 40}, 5))

    def test_i_lead(self):
        self.assertFalse(threat.i_lead(table()))               # B's big board leads
        state = table()
        state["players"][0]["battlefield"] = [creature(1, 9), creature(2, 9)]
        self.assertTrue(threat.i_lead(state))
        state["players"][2]["lost"] = state["players"][3]["lost"] = True
        self.assertFalse(threat.i_lead(state))                 # one opponent left: nobody to compare

    def test_damage_weight_by_rank(self):
        from showdown.boys.reward import damage_weight
        # Not leading: the top two pay about the same, the weakest little.
        self.assertEqual([round(damage_weight(r), 2) for r in (0.0, 0.5, 1.0)], [1.5, 1.35, 0.4])
        # Leading: my biggest threat still pays most, weaker players pay more than before.
        self.assertEqual([round(damage_weight(r, True), 2) for r in (0.0, 0.5, 1.0)], [1.5, 1.0, 0.75])

    def test_lost_players_are_ignored(self):
        state = table()
        state["players"][1]["lost"] = True
        self.assertEqual(threat.leader(state), "4-D")


class SimpleBotBlockerTest(unittest.TestCase):
    """SimpleBot doesn't send a creature into a blocker that eats it and lives."""

    def decision(self, attackers):
        state = table()
        state["players"][2]["life"] = 40  # nobody can be finished off
        state["players"][3]["battlefield"] = [creature(30, 4, 4)]
        return {"kind": "attack", "player": "1-A", "state": state,
                "defenders": [{"index": 0, "name": "2-B", "is_player": True},
                              {"index": 1, "name": "3-C", "is_player": True},
                              {"index": 2, "name": "4-D", "is_player": True}],
                "attackers": [{**c, "can_attack": [0, 1, 2]} for c in attackers]}

    def test_skips_a_bad_block(self):
        from showdown.bots.simple_bot import SimpleBot
        # B is the biggest threat but its 6/6 and 5/5 eat our 2/2; C has no blockers.
        attacks = SimpleBot().declare_attackers(self.decision([creature(1, 2)]))
        self.assertEqual(attacks["1"], 1)

    def test_stays_home_when_every_target_is_bad(self):
        from showdown.bots.simple_bot import SimpleBot
        decision = self.decision([creature(1, 2)])
        decision["state"]["players"][2]["battlefield"] = [creature(20, 5)]
        self.assertEqual(SimpleBot().declare_attackers(decision), {})

    def test_attacks_when_blockers_are_outnumbered(self):
        from showdown.bots.simple_bot import SimpleBot
        attacks = SimpleBot().declare_attackers(self.decision([creature(i, 2) for i in (1, 2, 3)]))
        self.assertEqual(set(attacks.values()), {0})  # 3 attackers vs B's 2 blockers: go for the leader

    def test_flyer_ignores_ground_blockers(self):
        from showdown.bots.simple_bot import SimpleBot
        flyer = creature(1, 2, oracle="Flying")
        self.assertEqual(SimpleBot().declare_attackers(self.decision([flyer]))["1"], 0)  # over B's 6/6
        self.assertTrue(threat.has_keyword({"oracle": "Flying, vigilance"}, "vigilance"))
        self.assertFalse(threat.has_keyword({"oracle": "Creatures you control have flying."}, "flying"))

    def test_attacks_for_lethal(self):
        from showdown.bots.simple_bot import SimpleBot
        decision = self.decision([creature(1, 2)])
        decision["state"]["players"][1]["life"] = 2
        self.assertEqual(SimpleBot().declare_attackers(decision)["1"], 0)


class FeatureTest(unittest.TestCase):
    def test_attack_features(self):
        decision = attack_decision()
        ctx = features.attack_context(decision)
        feats, targets = features.attack_options(decision["attackers"][0], decision, ctx)
        self.assertEqual(targets, [None, 0, 1, 2])
        self.assertEqual(feats[1]["target_is_leader"], 1.0)    # B
        self.assertEqual(feats[2]["target_killable"], 1.0)     # C at 4 life, we have 5 power
        self.assertEqual(feats[2]["target_weak"], 1.0)         # C has no creatures
        self.assertEqual(feats[1]["target_bad_block"], 1.0)    # B's 6/6 eats our 3/3
        self.assertEqual(feats[2]["target_is_weakest"], 1.0)   # C: smallest threat of three
        self.assertEqual(feats[1]["target_is_weakest"], 0.0)
        self.assertEqual(feats[2]["i_lead_target_threat_rank"], 0.0)  # A doesn't lead
        # SimpleBot finishes off a player it can kill (C at 4 life), so its prior points at C.
        self.assertEqual(feats[2]["simple_prior"], 1.0)

    def test_attack_features_when_i_lead(self):
        state = table()
        state["players"][0]["battlefield"] = [creature(1, 9), creature(2, 9)]
        decision = attack_decision(state)
        ctx = features.attack_context(decision)
        feats, _ = features.attack_options(decision["attackers"][0], decision, ctx)
        self.assertEqual(feats[1]["i_lead_target_is_leader"], 1.0)    # B: my biggest threat
        self.assertEqual(feats[2]["i_lead_target_threat_rank"], 1.0)  # C: bottom of the list
        self.assertEqual(feats[2]["target_is_weakest"], 1.0)

    def test_blocker_features(self):
        decision = attack_decision()
        ctx = features.attack_context(decision)
        feats, _ = features.attack_options(decision["attackers"][0], decision, ctx)
        b, c, d = feats[1], feats[2], feats[3]
        self.assertEqual(b["target_blockers_outnumbered"], 0.0)  # 2 attackers vs B's 2 blockers
        self.assertEqual(b["target_outnumber"], 0.0)
        self.assertEqual(c["target_outnumber"], 0.4)             # C has no blockers: 2 more
        self.assertEqual(b["attack_valuable_at_risk"], 1.0)      # our biggest creature into a 6/6
        self.assertEqual(b["attack_last_creatures_at_risk"], 1.0)  # we only have two creatures
        self.assertEqual(d["target_trade_block"], 0.0)           # D's 2/2 can't kill our 3/3
        self.assertEqual(c["attack_valuable_at_risk"], 0.0)

    def test_double_block(self):
        state = table()
        state["players"][3]["battlefield"] = [creature(30, 2), creature(31, 2)]
        self.assertTrue(threat.double_block_kills(state["players"][3], 3, 3))   # 2+2 kill a 3/3
        self.assertFalse(threat.double_block_kills(state["players"][3], 3, 5))  # not a 3/5
        self.assertFalse(threat.double_block_kills(state["players"][1], 3, 3))  # B's 6/6 does it alone
        decision = attack_decision(state)
        ctx = features.attack_context(decision)
        feats, _ = features.attack_options(decision["attackers"][0], decision, ctx)
        self.assertEqual(feats[3]["target_double_block"], 1.0)

    def test_zero_power_creatures_usually_stay_home(self):
        decision = attack_decision()
        ctx = features.attack_context(decision)
        feats, targets = features.attack_options({**creature(5, 0, 1), "can_attack": [0, 1, 2]}, decision, ctx)
        self.assertEqual(targets, [None, 0, 1, 2])  # still allowed
        probs = Brain("t").probabilities("attack", feats)
        self.assertGreater(probs[0], 0.9)  # but staying home is very likely

    def test_target_features(self):
        decision = {"state": table(), "description": "deals 3 damage to any target", "suggested": [1],
                    "api": "DealDamage", "params": {},
                    "min": 1, "max": 1, "candidates": [
                        {"index": 0, "name": "1-A", "life": 30, "is_player": True},
                        {"index": 1, **creature(10, 6, controller="2-B"), "is_player": False},
                        {"index": 2, **creature(1, 3, controller="1-A"), "is_player": False}]}
        feats = features.target_options(decision)
        self.assertEqual(feats[0]["hurt_mine"], 1.0)        # burning ourselves
        self.assertEqual(feats[1]["hurt_opponent"], 1.0)
        self.assertEqual(feats[1]["target_of_leader"], 1.0)
        self.assertEqual(feats[1]["forge_suggested"], 1.0)
        bot = BoyBot("tester_t", learn=False, seed=3)
        self.assertIn(bot.choose_targets(decision)[0], [0, 1, 2])

    def test_combat_trick_features(self):
        """After blocks: my creature 1 is unblocked, my creature 2 is blocked by B's creature 10."""
        state = table(phase="COMBAT_DECLARE_BLOCKERS")
        me, b = state["players"][0], state["players"][1]
        me["battlefield"] = [creature(1, 3, attacking="3-C"), creature(2, 2, attacking="2-B")]
        b["battlefield"][0].update(blocking=True, blocks=[2])
        decision = {"state": state, "description": "Choose target creature you control. Whenever "
                    "that creature deals combat damage to a player, draw that many cards.",
                    "api": "Effect", "params": {"ValidTgts": "Creature.YouCtrl"}, "suggested": [0],
                    "min": 1, "max": 1, "candidates": [
                        {"index": 0, **creature(1, 3, controller="1-A"), "is_player": False},
                        {"index": 1, **creature(2, 2, controller="1-A"), "is_player": False}]}
        feats = features.target_options(decision)
        self.assertEqual(feats[0]["help_my_unblocked"], 1.0)   # "damage" in the text, but it's a gift
        self.assertEqual(feats[1]["help_my_blocked"], 1.0)
        self.assertEqual(feats[0]["hurt_mine"], 0.0)

        kill = {**decision, "api": "Destroy", "params": {}, "candidates": [
            {"index": 0, **b["battlefield"][0], "controller": "2-B", "is_player": False}]}
        self.assertEqual(features.target_options(kill)[0]["hurt_blocker_of_mine"], 1.0)

        plays = features.play_options({"state": state, "options": [
            {"index": 0, "card": {"name": "Trick", "type": "Instant", "cmc": 3},
             "description": "trick", "is_land": False, "is_spell": True}]})
        self.assertEqual(plays[0]["trick_my_unblocked"], 1.0)
        self.assertEqual(plays[0]["trick_my_blocked"], 1.0)
        self.assertEqual(plays[1]["pass_in_fight"], 1.0)

    def test_no_unblocked_before_blocks(self):
        state = table(phase="COMBAT_DECLARE_ATTACKERS")
        state["players"][0]["battlefield"] = [creature(1, 3, attacking="3-C")]
        fight = combat.view(state)
        self.assertEqual(fight.my_unblocked, set())   # blockers aren't declared yet
        self.assertFalse(fight.in_trick_window())
        state["phase"] = "MAIN1"
        plays = features.play_options({"state": state, "options": [
            {"index": 0, "card": {"name": "Trick", "type": "Instant", "cmc": 3},
             "description": "trick", "is_land": False, "is_spell": True}]})
        self.assertNotIn("play_in_combat", plays[0])

    def test_harmful_or_helpful(self):
        self.assertTrue(features.is_harmful({"api": "Destroy"}))
        self.assertFalse(features.is_harmful({"api": "Pump", "params": {"NumAtt": "+3"}}))
        self.assertTrue(features.is_harmful({"api": "Pump", "params": {"NumAtt": "-3"}}))
        self.assertTrue(features.is_harmful({"api": "ChangeZone", "params": {"Origin": "Battlefield"}}))
        self.assertFalse(features.is_harmful({"api": "ChangeZone", "params": {"Origin": "Graveyard"}}))
        self.assertTrue(features.is_harmful({"api": None, "description": "Exile target creature"}))
        # A blink of your own creature (Ephemerate) is not harmful.
        self.assertFalse(features.is_harmful({"api": "ChangeZone",
                                              "params": {"Origin": "Battlefield", "ValidTgts": "Creature.YouCtrl"}}))

    def test_suspect_then_goad_aims_at_opponents(self):
        """Nelly Borca's attack trigger: "suspect target creature, then goad all suspected
        creatures" is AlterAttribute, then Goad. It's for an opponent's creature, not her own."""
        decision = {"state": table(), "description": "suspect target creature", "api": "AlterAttribute",
                    "sub_apis": ["Goad"], "params": {"ValidTgts": "Creature"}, "trigger": True,
                    "min": 1, "max": 1, "suggested": [0], "candidates": [
                        {"index": 0, **creature(1, 3, controller="1-A"), "is_player": False},
                        {"index": 1, **creature(10, 6, controller="2-B"), "is_player": False}]}
        self.assertTrue(features.is_harmful(decision))
        self.assertFalse(features.is_harmful(dict(decision, sub_apis=[])))
        # SimpleBot doesn't keep Forge's pick of her own creature: the leader's 6/6 instead.
        from showdown.bots.simple_bot import SimpleBot
        self.assertEqual(SimpleBot().choose_targets(decision), [1])
        mine, theirs = features.target_options(decision)
        self.assertEqual((mine["hurt_mine"], theirs["hurt_opponent"]), (1.0, 1.0))

    def test_moving_my_creature_is_not_hurting_it(self):
        # Swords to Plowshares can hit any creature: on my own, that's a move, not "hurt_mine".
        decision = {"state": table(), "description": "Exile target creature", "suggested": [],
                    "api": "ChangeZone", "params": {"Origin": "Battlefield", "Destination": "Exile",
                                                    "ValidTgts": "Creature"},
                    "min": 1, "max": 1, "candidates": [
                        {"index": 0, **creature(1, 3, controller="1-A"), "is_player": False},
                        {"index": 1, **creature(5, 5, controller="2-B"), "is_player": False}]}
        mine, theirs = features.target_options(decision)
        self.assertEqual((mine["hurt_mine"], mine["move_mine"]), (0.0, 1.0))
        self.assertEqual((theirs["hurt_opponent"], theirs["move_mine"]), (1.0, 0.0))
        # A new Boy starts out strongly against destroying his own things.
        kill = dict(decision, api="Destroy", params={})
        probs = Brain("t").probabilities("target", features.target_options(kill))
        self.assertLess(probs[0], probs[1])

    def test_play_options_add_pass(self):
        decision = {"state": table(), "options": [
            {"index": 0, "card": {"name": "Evolving Wilds", "type": "Land", "cmc": 0},
             "description": "Sacrifice: search", "is_land": False, "is_spell": False}]}
        feats = features.play_options(decision)
        self.assertEqual(len(feats), 2)
        self.assertEqual(feats[0]["land_ability"], 1.0)
        self.assertEqual(feats[1]["pass"], 1.0)

    def test_simple_bot_uses_abilities(self):
        from showdown.bots.simple_bot import SimpleBot
        wilds = {"index": 0, "card": {"name": "Evolving Wilds", "type": "Land", "cmc": 0},
                 "is_land": False, "is_spell": False, "is_ability": True, "forge_would_play": True}
        bear = {"index": 1, "card": {"name": "Bear", "type": "Creature", "cmc": 2},
                "is_land": False, "is_spell": True, "is_ability": False, "forge_would_play": True}
        pump = {"index": 2, "card": {"name": "Shade", "type": "Creature", "cmc": 3},
                "is_land": False, "is_spell": False, "is_ability": True, "forge_would_play": False}
        bot = SimpleBot()
        pick = lambda *opts: bot.choose_play({"state": table(), "options": list(opts)})
        self.assertEqual(pick(bear, wilds), 0)         # fetch the land before casting
        self.assertEqual(pick(pump), None)             # Forge's AI says not now
        self.assertEqual(pick(dict(pump, forge_would_play=True), bear), 1)  # spells before other abilities
        self.assertEqual(pick(dict(pump, forge_would_play=True)), 2)        # ...then the ability
        feats = features.play_options({"state": table(), "options": [wilds]})
        self.assertEqual(feats[0]["ability_forge_would_play"], 1.0)
        # An X spell counts the X we can pay: Tervigon (mana value 4) with X=3 beats a 5-drop.
        tervigon = {"index": 3, "card": {"name": "Tervigon", "type": "Creature", "cmc": 4},
                    "is_land": False, "is_spell": True, "max_x": 3}
        five = {"index": 4, "card": {"name": "Big", "type": "Creature", "cmc": 5}, "is_land": False, "is_spell": True}
        self.assertEqual(pick(tervigon, five), 3)
        # Starstorm with no good X (Forge's AI says no) stays in hand.
        starstorm = {"index": 5, "card": {"name": "Starstorm", "type": "Instant", "cmc": 2},
                     "is_land": False, "is_spell": True, "max_x": 6, "forge_would_play": False}
        self.assertIsNone(pick(starstorm))
        # Even when Forge's AI likes it, an instant waits in our main phase...
        self.assertIsNone(pick(dict(starstorm, forge_would_play=True)))
        # ...until the end of the turn right before ours (D plays just before A).
        end_step = table(active="4-D", phase="END_OF_TURN")
        self.assertEqual(bot.choose_play({"state": end_step, "options": [dict(starstorm, forge_would_play=True)]}), 5)


RIKU = ("Whenever you cast a modal spell, choose up to X, where X is the number of times you chose a mode "
        "for that spell \u2014\n\u2022 Exile the top card of your library. Until the end of your next turn, "
        "you may play it.\n\u2022 Put a +1/+1 counter on Riku.\n\u2022 Create a 1/1 blue Bird creature token with flying.")


def spell(index, name="Spell", ctype="Sorcery", cmc=2, **extra):
    return {"index": index, "card": {"name": name, "type": ctype, "cmc": cmc}, "description": name,
            "is_land": False, "is_spell": True, "is_ability": False, **extra}


def land(index, name="Forest", **extra):
    return {"index": index, "card": {"name": name, "type": "Land", "cmc": 0}, "description": name,
            "is_land": True, "is_spell": False, "is_ability": False, **extra}


class TimingTest(unittest.TestCase):
    """Instant speed and impulse draws (showdown/boys/timing.py)."""

    def test_end_step_before_mine(self):
        from showdown.boys import timing
        self.assertTrue(timing.end_step_before_mine(table(active="4-D", phase="END_OF_TURN")))
        self.assertFalse(timing.end_step_before_mine(table(active="3-C", phase="END_OF_TURN")))
        self.assertFalse(timing.end_step_before_mine(table(active="4-D", phase="MAIN2")))
        # D is out: C's turn is now the one right before mine.
        state = table(active="3-C", phase="END_OF_TURN")
        state["players"][3]["lost"] = True
        self.assertTrue(timing.end_step_before_mine(state))

    def test_impulse_text(self):
        from showdown.boys import timing
        self.assertTrue(timing.is_impulse({"oracle": RIKU}))
        self.assertTrue(timing.is_impulse({"oracle": "Exile the top two cards of your library. Choose one "
                                                     "of them. Until the end of your next turn, you may play that card."}))
        self.assertFalse(timing.is_impulse({"oracle": "Exile target creature."}))
        self.assertFalse(timing.is_impulse({"oracle": "Look at the top card of your library."}))

    def test_simple_bot_answers_opponents_only(self):
        from showdown.bots.simple_bot import SimpleBot
        counter = spell(0, "Counter", "Instant", api="Counter", forge_would_play=True)
        state = table(active="2-B", phase="MAIN1")
        state["stack_size"] = 1
        state["stack"] = [{"id": 9, "kind": "spell", "controller": "2-B"}]
        bot = SimpleBot()
        self.assertEqual(bot.choose_play({"state": state, "options": [counter]}), 0)
        state["stack"][0]["controller"] = "1-A"     # my own spell: leave it alone
        self.assertIsNone(bot.choose_play({"state": state, "options": [counter]}))
        # A counterspell Forge's AI doesn't want at the end step stays in hand; a draw spell gets cast.
        end_step = table(active="4-D", phase="END_OF_TURN")
        idle = dict(counter, forge_would_play=False)
        draw = spell(1, "Draw", "Instant", api="Draw", forge_would_play=False)
        self.assertIsNone(bot.choose_play({"state": end_step, "options": [idle]}))
        self.assertEqual(bot.choose_play({"state": end_step, "options": [idle, draw]}), 1)
        # Some other player's end step: keep waiting.
        self.assertIsNone(bot.choose_play({"state": table(active="2-B", phase="END_OF_TURN"), "options": [draw]}))

    def test_simple_bot_plays_exiled_cards_first(self):
        from showdown.bots.simple_bot import SimpleBot
        bot = SimpleBot()
        pick = lambda *opts: bot.choose_play({"state": table(), "options": list(opts)})
        self.assertEqual(pick(land(0), land(1, zone="Exile")), 1)
        self.assertEqual(pick(spell(0, cmc=5), spell(1, cmc=2, zone="Exile")), 1)
        # An instant from exile can't wait: it may run out.
        self.assertEqual(pick(spell(2, "Quick", "Instant", zone="Exile")), 2)

    def test_timing_features(self):
        state = table()
        riku = creature(5, 3, oracle=RIKU)
        state["players"][0]["battlefield"].append(riku)
        options = [land(0), spell(1, "Modal"), spell(2, "Counter", "Instant", api="Counter"),
                   land(3, "Island", zone="Exile")]
        feats = features.play_options({"state": state, "options": options})
        self.assertEqual(feats[0]["land_impulse_pending"], 1.0)   # Riku could still exile a land
        self.assertNotIn("land_impulse_pending", feats[3])        # this land IS the exiled one
        self.assertEqual(feats[3]["land_from_exile"], 1.0)
        self.assertEqual(feats[2]["reactive_on_my_main"], 1.0)
        self.assertEqual(feats[4]["pass_with_exile_card"], 1.0)

        impulse = spell(0, "Impulse", "Instant")
        impulse["card"]["oracle"] = "Exile the top card of your library. You may play it this turn."
        feats = features.play_options({"state": table(), "options": [impulse, land(1)]})
        self.assertEqual(feats[0]["impulse_before_land"], 1.0)
        self.assertEqual(feats[1]["land_impulse_pending"], 1.0)

        end_step = table(active="4-D", phase="END_OF_TURN")
        feats = features.play_options({"state": end_step, "options": [spell(0, "Draw", "Instant")]})
        self.assertEqual(feats[0]["instant_end_step_before_mine"], 1.0)
        self.assertEqual(feats[1]["pass_end_step_with_instant"], 1.0)

        respond = table(active="2-B")
        respond["stack_size"] = 1
        respond["stack"] = [{"id": 9, "kind": "spell", "controller": "2-B"}]
        feats = features.play_options({"state": respond, "options": [
            spell(0, "Counter", "Instant", api="Counter", forge_would_play=True)]})
        self.assertEqual(feats[0]["respond_forge_would_play"], 1.0)


class SequencingTest(unittest.TestCase):
    def test_hardened_scales_before_tervigon(self):
        scales = {"index": 0, "card": {"name": "Hardened Scales", "type": "Enchantment", "cmc": 1,
                  "oracle": "If one or more +1/+1 counters would be put on a creature you control, "
                            "that many plus one +1/+1 counters are put on it instead."},
                  "is_land": False, "is_spell": True}
        tervigon = {"index": 1, "card": {"name": "Tervigon", "type": "Creature", "cmc": 4},
                    "is_land": False, "is_spell": True, "max_x": 3}
        bear = {"index": 2, "card": {"name": "Bear", "type": "Creature", "cmc": 4, "oracle": ""},
                "is_land": False, "is_spell": True}
        feats = features.play_options({"state": table(), "options": [scales, tervigon, bear]})
        self.assertEqual(feats[0]["booster_before_x"], 1.0)
        self.assertAlmostEqual(feats[0]["x_left_after"], 2 / 7)   # X 3 -> 2 after Scales
        self.assertAlmostEqual(feats[1]["x_size"], 3 / 7)
        self.assertEqual(feats[2]["kills_the_x"], 1.0)            # the 4-drop eats all the mana
        self.assertNotIn("before_x_creature", feats[1])           # the X creature itself


class SmarterCastingTest(unittest.TestCase):
    """X spells that can grow, fight-only spells, creatures whose ETB has no target."""

    def test_x_spell_looks_ahead(self):
        state = table()
        state["players"][0]["hand"] = [{"name": "Forest", "type": "Land", "cmc": 0}] * 2
        state["players"][0]["battlefield"].append(creature(3, 3))  # my board: 8 power vs B's 11
        x = spell(0, "Secure", "Instant", max_x=2)
        options = [x, land(1), spell(2, "Bear", "Creature")]
        f = features.x_timing_features(x, state, options)
        self.assertAlmostEqual(f["x_grows_later"], 2 / 3)   # 2 lands in hand: X up to 2 bigger later
        self.assertEqual(f["x_before_land_drop"], 1.0)      # the land first makes X bigger now
        self.assertEqual(f["x_while_other_plays"], 1.0)
        self.assertNotIn("x_board_needs_it", f)             # B hits for 11, I have 30 life
        state["players"][0]["life"] = 20                    # now 11 * 2 >= 20: the board needs it
        self.assertEqual(features.x_timing_features(x, state, [x])["x_board_needs_it"], 1.0)
        self.assertEqual(features.x_timing_features(spell(3), state, [x]), {})
        self.assertEqual(f["x_small"], 1.0)
        upkeep = table(phase="UPKEEP")
        self.assertEqual(features.x_timing_features(x, upkeep, [x])["x_before_my_main"], 1.0)

    def test_combat_spell(self):
        heist = spell(0, "Heist", "Instant", api="Charm")
        heist["card"]["oracle"] = "Spree\n+ {2} - Creatures you control get +1/+0 and gain first strike until end of turn."
        self.assertTrue(features.combat_spell(heist))
        growth = spell(1, "Growth", "Instant", api="Pump")
        growth["card"]["oracle"] = "Target creature gets +3/+3 until end of turn."
        self.assertTrue(features.combat_spell(growth))
        offering = spell(4, "Offering", "Sorcery", api="Pump")
        offering["card"]["oracle"] = "Target opponent gains control of target permanent you control."
        self.assertFalse(features.combat_spell(offering))
        draw = spell(2, "Draw", "Instant")
        draw["card"]["oracle"] = "Draw two cards."
        self.assertFalse(features.combat_spell(draw))
        anthem = spell(3, "Anthem", "Enchantment")
        anthem["card"]["oracle"] = "Creatures you control get +1/+1."
        self.assertFalse(features.combat_spell(anthem))     # a permanent helps every turn
        opts = features.play_options({"state": table(phase="MAIN1"), "options": [heist]})
        self.assertEqual(opts[0]["combat_spell_outside_combat"], 1.0)
        opts = features.play_options({"state": table(phase="COMBAT_DECLARE_BLOCKERS"), "options": [heist]})
        self.assertEqual(opts[0]["combat_spell_in_combat"], 1.0)

    def test_etb_without_target(self):
        witch = spell(0, "Witch", "Creature", cmc=4, etb_no_target=True)
        witch["card"].update(power=2, toughness=2)
        big = spell(1, "Big", "Creature", cmc=5, etb_no_target=True)
        big["card"].update(power=5, toughness=5)
        self.assertAlmostEqual(features.etb_no_target(witch), 0.5)
        self.assertAlmostEqual(features.etb_no_target(big), 0.25)  # a fine body anyway
        self.assertEqual(features.etb_no_target(spell(2, "Bear", "Creature")), 0.0)
        # SimpleBot casts another 4-drop first, but the Witch when it's the only play.
        from showdown.bots.simple_bot import SimpleBot
        solemn = spell(2, "Solemn", "Creature", cmc=4)
        solemn["card"].update(power=2, toughness=2)
        bot = SimpleBot()
        self.assertEqual(bot.choose_play({"state": table(), "options": [witch, solemn]}), 2)
        self.assertEqual(bot.choose_play({"state": table(), "options": [witch]}), 0)


class GraveyardTest(unittest.TestCase):
    def options(self):
        land = {"index": 0, "card": {"name": "Swamp", "type": "Land", "cmc": 0}, "is_land": True, "is_spell": False}
        bolt = {"index": 1, "card": {"name": "Bolt", "type": "Instant", "cmc": 1}, "is_land": False, "is_spell": True}
        return [land, bolt]

    def test_casualty_before_land_with_bloodghast(self):
        state = table()
        me = state["players"][0]
        me["battlefield"] = [creature(5, 2, graveyard_use="landfall", name="Bloodghast"),
                             {"id": 6, "name": "Anhelo", "type": "Creature", "power": 2, "grants": ["Casualty"]}]
        land, bolt = features.play_options({"state": state, "options": self.options()})[:2]
        self.assertEqual(bolt["casualty_before_land"], 1.0)
        self.assertEqual(land["land_before_casualty"], 1.0)

    def test_land_returns_bloodghast_from_graveyard(self):
        state = table()
        state["players"][0]["graveyard"] = [{"id": 5, "name": "Bloodghast", "graveyard_use": "landfall"}]
        land = features.play_options({"state": state, "options": self.options()})[0]
        self.assertAlmostEqual(land["land_returns_creatures"], 1 / 3)
        self.assertNotIn("land_before_casualty", land)

    def test_discarding_flashback_card_is_not_punished(self):
        bot = BoyBot("tester", learn=False, seed=1)
        mine = table()
        mine["players"][0].update(hand_size=8, library_size=60, graveyard=[])
        bot.choose_play({"state": mine, "options": []})
        later = table(active="2-B")
        later["turn"] = 6
        later["players"][0].update(hand_size=7, library_size=60,
                                   graveyard=[{"id": 9, "name": "Think Twice", "graveyard_use": "keyword"}])
        bot.choose_play({"state": later, "options": []})
        bot.game_over({"winner": "2-B", "players": later["players"]}, "1-A")
        self.assertEqual(bot.result["discarded"], 0)

    def test_up_to_n_cards_from_my_graveyard_takes_the_most(self):
        # Zethi (Chun-Li) kicked twice: "exile up to 2 target instant cards from
        # your graveyard". Forge's AI picks none; the bots take the 2 biggest.
        from showdown.bots.simple_bot import SimpleBot
        gy = lambda i, name, cmc, owner="1-A": {"index": i, "name": name, "type": "Instant", "cmc": cmc,
                                                "owner": owner, "controller": owner, "zone": "Graveyard",
                                                "is_player": False}
        decision = {"state": table(), "description": "exile up to X target instant cards", "api": "ChangeZone",
                    "params": {"Origin": "Graveyard", "Destination": "Exile", "ValidTgts": "Instant.YouOwn"},
                    "sub_apis": [], "trigger": True, "min": 0, "max": 2, "suggested": [],
                    "candidates": [gy(0, "Opt", 1), gy(1, "Snap", 2), gy(2, "Time Wipe", 5)]}
        self.assertEqual(SimpleBot().choose_targets(decision), [2, 1])
        self.assertEqual(BoyBot("tester", learn=False, seed=1).choose_targets(decision), [2, 1])
        # Someone else's graveyard card in the list: not ours to judge, Forge's AI decides.
        decision["candidates"].append(gy(3, "Bolt", 1, owner="2-B"))
        self.assertIsNone(SimpleBot().choose_targets(dict(decision, api="Destroy")))


class BrainTest(unittest.TestCase):
    def test_softmax_sums_to_one(self):
        probs = Brain("t").probabilities("play", [{"simple_prior": 1.0}, {}, {}])
        self.assertAlmostEqual(sum(probs), 1.0)
        self.assertGreater(probs[0], probs[1])

    def test_mulligan_eagerness_stops(self):
        """Joey's real weights made him mulligan forever; deeper mulligans must lose."""
        brain = Brain("joey")
        brain.weights["mulligan"] = {"simple_prior": 1.34, "mulligan": 0.82, "keep": -0.82,
                                     "keep_good_lands": -0.70, "keep_land_distance": -0.25}
        hand = [{"name": "Forest", "type": "Land"}] * 3 + [{"name": "Bear", "type": "Creature"}] * 4
        state = table(); state["players"][0]["hand"] = hand
        def keeps(to_bottom):
            opts = features.mulligan_options({"state": state, "cards_to_bottom_if_kept": to_bottom})
            return brain.choose("mulligan", opts, random.Random(0), explore=False).picked == 0
        self.assertTrue(keeps(2))   # two mulligans deep: keep

    def test_first_mulligan_is_free(self):
        state = table(); state["players"][0]["hand"] = [{"type": "Land"}] * 3 + [{"type": "Creature"}] * 4
        first = features.mulligan_options({"state": state, "cards_to_bottom_if_kept": 0, "mulligans_so_far": 0})
        second = features.mulligan_options({"state": state, "cards_to_bottom_if_kept": 0, "mulligans_so_far": 1})
        self.assertEqual(first[1]["mulligan_deeper"], 0.0)
        self.assertAlmostEqual(second[1]["mulligan_deeper"], 1 / 3)

    def test_mulligans_ignore_the_turn_bonus_baseline(self):
        """A mulligan has no turn, so the usual turn bonus mustn't count against it."""
        brain = Brain("t", games=10, baseline=0.5, bonus_baseline=0.3)
        options = [{"keep": 1.0}, {"mulligan": 1.0}]
        step = brain.choose("mulligan", options, random.Random(0))
        step.pregame = True
        brain.learn([step], reward=0.5)          # an average game, no cards lost
        self.assertTrue(all(w == 0.0 for w in brain.weights["mulligan"].values()))

    def test_mulligans_learn_slower(self):
        fast, slow = Brain("a", games=1), Brain("b", games=1)
        for brain, kind in ((fast, "attack"), (slow, "mulligan")):
            step = brain.choose(kind, [{"x": 1.0}, {}], random.Random(0), explore=False)
            step.pregame = kind == "mulligan"
            brain.learn([step], reward=1.0)
        self.assertAlmostEqual(slow.weights["mulligan"]["x"], fast.weights["attack"]["x"] / 4)

    def test_learns_to_prefer_rewarded_feature(self):
        """Option with feature "good" pays off, the other doesn't. The weight should grow."""
        brain = Brain("t")
        rng = random.Random(0)
        options = [{"good": 1.0}, {"bad": 1.0}]
        for _ in range(300):
            step = brain.choose("attack", options, rng)
            brain.learn([step], reward=1.0 if step.picked == 0 else 0.0)
        self.assertGreater(brain.weights["attack"]["good"], brain.weights["attack"].get("bad", 0.0))
        self.assertGreater(brain.probabilities("attack", options)[0], 0.8)

    def test_save_and_load_round_trip(self):
        brain = Brain("t", games=3)
        brain.weights["attack"]["target_is_leader"] = 0.7
        again = Brain.from_dict(brain.to_dict())
        self.assertEqual(again.games, 3)
        self.assertEqual(again.weights["attack"]["target_is_leader"], 0.7)


class CriticTest(unittest.TestCase):
    def test_bias_alone_is_the_old_running_average(self):
        """With only the bias, the critic must learn exactly like the old baseline did."""
        weights, baseline = {"bias": 0.5}, 0.5
        for reward in (1.0, 0.0, 0.25, 1.5):
            critic.learn(weights, [{"bias": 1.0}] * 7, reward)
            baseline += 0.05 * (reward - baseline)
        self.assertAlmostEqual(weights["bias"], baseline)

    def test_situation_reads_the_table(self):
        state = table()
        state["players"][0]["command"] = [{"name": "Kuja", "commander": True, "type": "Creature"}]
        s = critic.situation(state)
        self.assertEqual(s["deck:Kuja"], 1.0)
        self.assertAlmostEqual(s["my_life"], 30 / 40)
        self.assertAlmostEqual(s["rivals_left"], 1.0)
        for name, value in s.items():
            self.assertTrue(0.0 <= value <= 1.0, name)
        self.assertEqual(critic.situation(None), {"bias": 1.0})

    def test_transformed_commander_is_still_the_same_deck(self):
        state = table()
        state["players"][0]["battlefield"].append({"name": "Trance Kuja", "commander": True, "type": "Creature"})
        self.assertIn("deck:Trance Kuja", critic.situation(state))
        s = critic.situation(state, deck="Kuja")
        self.assertIn("deck:Kuja", s)
        self.assertNotIn("deck:Trance Kuja", s)

    def test_learns_that_one_deck_is_weaker(self):
        weights: dict[str, float] = {}
        weak, strong = {"bias": 1.0, "deck:Weak": 1.0}, {"bias": 1.0, "deck:Strong": 1.0}
        for _ in range(400):
            critic.learn(weights, [weak], 0.1)
            critic.learn(weights, [strong], 0.9)
        self.assertAlmostEqual(critic.expected(weights, weak), 0.1, places=2)
        self.assertAlmostEqual(critic.expected(weights, strong), 0.9, places=2)

    def test_old_brain_moves_over_unchanged(self):
        """A brain saved before the critic starts with its average as the bias,
        so its first game learns exactly like it would have before."""
        old = Brain("t", games=50, baseline=0.6).to_dict()
        del old["critic"]
        brain = Brain.from_dict(old)
        step = brain.choose("attack", [{"x": 1.0}, {}], random.Random(0), explore=False)
        step.situation = {"bias": 1.0, "my_life": 0.5}
        self.assertAlmostEqual(brain.learn([step], reward=1.0), 0.4)
        self.assertGreater(brain.critic["bias"], 0.6)
        self.assertIn("my_life", brain.critic)

    def test_bad_spot_is_not_blamed_on_the_choice(self):
        """When the critic already expects a bad game, losing it teaches nothing."""
        brain = Brain("t", games=50, baseline=0.5, critic={"bias": 0.5, "my_life": 0.0, "low": -0.5})
        step = brain.choose("attack", [{"x": 1.0}, {}], random.Random(0), explore=False)
        step.situation = {"bias": 1.0, "low": 1.0}
        brain.learn([step], reward=0.0)
        self.assertAlmostEqual(brain.weights["attack"].get("x", 0.0), 0.0)

    def test_critic_is_saved(self):
        brain = Brain("t", critic={"bias": 0.4, "deck:Kuja": 0.1})
        self.assertEqual(Brain.from_dict(brain.to_dict()).critic, {"bias": 0.4, "deck:Kuja": 0.1})


class RewardTest(unittest.TestCase):
    def test_reward(self):
        self.assertEqual(game_reward(True, 3, 3), 1.5)
        self.assertEqual(game_reward(False, 0, 3), 0.0)
        self.assertAlmostEqual(game_reward(False, 2, 3), 1 / 3)


class BoyBotTest(unittest.TestCase):
    def setUp(self):
        # Keep test brains out of the real boys/ folder.
        self.tmp = tempfile.TemporaryDirectory()
        patch_dir = mock.patch.object(storage, "BOYS_DIR", Path(self.tmp.name))
        patch_dir.start()
        self.addCleanup(patch_dir.stop)
        self.addCleanup(self.tmp.cleanup)
        storage._brains.clear()
        self.addCleanup(storage._brains.clear)

    def test_attacks_are_legal(self):
        bot = BoyBot("tester", seed=1)
        decision = attack_decision()
        for _ in range(20):
            attacks = bot.declare_attackers(decision)
            for cid, target in attacks.items():
                attacker = next(a for a in decision["attackers"] if str(a["id"]) == cid)
                self.assertIn(target, attacker["can_attack"])

    def test_learns_and_saves_after_game(self):
        bot = BoyBot("tester", learn=True, seed=1)
        bot.declare_attackers(attack_decision())
        state = table()
        state["players"][2]["lost"] = True  # C was knocked out before the end
        bot.last_state = state
        bot.game_over({"winner": "2-B", "players": state["players"]}, "1-A")
        self.assertEqual(bot.result["outlived"], 1)
        self.assertAlmostEqual(bot.result["reward"], 0.5 / 3)
        self.assertTrue((Path(self.tmp.name) / "tester.json").exists())
        self.assertEqual(storage.load_brain("tester").games, 1)
        self.assertIn("boy:tester", __import__("showdown.batch", fromlist=["x"]).bots_available())

    def test_name_with_spaces_saves_and_lists(self):
        bot = BoyBot("Nicol Bolas", learn=True, seed=1)
        bot.declare_attackers(attack_decision())
        state = table()
        bot.last_state = state
        bot.game_over({"winner": "2-B", "players": state["players"]}, "1-A")
        self.assertTrue((Path(self.tmp.name) / "Nicol Bolas.json").exists())
        self.assertIn("Nicol Bolas", storage.list_boys())

    def test_turn_bonus_goes_to_that_turns_choices(self):
        bot = BoyBot("tester", learn=False, seed=1)
        before = table()                       # our turn 5, C at 4 life
        bot.declare_attackers(attack_decision(before))
        after = table(active="2-B")
        after["turn"] = 6
        after["players"][2]["life"] = 0
        after["players"][2]["lost"] = True     # C knocked out during our turn
        after["players"][3]["life"] = 20       # D took 5
        bot.choose_play({"state": after, "options": []})
        bot.game_over({"winner": "2-B", "players": after["players"]}, "1-A")
        # 9 damage, weighted by threat: C was the smallest threat (4 x 0.4),
        # D the middle one of three (5 x 1.35). Hitting the leader B would count x1.5.
        self.assertEqual(bot.result["damage"], 8.35)
        self.assertEqual(bot.result["knockouts"], 1)

    def test_each_attack_gets_only_its_own_damage(self):
        """A creature that dealt nothing isn't praised for its teammate's damage,
        and one that died pays for it (reward.py, "Attacks are judged one creature at a time")."""
        bot = BoyBot("tester", learn=False, seed=1)
        before = table()
        bot.declare_attackers(attack_decision(before))
        bot.attacked[5] = {1, 2}                  # say both attacked
        after = table(active="2-B")
        after["turn"] = 6
        after["players"][1]["life"] = 37          # creature 1 hit the leader B for 3
        mine = after["players"][0]
        mine["battlefield"] = [creature(1, 3)]    # creature 2 (a 2/2 for 2) died...
        mine["graveyard"] = [creature(2, 2)]      # ...into the graveyard
        mine["combat_hits"] = [[5, 1, "2-B", 3]]
        bot.choose_play({"state": after, "options": []})
        steps = list(bot.steps)
        bot.game_over({"winner": "2-B", "players": after["players"]}, "1-A")
        by_attacker = {s.attacker: s.bonus for s in steps if s.attacker is not None}
        self.assertAlmostEqual(by_attacker[1], 3 * 1.5 * 0.01)  # its own damage, x1.5 at the leader
        self.assertAlmostEqual(by_attacker[2], 2 * CREATURE_LOST)  # nothing dealt, lost a 2-mana creature

    def test_staying_home_earns_nothing(self):
        bot = BoyBot("tester", learn=False, seed=1)
        bot.choose_play({"state": table(), "options": []})
        bot.declare_attackers(attack_decision())
        bot.attacked[5] = set()                   # say nobody attacked
        after = table(active="2-B")
        after["turn"] = 6
        after["players"][1]["life"] = 30          # damage from elsewhere (a burn spell)
        bot.choose_play({"state": after, "options": []})
        steps = list(bot.steps)
        bot.game_over({"winner": "2-B", "players": after["players"]}, "1-A")
        attacks = [s for s in steps if s.attacker is not None]
        self.assertEqual(len(attacks), 2)
        self.assertTrue(all(s.bonus == 0.0 for s in attacks))
        self.assertAlmostEqual(steps[0].bonus, 10 * 1.5 * 0.01)  # the play choice still shares the turn's damage

    def test_creature_lost_without_attacking_charges_the_turn(self):
        """My own board wipe on my turn: the turn's other choices pay. A bounced creature costs nothing."""
        bot = BoyBot("tester", learn=False, seed=1)
        bot.choose_play({"state": table(), "options": []})
        after = table(active="2-B")
        after["turn"] = 6
        after["players"][0]["battlefield"] = []
        after["players"][0]["graveyard"] = [creature(1, 3)]  # creature 2 went back to hand
        bot.choose_play({"state": after, "options": []})
        steps = list(bot.steps)
        bot.game_over({"winner": "2-B", "players": after["players"]}, "1-A")
        self.assertAlmostEqual(steps[0].bonus, 3 * CREATURE_LOST)  # a 3/3 for 2: value 3

    def test_damage_taken_charges_my_turn_and_the_turns_after(self):
        """Life I lose on others' turns costs my previous turn's choices and my choices on their turns."""
        bot = BoyBot("tester", learn=False, seed=1)
        bot.choose_play({"state": table(), "options": []})            # my turn 5
        theirs = table(active="2-B")
        theirs["turn"] = 6
        bot.choose_play({"state": theirs, "options": []})             # their turn, before combat
        hit = table(active="2-B")
        hit["turn"] = 6
        hit["players"][0]["life"] = 22                               # took 8
        bot.choose_play({"state": hit, "options": []})
        mine = table()
        mine["turn"] = 9
        mine["players"][0]["life"] = 22
        bot.choose_play({"state": mine, "options": []})               # my next turn: a new round
        steps = list(bot.steps)
        bot.game_over({"winner": "2-B", "players": mine["players"]}, "1-A")
        self.assertAlmostEqual(steps[0].bonus, 8 * DAMAGE_TAKEN)
        self.assertAlmostEqual(steps[1].bonus, 8 * DAMAGE_TAKEN)
        self.assertAlmostEqual(steps[3].bonus, 0.0)
        self.assertEqual(bot.result["damage_taken"], 8)

    def test_damage_taken_skips_attacks_and_my_own_turn(self):
        """Paying life on my own turn isn't damage taken, and attack choices never pay it."""
        bot = BoyBot("tester", learn=False, seed=1)
        bot.choose_play({"state": table(), "options": []})
        paid = table()
        paid["players"][0]["life"] = 26                              # paid 4 life on my own turn
        bot.choose_play({"state": paid, "options": []})
        self.assertEqual(bot.taken, {})
        bot.steps[0].attacker = 1                                    # pretend the first choice was an attack
        hit = table(active="2-B")
        hit["turn"] = 6
        hit["players"][0]["life"] = 20
        bot.choose_play({"state": hit, "options": []})
        steps = list(bot.steps)
        bot.game_over({"winner": "2-B", "players": hit["players"]}, "1-A")
        self.assertAlmostEqual(steps[0].bonus, 0.0)
        self.assertAlmostEqual(steps[1].bonus, 6 * DAMAGE_TAKEN)

    def test_good_answer_pays_my_turn_and_the_answer(self):
        """An answer on another player's turn that the look-ahead likes pays my holding turn and the answer."""
        from unittest import mock
        bot = BoyBot("tester", learn=False, seed=1)
        bot.choose_play({"state": table(), "options": []})            # my turn 5: I keep mana open
        theirs = table(active="2-B")
        theirs["turn"] = 6
        answer = {"index": 0, "is_spell": True, "card": {"name": "Counter"}}
        big, small = [{"what_if_gain": 2.0}, {"pass": 1.0}], [{"what_if_gain": 0.2}, {"pass": 1.0}]
        pick_first = mock.patch.object(bot.brain, "choose", side_effect=lambda *a, **k: _picked(0, a[1]))
        with mock.patch.object(features, "play_options", return_value=big), pick_first:
            bot.choose_play({"state": theirs, "options": [answer]})   # a clear gain: counts
        with mock.patch.object(features, "play_options", return_value=small), pick_first:
            bot.choose_play({"state": theirs, "options": [answer]})   # too small: doesn't
        mine = table()
        mine["turn"] = 9
        bot.choose_play({"state": mine, "options": []})               # next round: nothing
        steps = list(bot.steps)
        bot.game_over({"winner": "2-B", "players": mine["players"]}, "1-A")
        self.assertAlmostEqual(steps[0].bonus, 2.0 * GOOD_ANSWER)
        self.assertAlmostEqual(steps[1].bonus, 2.0 * GOOD_ANSWER)
        self.assertAlmostEqual(steps[3].bonus, 0.0)
        self.assertEqual(bot.result["good_answers"], 2.0)

    def test_good_answer_not_on_my_own_turn(self):
        """A play on my own turn is never a "good answer", whatever the look-ahead says."""
        bot = BoyBot("tester", learn=False, seed=1)
        bot.choose_play({"state": table(), "options": []})
        bot._note_answer(table(), {"what_if_gain": 3.0})
        self.assertEqual(bot.answers, {})

    def test_creature_value(self):
        self.assertEqual(creature_value({"cmc": 0, "power": 0, "toughness": 1}), 1)  # a 0/1 token
        self.assertEqual(creature_value({"cmc": 0, "power": 0, "toughness": 1, "recent_damage": 6}), 6)  # a pinger
        self.assertEqual(creature_value({"cmc": 6, "power": 4, "toughness": 4}), 6)
        self.assertEqual(creature_value({"cmc": 1, "power": 5, "toughness": 5}), 5)
        # Two identical Wizard tokens: the new one is worth as much as the old pinger.
        old = {"name": "Wizard", "cmc": 0, "power": 0, "toughness": 1, "recent_damage": 8}
        new = {"name": "Wizard", "cmc": 0, "power": 0, "toughness": 1, "recent_damage": 0}
        self.assertEqual(creature_value(new, [old, new]), creature_value(old, [old, new]))
        self.assertEqual(creature_value(new, [old, new]), 4)

    def test_cards_drawn_and_discarded(self):
        bot = BoyBot("tester", learn=False, seed=1)
        mine = table()
        mine["players"][0].update(hand_size=9, library_size=60)   # our turn, 9 cards in hand
        bot.choose_play({"state": mine, "options": []})
        later = table(active="2-B")
        later["turn"] = 6
        later["players"][0].update(hand_size=7, library_size=58)  # drew 2, then discarded 2 at cleanup
        bot.choose_play({"state": later, "options": []})
        bot.game_over({"winner": "2-B", "players": later["players"]}, "1-A")
        self.assertEqual(bot.result["drawn"], 2)
        self.assertEqual(bot.result["discarded"], 2)
        self.assertAlmostEqual(turn_bonus(0, 0, drawn=2, discarded=2), 0.02 - 0.06)

    def test_mulligan_state_without_turn_info(self):
        """Forge leaves out keys whose value is null, e.g. active_player during mulligans."""
        bot = BoyBot("tester", learn=True, seed=1)
        state = table()
        del state["active_player"], state["turn"]
        decision = {"state": state, "cards_to_bottom_if_kept": 0}
        bot.keep_hand(decision)
        bot.keep_hand(decision)
        bot.choose_play({"state": table(), "options": []})
        bot.game_over({"winner": "1-A", "players": table()["players"]}, "1-A")
        self.assertTrue(bot.result["won"])

    def test_mulligan_bonus_survives_game_over(self):
        bot = BoyBot("tester_m2", learn=False, seed=1)
        bot.brain.weights["mulligan"] = {"keep": -50.0}
        state = table(); del state["active_player"], state["turn"]
        bot.keep_hand({"state": state, "cards_to_bottom_if_kept": 0, "mulligans_so_far": 0})
        bot.keep_hand({"state": state, "cards_to_bottom_if_kept": 0, "mulligans_so_far": 1})
        steps = list(bot.steps)
        bot.game_over({"winner": "2-B", "players": table()["players"]}, "1-A")
        self.assertEqual([s.bonus for s in steps], [0.0, -0.1])   # first free, second costs a card
        self.assertTrue(all(s.pregame for s in steps))

    def test_forget_resets_one_habit(self):
        """Yugi's real overnight weights: keeps a good 7 only ~30% of the time."""
        brain = storage.load_brain("Yugi")
        brain.weights["mulligan"] = {"mulligan_deeper": -1.71, "simple_prior": 1.33, "keep": -0.99,
                                     "mulligan": 0.99, "keep_good_lands": -0.69, "keep_land_distance": -0.40}
        brain.weights["attack"]["attack_power"] = 0.5
        storage.save_brain(brain)
        state = table(); state["players"][0]["hand"] = [{"type": "Land"}] * 3 + [{"type": "Creature"}] * 4
        opts = features.mulligan_options({"state": state, "cards_to_bottom_if_kept": 0, "mulligans_so_far": 0})
        self.assertLess(brain.probabilities("mulligan", opts)[0], 0.35)
        storage.forget("Yugi", "mulligan")
        storage._brains.clear()
        again = storage.load_brain("Yugi")
        self.assertGreater(again.probabilities("mulligan", opts)[0], 0.85)
        self.assertEqual(again.weights["attack"]["attack_power"], 0.5)   # other habits stay

    def test_rejects_bad_names(self):
        with self.assertRaises(ValueError):
            storage.brain_path("../evil")


if __name__ == "__main__":
    unittest.main()


class StatsTest(unittest.TestCase):
    def test_win_rates(self):
        from showdown import stats
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(stats, "STATS_DIR", Path(tmp)), \
                mock.patch.object(stats, "RESULTS_FILE", Path(tmp) / "results.csv"):
            stats.record_game(["kuja", "garnet"], ["boy:Kaiba", "simple"], 0, False, 30, "batch", "g1")
            stats.record_game(["kuja", "garnet"], ["boy:Kaiba", "simple"], 1, False, 31, "batch", "g2")
            stats.record_game(["kuja", "garnet"], ["simple", "simple"], 1, False, 32, "batch", "g3")
            decks = {r["deck"]: r for r in stats.win_rates("deck")}
            bots = {r["bot"]: r for r in stats.win_rates("bot")}
        self.assertEqual(decks["garnet"]["wins"], 2)
        self.assertAlmostEqual(decks["kuja"]["win_rate"], 1 / 3)
        self.assertEqual(bots["simple"]["games"], 4)
        self.assertEqual(bots["boy:Kaiba"]["win_rate"], 0.5)


class HintDropoutTest(unittest.TestCase):
    """Training without SimpleBot's hint now and then (Adam, 2026-11-24)."""

    def test_hint_hidden_only_while_learning(self):
        from showdown.bots.boy_bot import BoyBot
        from showdown.boys.brain import Brain
        options = [{"a": 1.0, "simple_prior": 1.0}, {"b": 1.0}]
        for learn, expect_hidden in ((True, True), (False, False)):
            bot = BoyBot("tester_hint", learn=learn, seed=1)
            bot.brain = Brain("tester_hint", hint_dropout=1.0)
            bot._pick("play", options)
            hidden = "simple_prior" not in bot.steps[-1].options[0]
            self.assertEqual(hidden, expect_hidden)
        self.assertEqual(Brain.from_dict(Brain("x", hint_dropout=0.33).to_dict()).hint_dropout, 0.33)


class ForgeHintDropoutTest(unittest.TestCase):
    """Handing Forge's target picks over to the Boy (Adam, 2026-12-07)."""

    def test_forge_hint_hidden_only_for_listed_kinds_while_learning(self):
        from showdown.bots.boy_bot import BoyBot
        from showdown.boys.brain import Brain
        options = [{"a": 1.0, "forge_suggested": 1.0}, {"b": 1.0}]
        for learn, kind, expect_hidden in ((True, "target", True), (False, "target", False),
                                           (True, "pick_card", False)):
            bot = BoyBot("tester_forge", learn=learn, seed=1)
            bot.brain = Brain("tester_forge", forge_hint_dropout={"target": 1.0})
            bot._pick(kind, options)
            self.assertEqual("forge_suggested" not in bot.steps[-1].options[0], expect_hidden)
        saved = Brain.from_dict(Brain("x", forge_hint_dropout={"target": 0.33}).to_dict())
        self.assertEqual(saved.forge_hint_dropout, {"target": 0.33})
        self.assertEqual(Brain.from_dict(Brain("y").to_dict()).forge_hint_dropout, {})

    def test_up_to_n_targets_never_zero_when_forge_picks_none(self):
        # "Tap up to three target creatures" (Wicked Slumber): Forge's AI picked
        # nobody, so the spell did nothing. Now the Boy picks at least one.
        from showdown.bots.boy_bot import BoyBot
        state = table()
        cands = [dict(c, controller=p["name"], is_player=False, zone="Battlefield")
                 for p in state["players"] if p["name"] != "1-A" for c in p["battlefield"]]
        cands = [dict(c, index=i) for i, c in enumerate(cands)]
        decision = {"kind": "choose_targets", "state": state, "api": "Tap",
                    "description": "tap up to three target creatures", "params": {}, "sub_apis": [],
                    "min": 0, "max": 3, "suggested": [], "candidates": cands}
        for seed in range(5):
            picked = BoyBot("tester_multi", learn=False, seed=seed).choose_targets(decision)
            self.assertTrue(len(picked) <= 3)
            self.assertEqual(len(set(picked)), len(picked))
        # Zero targets stays possible (learnable), just strongly disliked at first.
        from showdown.boys.brain import Brain
        fan = BoyBot("tester_multi", learn=False, seed=1)
        fan.brain = Brain("tester_multi", weights={"target": {"target_none": 50.0}})
        self.assertEqual(fan.choose_targets(decision), [])
        # Forge's AI picked some: its pick stands for Boys without the step-2 handover.
        self.assertIsNone(BoyBot("tester_multi", learn=False, seed=1).choose_targets(
            dict(decision, suggested=[0, 1])))

    def test_repeat_no_change_input_and_loop_guard(self):
        # Nahiri re-equipped Plate Armor to herself for free 12,657 times in one
        # turn (m43 time-limit draws). Adam: no dislike for plain repeats (they
        # can be cool); only from the 8th use in a row that changed nothing,
        # and a 40-uses-per-turn safety stop.
        from showdown.bots import boy_bot
        from showdown.bots.boy_bot import BoyBot
        from showdown.boys.brain import Brain
        equip = {"index": 0, "card": {"name": "Plate Armor", "id": 323, "type": "Artifact", "cmc": 3},
                 "description": "Equip {3}", "is_land": False, "is_spell": False, "is_ability": True}
        bot = BoyBot("tester_loop", learn=False, seed=1)
        bot.brain = Brain("tester_loop", weights={"play": {"pass_on_my_main": -50.0}})  # never wants to pass
        decision = {"state": table(), "options": [equip]}
        picks = [bot.choose_play(dict(decision)) for _ in range(boy_bot.LOOP_GUARD + 5)]
        self.assertEqual(picks[0], 0)
        self.assertIn(None, picks)  # the safety stop passed at last
        self.assertLessEqual(picks.index(None), boy_bot.LOOP_GUARD)
        seen = [s.options[0].get("repeat_no_change") for s in bot.steps]
        self.assertTrue(all(v is None for v in seen[:boy_bot.NO_CHANGE_START]))  # first 8: no dislike
        self.assertAlmostEqual(seen[boy_bot.NO_CHANGE_START], 0.1)
        # A repeat that changes the table (a pump growing a creature) never gets it.
        pumper = BoyBot("tester_loop", learn=False, seed=1)
        pumper.brain = bot.brain
        state = table()
        for n in range(15):
            state = dict(state, players=[dict(p, life=p["life"] - (1 if i == 1 else 0)) for i, p in enumerate(state["players"])])
            pumper.choose_play({"state": state, "options": [equip]})
        self.assertTrue(all("repeat_no_change" not in s.options[0] for s in pumper.steps))
        # A new turn starts over.
        bot.choose_play({"state": dict(table(), turn=6), "options": [equip]})
        self.assertNotIn("repeat_no_change", bot.steps[-1].options[0])

    def test_multi_target_handover_step_2(self):
        # Forge handover step 2 (2026-12-11): a brain with a "multi_target" share
        # picks several targets himself; Forge's picks are only a hint.
        from showdown.bots.boy_bot import BoyBot
        from showdown.boys.brain import Brain
        state = table()
        cands = [dict(c, controller=p["name"], is_player=False, zone="Battlefield")
                 for p in state["players"] if p["name"] != "1-A" for c in p["battlefield"]]
        cands = [dict(c, index=i) for i, c in enumerate(cands)]
        self.assertGreaterEqual(len(cands), 3)
        decision = {"kind": "choose_targets", "state": state, "api": "Tap",
                    "description": "tap two target creatures", "params": {}, "sub_apis": [],
                    "min": 2, "max": 2, "suggested": [0, 1], "candidates": cands}
        for seed in range(5):
            bot = BoyBot("tester_multi2", learn=True, seed=seed)
            # Loves stopping: still has to pick the minimum of two.
            bot.brain = Brain("tester_multi2", weights={"target": {"target_stop": 50.0, "target_none": 50.0}},
                              forge_hint_dropout={"target": 0.9, "multi_target": 1.0})
            picked = bot.choose_targets(dict(decision))
            self.assertEqual(len(picked), 2)
            self.assertEqual(len(set(picked)), 2)
            # The multi_target share (1.0) hid Forge's pick on every step.
            self.assertTrue(all("forge_suggested" not in o for s in bot.steps for o in s.options))
        # Shown Forge hint, and a brain that trusts it: Forge's two targets.
        fan = BoyBot("tester_multi2", learn=False, seed=1)
        fan.brain = Brain("tester_multi2", weights={"target": {"forge_suggested": 50.0}},
                          forge_hint_dropout={"multi_target": 0.0})
        self.assertEqual(sorted(fan.choose_targets(dict(decision, min=0, max=3))), [0, 1])
        # "X target creatures" with X still unknown (max 0): Forge's pick stands.
        self.assertIsNone(fan.choose_targets(dict(decision, min=0, max=0)))
