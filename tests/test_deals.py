"""Tests for deals between bots (showdown/deals.py). No Forge needed."""

from __future__ import annotations

import unittest

from showdown import deals
from showdown.bots.base import Bot
from showdown.bots.simple_bot import SimpleBot
from showdown.deals import DealBook
from showdown.viewer.events import TimelineBuilder

# Most tests here use peace deals, so they switch them on (they're on ice in
# real games for now: deals.PEACE_DEALS). PeaceOnIceTest checks the "off" side.
deals.PEACE_DEALS = True


def state(turn=5, active="1-A", you="1-A", lives=(30, 40, 20, 25)):
    names = ["1-A", "2-B", "3-C", "4-D"]
    return {"turn": turn, "active_player": active, "you": you, "phase": "MAIN1", "stack_size": 0,
            "players": [{"name": n, "life": l, "hand_size": 3, "battlefield": [], "hand": []}
                        for n, l in zip(names, lives)]}


class Offerer(Bot):
    def __init__(self, offer):
        self.offer = offer

    def offer_deal(self, view):
        return self.offer


class Accepter(Bot):
    def answer_deal(self, view):
        return True


def attack(player, turn=6):
    return {"kind": "attack", "player": player, "state": state(turn=turn, active=player, you=player),
            "defenders": [{"index": 0, "name": "1-A"}, {"index": 1, "name": "2-B"},
                          {"index": 2, "name": "3-C"}, {"index": 3, "name": "4-D"}],
            "attackers": [{"id": 7, "power": 2, "can_attack": [0, 1, 2, 3]}]}


class DealBookTest(unittest.TestCase):
    def setUp(self):
        self.book = DealBook(["1-A", "2-B", "3-C", "4-D"])

    def test_offer_accepted(self):
        bots = {"1-A": Offerer({"type": "peace", "to": "2-B"}), "2-B": Accepter()}
        msgs = self.book.offer_phase(state(), bots)
        self.assertEqual([m["event"] for m in msgs], ["offer", "accept"])
        self.assertTrue(self.book.has_deal("1-A", "2-B", 6))
        self.assertEqual(self.book.view_for("2-B", state())["protected"], ["1-A"])

    def test_only_one_offer_per_turn(self):
        bots = {"1-A": Offerer({"type": "peace", "to": "2-B"}), "2-B": Accepter()}
        self.book.offer_phase(state(), bots)
        self.assertEqual(self.book.offer_phase(state(), bots), [])

    def test_forge_seats_decline(self):
        bots = {"1-A": Offerer({"type": "peace", "to": "3-C"})}  # 3-C is Forge's AI
        msgs = self.book.offer_phase(state(), bots)
        self.assertEqual(msgs[-1]["event"], "decline")
        self.assertFalse(self.book.has_deal("1-A", "3-C", 6))

    def test_invalid_offers_are_ignored(self):
        bots = {"1-A": Offerer({"type": "gang_up", "to": "2-B", "against": "1-A"}), "2-B": Accepter()}
        self.assertEqual(self.book.offer_phase(state(), bots), [])

    def test_breaking_a_deal_costs_trust(self):
        self.book.offer_phase(state(), {"1-A": Offerer({"type": "peace", "to": "2-B"}), "2-B": Accepter()})
        msgs = self.book.check_attack("2-B", attack("2-B"), {"7": 0})  # B attacks A
        self.assertEqual(msgs[0]["event"], "break")
        self.assertEqual(self.book.trust["1-A"]["2-B"], 0.5)   # the victim
        self.assertEqual(self.book.trust["3-C"]["2-B"], 0.75)  # everyone else
        self.assertEqual(self.book.view_for("1-A", state())["grudges"], ["2-B"])  # revenge
        self.assertFalse(self.book.has_deal("1-A", "2-B", 6))

    def test_deals_expire(self):
        self.book.offer_phase(state(turn=5), {"1-A": Offerer({"type": "peace", "to": "2-B"}), "2-B": Accepter()})
        self.assertTrue(self.book.has_deal("1-A", "2-B", 13))   # 2 rounds of 4 players
        self.assertFalse(self.book.has_deal("1-A", "2-B", 14))

    def test_kept_deal_restores_trust(self):
        self.book.trust["1-A"]["2-B"] = 0.5
        self.book.offer_phase(state(turn=5), {"1-A": Offerer({"type": "peace", "to": "2-B"}), "2-B": Accepter()})
        self.book.check_attack("2-B", attack("2-B"), {"7": 2})  # B could hit A, hits C instead
        self.assertEqual(self.book.settle(13), [])               # still running
        msgs = self.book.settle(14)
        self.assertEqual([m["event"] for m in msgs], ["kept"])
        self.assertAlmostEqual(self.book.trust["1-A"]["2-B"], 0.6)
        self.assertEqual(self.book.trust["2-B"]["1-A"], 1.0)     # never above 1
        self.assertEqual(self.book.settle(15), [])               # only once
        kinds = [e["kind"] for e in TimelineBuilder().feed(msgs[0])]
        self.assertEqual(kinds, ["deal_kept"])

    def test_untested_deal_earns_no_trust(self):
        """Peace while nobody could attack anyone proves nothing."""
        self.book.trust["1-A"]["2-B"] = 0.5
        self.book.offer_phase(state(turn=5), {"1-A": Offerer({"type": "peace", "to": "2-B"}), "2-B": Accepter()})
        no_creatures = attack("2-B")
        no_creatures["attackers"] = []
        self.book.check_attack("2-B", no_creatures, None)
        zero_power = attack("2-B")
        zero_power["attackers"] = [{"id": 7, "power": 0, "can_attack": [0, 2, 3]}]
        self.book.check_attack("2-B", zero_power, {})
        self.assertEqual(self.book.settle(14), [])
        self.assertEqual(self.book.trust["1-A"]["2-B"], 0.5)

    def test_broken_deal_is_not_kept(self):
        self.book.offer_phase(state(turn=5), {"1-A": Offerer({"type": "peace", "to": "2-B"}), "2-B": Accepter()})
        self.book.check_attack("2-B", attack("2-B"), {"7": 0})
        self.assertEqual(self.book.settle(14), [])

    def test_attacking_gang_target_builds_trust(self):
        self.book.trust["2-B"]["1-A"] = 0.5
        self.book.offer_phase(state(), {"1-A": Offerer({"type": "gang_up", "to": "2-B", "against": "3-C"}),
                                        "2-B": Accepter()})
        self.book.check_attack("1-A", attack("1-A"), {"7": 2})  # A attacks C as promised
        self.assertAlmostEqual(self.book.trust["2-B"]["1-A"], 0.55)

    def test_viewer_shows_deals(self):
        msgs = self.book.offer_phase(state(), {"1-A": Offerer({"type": "peace", "to": "2-B"}), "2-B": Accepter()})
        builder = TimelineBuilder()
        kinds = [e["kind"] for m in msgs for e in builder.feed(m)]
        self.assertEqual(kinds, ["deal_offer", "deal_accept"])


class SimpleBotDealTest(unittest.TestCase):
    def test_never_attacks_a_partner(self):
        decision = attack("1-A")
        decision["state"]["players"][2]["life"] = 1   # C is weakest...
        decision["deals"] = {"protected": ["3-C"], "gang_targets": [], "active": [], "trust": {}}
        decision["attackers"] = [{"id": 7, "power": 3, "can_attack": [1, 2, 3]}]
        decision["defenders"] = [d | {"is_player": True} for d in decision["defenders"][1:]]
        self.assertNotEqual(SimpleBot().declare_attackers(decision)["7"], 2)  # ...but we have a deal

    def test_fresh_boy_rarely_offers_when_simplebot_wouldnt(self):
        """One "no" next to nine offers used to make fresh Boys offer ~55% of turns."""
        from showdown.boys import features
        from showdown.boys.brain import Brain
        view = {"state": state(turn=2), "deals": {"active": [], "trust": {}, "protected": [], "gang_targets": []}}
        probs = Brain("fresh").probabilities("offer_whether", features.offer_whether_options(view))
        self.assertLess(probs[1], 0.15)   # SimpleBot says "no offer" in round 1

    def test_no_offers_in_the_first_round(self):
        view = {"state": state(turn=2), "deals": {"active": [], "trust": {}, "protected": [], "gang_targets": []}}
        self.assertIsNone(SimpleBot().offer_deal(view))

    def test_simplebot_waits_until_boards_matter(self):
        def view(turn, leader_power):
            s = state(turn=turn, lives=(40, 40, 40, 40))
            s["players"][1]["battlefield"] = [{"type": "Creature", "power": leader_power, "toughness": 1}]
            return {"state": s, "deals": {"active": [], "trust": {}, "protected": [], "gang_targets": []}}
        self.assertIsNone(SimpleBot().offer_deal(view(turn=6, leader_power=5)))    # round 2: too early
        self.assertIsNone(SimpleBot().offer_deal(view(turn=10, leader_power=1)))   # round 3, but a 1/1 board
        self.assertIsNotNone(SimpleBot().offer_deal(view(turn=10, leader_power=5)))

    def test_boys_see_game_stage_and_board_size(self):
        from showdown.boys import features
        s = state(turn=1)
        early = features.offer_whether_options({"state": s, "deals": {"active": [], "trust": {}, "protected": [], "gang_targets": []}})[1]
        self.assertEqual((early["offer_game_stage"], early["offer_board_size"]), (0.0, 0.0))
        s = state(turn=41)   # round 11
        s["players"][1]["battlefield"] = [{"type": "Creature", "power": 10, "toughness": 10}]
        late = features.offer_whether_options({"state": s, "deals": {"active": [], "trust": {}, "protected": [], "gang_targets": []}})[1]
        self.assertEqual((late["offer_game_stage"], late["offer_board_size"]), (1.0, 0.5))



class PoliticsRewardTest(unittest.TestCase):
    """Breaking a deal, and accepting one that gets broken, cost a Boy a little."""

    def setUp(self):
        from showdown.bots.boy_bot import BoyBot
        self.boy = BoyBot("politics-test", learn=False)

    def test_breaker_pays_on_the_attack_that_broke_it(self):
        from showdown.boys.brain import Step
        from showdown.boys.reward import BROKE_A_DEAL
        home = Step("attack", [{"stay_home": 1.0}, {"attack_breaks_deal": 1.0}], [0.5, 0.5], picked=1)
        other = Step("attack", [{"stay_home": 1.0}, {"attack": 1.0}], [0.5, 0.5], picked=1)
        self.boy.steps = [home, other]
        self.boy.deal_broken({"id": 3, "a": "1-A", "b": "2-B"}, breaker="1-A", player="1-A")
        self.assertEqual((home.deal_bonus, other.deal_bonus), (BROKE_A_DEAL, 0.0))

    def test_accepting_a_deal_that_gets_broken_hurts(self):
        from showdown.boys.reward import PARTNER_BROKE_MY_DEAL
        view = {"state": state(you="2-B"), "offer": {"id": 5, "kind": "peace", "a": "1-A", "b": "2-B"},
                "deals": {"active": [], "trust": {"1-A": 1.0}, "protected": [], "gang_targets": [], "grudges": []}}
        self.boy.brain.weights["answer"]["accept"] = 10.0  # make sure it accepts
        self.boy.explore = False
        self.assertTrue(self.boy.answer_deal(view))
        accept = self.boy.steps[-1]
        self.boy.deal_broken(view["offer"], breaker="1-A", player="2-B")
        self.assertEqual(accept.deal_bonus, PARTNER_BROKE_MY_DEAL)
        self.boy.deal_broken(view["offer"], breaker="1-A", player="2-B")  # only once per deal
        self.assertEqual(accept.deal_bonus, PARTNER_BROKE_MY_DEAL)


class OfferCostTest(unittest.TestCase):
    """Offering isn't free, a "no" costs more, and low trust and pointless gang-ups look bad."""

    def setUp(self):
        from showdown.bots.boy_bot import BoyBot
        self.boy = BoyBot("offer-test", learn=False, explore=False)
        self.boy.brain.weights["offer_whether"]["make_offer"] = 10.0  # make sure it offers

    def view(self):
        return {"state": state(turn=9), "deals": {"active": [], "trust": {}, "protected": [],
                                                   "gang_targets": [], "grudges": []}}

    def test_offer_fee_and_declined_fee(self):
        from showdown.boys.reward import OFFER_DECLINED, OFFER_MADE
        self.assertIsNotNone(self.boy.offer_deal(self.view()))
        whether, kind, which = self.boy.steps[-3:]
        self.assertEqual([s.kind for s in (whether, kind, which)], ["offer_whether", "offer_type", "offer"])
        self.assertEqual((whether.deal_bonus, which.deal_bonus), (OFFER_MADE, 0.0))
        self.boy.offer_answered({"id": 1}, accepted=False)
        self.assertEqual((whether.deal_bonus, kind.deal_bonus, which.deal_bonus),
                         (OFFER_MADE + OFFER_DECLINED, OFFER_DECLINED, OFFER_DECLINED))

    def test_accepted_offer_only_pays_the_small_fee(self):
        from showdown.boys.reward import OFFER_MADE
        self.boy.offer_deal(self.view())
        whether = self.boy.steps[-3]
        self.boy.offer_answered({"id": 1}, accepted=True)
        self.assertEqual(whether.deal_bonus, OFFER_MADE)

    def test_dealbook_tells_the_offerer(self):
        answers = []

        class Recorder(Offerer):
            def offer_answered(self, deal, accepted):
                answers.append(accepted)
        book = DealBook(["1-A", "2-B", "3-C", "4-D"])
        book.offer_phase(state(), {"1-A": Recorder({"type": "peace", "to": "2-B"}), "2-B": Bot()})
        self.assertEqual(answers, [False])

    def test_low_trust_and_pointless_gang_ups_start_unattractive(self):
        from showdown.boys import features
        from showdown.boys.brain import Brain
        brain = Brain("fresh")
        offer = {"id": 1, "kind": "gang_up", "a": "1-A", "b": "2-B", "against": "3-C"}
        trusted = {"state": state(you="2-B"), "offer": offer,
                   "deals": {"active": [], "trust": {"1-A": 1.0}, "protected": [], "gang_targets": [], "grudges": []}}
        p_quiet = brain.probabilities("answer", features.answer_options(trusted))[0]
        st = state(you="2-B")
        for p in st["players"][:2]:  # both partners now have creatures to fight with
            p["battlefield"] = [{"name": "Bear", "type": "Creature", "power": 2}]
        busy = dict(trusted, state=st)
        p_busy = brain.probabilities("answer", features.answer_options(busy))[0]
        broken = dict(busy, deals=dict(busy["deals"], trust={"1-A": 0.5}))
        p_broken = brain.probabilities("answer", features.answer_options(broken))[0]
        self.assertLess(p_quiet, p_busy)   # pointless gang-up: less likely to accept
        self.assertLess(p_broken, p_busy)  # they broke a deal with us: less likely


class RunawayLeaderTest(unittest.TestCase):
    def test_gang_up_on_a_runaway_starts_liked(self):
        from showdown.boys import features
        from showdown.boys.brain import Brain
        st = state(you="2-B")
        big = [{"name": "Dragon", "type": "Creature", "power": 8}, {"name": "Giant", "type": "Creature", "power": 6}]
        st["players"][2]["battlefield"] = big  # 3-C has an overwhelming board
        for p in st["players"][:2]:
            p["battlefield"] = [{"name": "Bear", "type": "Creature", "power": 2}]
        self.assertEqual(features.runaway_leader(st), "3-C")
        deals = {"active": [], "trust": {"1-A": 1.0}, "protected": [], "gang_targets": [], "grudges": []}
        vs_runaway = {"state": st, "deals": deals, "offer": {"id": 1, "kind": "gang_up", "a": "1-A", "b": "2-B", "against": "3-C"}}
        vs_other = dict(vs_runaway, offer=dict(vs_runaway["offer"], against="4-D"))
        brain = Brain("fresh")
        p_runaway = brain.probabilities("answer", features.answer_options(vs_runaway))[0]
        p_other = brain.probabilities("answer", features.answer_options(vs_other))[0]
        self.assertGreater(p_runaway, p_other)


def peace(a, b, rounds=2):
    return {a: Offerer({"type": "peace", "to": b, "rounds": rounds}), b: Accepter()}


def gang(a, b, against, rounds=2):
    return {a: Offerer({"type": "gang_up", "to": b, "against": against, "rounds": rounds}), b: Accepter()}


class ContradictionTest(unittest.TestCase):
    """A new deal that goes against an old one breaks the old one (Adam, 2026-11-18)."""

    def setUp(self):
        self.book = DealBook(["1-A", "2-B", "3-C", "4-D"])

    def test_peace_partner_becomes_gang_target(self):
        self.book.offer_phase(state(turn=5, active="1-A"), peace("1-A", "3-C"))      # A has peace with C
        msgs = self.book.offer_phase(state(turn=6, active="2-B"), gang("2-B", "1-A", "3-C"))
        self.assertEqual([m["event"] for m in msgs], ["offer", "accept", "break"])
        self.assertEqual(msgs[-1]["breaker"], "1-A")
        self.assertIn("1-A BREAKS the peace with 3-C by joining a gang-up on 3-C", msgs[-1]["text"])
        self.assertFalse(self.book.has_deal("1-A", "3-C", 6))
        self.assertEqual(self.book.view_for("3-C", state())["revenge"], ["1-A"])
        self.assertEqual(self.book.trust["3-C"]["1-A"], 0.5)

    def test_gang_target_becomes_peace_partner(self):
        self.book.offer_phase(state(turn=5, active="1-A"), gang("1-A", "2-B", "3-C"))  # A+B on C
        msgs = self.book.offer_phase(state(turn=7, active="3-C"), peace("3-C", "1-A"))  # C offers A peace
        self.assertEqual([m["event"] for m in msgs], ["offer", "accept", "break"])
        self.assertEqual(msgs[-1]["breaker"], "1-A")
        self.assertIn("1-A BREAKS the gang-up on 3-C with 2-B by making peace with 3-C", msgs[-1]["text"])
        self.assertEqual(msgs[-1]["deal"]["broken_how"], "new_deal")
        self.assertTrue(self.book.has_deal("1-A", "3-C", 7))

    def test_declined_offer_breaks_nothing(self):
        self.book.offer_phase(state(turn=5, active="1-A"), peace("1-A", "3-C"))
        bots = {"2-B": Offerer({"type": "gang_up", "to": "1-A", "against": "3-C"}), "1-A": Bot()}
        msgs = self.book.offer_phase(state(turn=6, active="2-B"), bots)
        self.assertEqual([m["event"] for m in msgs], ["offer", "decline"])
        self.assertTrue(self.book.has_deal("1-A", "3-C", 6))

    def test_boy_pays_on_the_deal_that_broke_it(self):
        from showdown.bots.boy_bot import BoyBot
        from showdown.boys.brain import Step
        from showdown.boys.reward import BROKE_A_DEAL
        boy = BoyBot("contradiction-test", learn=False)
        attack_step = Step("attack", [{"attack_breaks_deal": 1.0}], [1.0], picked=0)
        answer = Step("answer", [{"accept": 1.0}, {"decline": 1.0}], [0.5, 0.5], picked=0)
        boy.steps = [attack_step, answer]
        boy.deal_broken({"id": 1, "a": "1-A", "b": "3-C", "broken_how": "new_deal"}, breaker="1-A", player="1-A")
        self.assertEqual((attack_step.deal_bonus, answer.deal_bonus), (0.0, BROKE_A_DEAL))


class DealLengthTest(unittest.TestCase):
    def setUp(self):
        self.book = DealBook(["1-A", "2-B", "3-C", "4-D"])

    def test_offerer_picks_the_length(self):
        msgs = self.book.offer_phase(state(turn=5), peace("1-A", "2-B", rounds=1))
        self.assertIn("peace for 1 round", msgs[0]["text"])
        self.assertTrue(self.book.has_deal("1-A", "2-B", 9))
        self.assertFalse(self.book.has_deal("1-A", "2-B", 10))

    def test_bad_lengths_are_ignored(self):
        self.assertEqual(self.book.offer_phase(state(turn=5), peace("1-A", "2-B", rounds=7)), [])
        self.assertEqual(self.book.offer_phase(state(turn=9), peace("1-A", "2-B", rounds=0)), [])  # peace can't be "until out"

    def test_gang_up_until_target_is_out(self):
        self.book.offer_phase(state(turn=5), gang("1-A", "2-B", "3-C", rounds=0))
        self.assertTrue(self.book.has_deal("1-A", "2-B", 500))
        later = state(turn=40, active="4-D")
        later["players"][2]["lost"] = True
        msgs = self.book.offer_phase(later, {})
        self.assertEqual([m["event"] for m in msgs], ["end"])
        self.assertIn("3-C is out", msgs[0]["text"])
        self.assertFalse(self.book.has_deal("1-A", "2-B", 41))

    def test_no_peace_in_the_final_two(self):
        self.book.offer_phase(state(turn=5), peace("1-A", "2-B", rounds=4))
        later = state(turn=8, active="2-B")
        later["players"][2]["lost"] = later["players"][3]["lost"] = True
        msgs = self.book.offer_phase(later, {})
        self.assertEqual([m["event"] for m in msgs], ["end"])
        self.assertFalse(self.book.has_deal("1-A", "2-B", 8))
        kinds = [e["kind"] for m in msgs for e in TimelineBuilder().feed(m)]
        self.assertEqual(kinds, ["deal_end"])
        # ...and no new deals between the last two either.
        later = state(turn=9, active="1-A")
        later["players"][2]["lost"] = later["players"][3]["lost"] = True
        self.assertEqual(self.book.offer_phase(later, peace("1-A", "2-B")), [])


def card(cid, name, controller, power=0, cmc=0, kind="Creature"):
    return {"id": cid, "name": name, "type": kind, "power": power, "toughness": 1, "cmc": cmc,
            "controller": controller}


class RevengeTest(unittest.TestCase):
    """A betrayed player owes ONE real setback, then the revenge is over (Adam, 2026-11-13/18)."""

    def setUp(self):
        self.book = DealBook(["1-A", "2-B", "3-C", "4-D"])
        self.book.offer_phase(state(turn=5), peace("1-A", "2-B"))
        self.book.check_attack("2-B", attack("2-B"), {"7": 0})  # B betrays A

    def table(self, turn, active, b_cards=(), b_life=25, b_hand=3):
        s = state(turn=turn, active=active)
        s["players"][1].update(battlefield=list(b_cards), life=b_life, hand_size=b_hand)
        return s

    def test_breaker_is_owed_revenge_once(self):
        self.assertEqual(self.book.view_for("1-A", state())["revenge"], ["2-B"])
        self.assertEqual(self.book.view_for("3-C", state())["revenge"], [])

    def test_damage_counts(self):
        self.book.observe(self.table(9, "1-A", [card(50, "Bear", "2-B", power=2)]))
        controllers = {12: "1-A", 13: "3-C"}
        self.assertEqual(self.book.see_log("Goblin (13) deals 9 combat damage to 2-B.", controllers), [])  # not A's
        self.assertEqual(self.book.see_log("Ogre (12) deals 3 combat damage to 2-B.", controllers), [])
        msgs = self.book.see_log("Ogre (12) deals 2 combat damage to 2-B.", controllers)
        self.assertEqual([m["event"] for m in msgs], ["revenge"])
        self.assertEqual(msgs[0]["text"], "1-A dealt 5 damage to 2-B. 1-A has taken revenge, and it's over.")
        self.assertEqual(self.book.view_for("1-A", state())["revenge"], [])
        self.assertEqual(self.book.view_for("1-A", state())["grudges"], ["2-B"])  # still remembered this game
        events = TimelineBuilder().feed(msgs[0])
        self.assertEqual((events[0]["kind"], events[0]["player"], events[0]["data"]["breaker"]),
                         ("deal_revenge", "1-A", "2-B"))

    def test_removing_something_important_on_my_turn(self):
        cards = [card(50, "Bear", "2-B", power=2, cmc=2), card(51, "Dragon", "2-B", power=5, cmc=6)]
        self.book.observe(self.table(9, "1-A", cards))
        self.assertEqual(self.book.see_log("Bear (50) was put into Graveyard from Battlefield.", {}), [])  # too small
        msgs = self.book.see_log("Zone Change: Dragon (51) was put into Exile from Battlefield.", {})
        self.assertEqual(msgs[0]["text"], "1-A removed Dragon from 2-B. 1-A has taken revenge, and it's over.")

    def test_removal_on_someone_elses_turn_counts_if_i_aimed_it(self):
        dragon = card(51, "Dragon", "2-B", power=5, cmc=6)
        self.book.observe(self.table(10, "2-B", [dragon]))
        self.assertEqual(self.book.see_log("Dragon (51) was put into Graveyard from Battlefield.", {}), [])  # not A's doing
        self.book.observe(self.table(11, "3-C", [dragon]))
        decision = {"kind": "choose_targets", "api": "Destroy", "params": {},
                    "candidates": [dict(dragon, index=0)], "suggested": [0]}
        self.book.note_target("1-A", decision, [0])
        msgs = self.book.see_log("Dragon (51) was put into Graveyard from Battlefield.", {})
        self.assertEqual([m["event"] for m in msgs], ["revenge"])

    def test_knocking_the_board_down_counts(self):
        cards = [card(50 + i, "Bear", "2-B", power=2, cmc=2) for i in range(4)]
        self.assertEqual(self.book.observe(self.table(9, "1-A", cards)), [])
        self.assertEqual(self.book.observe(self.table(9, "1-A", cards[:3])), [])   # a small dent
        msgs = self.book.observe(self.table(9, "1-A", []))                         # wiped
        self.assertIn("1-A knocked 2-B's board down", msgs[0]["text"])

    def test_simplebot_hunts_only_until_revenge_is_done(self):
        decision = attack("1-A")
        decision["defenders"] = [d | {"is_player": True} for d in decision["defenders"][1:]]
        decision["attackers"] = [{"id": 7, "power": 3, "can_attack": [1, 2, 3]}]
        decision["state"]["players"][3]["battlefield"] = [card(60, "Giant", "4-D", power=9)]  # D is the leader
        decision["deals"] = {"protected": [], "gang_targets": [], "grudges": ["2-B"], "revenge": ["2-B"]}
        self.assertEqual(SimpleBot().declare_attackers(decision)["7"], 1)  # revenge on B first
        decision["deals"]["revenge"] = []                                   # revenge taken
        self.assertEqual(SimpleBot().declare_attackers(decision)["7"], 3)  # back to the biggest threat


class GainCheckTest(unittest.TestCase):
    """How much do I gain, and how much do they gain (weighted by their threat)?"""

    def test_gains(self):
        from showdown.boys import threat
        s = state(you="2-B", lives=(40, 20, 40, 40))
        s["players"][0]["battlefield"] = [card(1, "Giant", "1-A", power=10)]
        s["players"][1]["battlefield"] = [card(2, "Bear", "2-B", power=2)]
        my_gain, their_gain = threat.deal_gains(s, "1-A")
        self.assertEqual(my_gain, 0.5)                 # A could take half my life in one go
        self.assertAlmostEqual(their_gain, 2 / 40)     # I could take 5% of theirs, and A is the top threat
        # The same small threat to a far weaker player counts for less.
        s["players"][0]["battlefield"] = []
        s["players"][2]["battlefield"] = [card(3, "Titan", "3-C", power=20)]
        _, weak_gain = threat.deal_gains(s, "1-A")
        self.assertLess(weak_gain, 2 / 40)

    def test_simplebot_declines_when_they_gain_more(self):
        s = state(you="2-B", lives=(40, 20, 40, 10))
        s["players"][1]["battlefield"] = [card(2, "Hydra", "2-B", power=8)]   # I could hit A hard
        s["players"][3]["battlefield"] = [card(3, "Titan", "4-D", power=12)]  # D leads
        s["players"][0]["battlefield"] = [card(10 + i, "Relic", "1-A", kind="Artifact") for i in range(6)]
        offer = {"id": 1, "kind": "peace", "a": "1-A", "b": "2-B", "rounds": 2}
        deals = {"active": [], "trust": {"1-A": 1.0}, "protected": [], "gang_targets": [], "grudges": []}
        self.assertFalse(SimpleBot().answer_deal({"state": s, "offer": offer, "deals": deals}))  # A gains, I don't
        s["players"][0]["battlefield"].append(card(1, "Giant", "1-A", power=5))   # now A threatens me too
        self.assertTrue(SimpleBot().answer_deal({"state": s, "offer": offer, "deals": deals}))

    def test_fresh_boy_prefers_deals_where_i_gain(self):
        from showdown.boys import features
        from showdown.boys.brain import Brain
        s = state(you="2-B", lives=(40, 40, 40, 40))
        s["players"][1]["battlefield"] = [card(2, "Hydra", "2-B", power=8)]
        deals = {"active": [], "trust": {"1-A": 1.0}, "protected": [], "gang_targets": [], "grudges": []}
        view = {"state": s, "deals": deals, "offer": {"id": 1, "kind": "peace", "a": "1-A", "b": "2-B", "rounds": 2}}
        brain = Brain("fresh")
        p_they_gain = brain.probabilities("answer", features.answer_options(view))[0]
        s2 = state(you="2-B", lives=(40, 40, 40, 40))
        s2["players"][0]["battlefield"] = [card(1, "Hydra", "1-A", power=8)]
        p_i_gain = brain.probabilities("answer", features.answer_options(dict(view, state=s2)))[0]
        self.assertLess(p_they_gain, p_i_gain)

    def test_offers_come_in_every_length(self):
        from showdown.boys import features
        view = {"state": state(turn=9), "deals": {"active": [], "trust": {}, "protected": [],
                                                   "gang_targets": [], "grudges": []}}
        _, offers = features.offer_options(view)
        self.assertEqual({o["rounds"] for o in offers if o["type"] == "peace"}, {1, 2, 3, 4})
        self.assertEqual({o["rounds"] for o in offers if o["type"] == "gang_up"}, {0, 1, 2, 3, 4})


BOLT = {"id": 90, "name": "Lightning Bolt", "type": "Instant", "oracle": "Lightning Bolt deals 3 damage to any target."}
PLUNDERER = {"id": 91, "name": "Generous Plunderer", "type": "Creature", "power": 2, "controller": "1-A",
             "oracle": "At the beginning of your upkeep, you may create a Treasure token. When you do, "
                       "target opponent creates a tapped Treasure token."}


def favour_state(turn=5, active="1-A", hand=(BOLT,), board=()):
    s = state(turn=turn, active=active)
    s["players"][0]["hand"] = list(hand)
    s["players"][0]["battlefield"] = list(board)
    return s


def target_decision(turn, candidates, api="Destroy", suggested=(0,), source="Lightning Bolt"):
    return {"kind": "choose_targets", "api": api, "params": {}, "description": "",
            "candidates": [dict(c, index=i) for i, c in enumerate(candidates)], "suggested": list(suggested),
            "source": {"name": source}, "state": state(turn=turn)}


class FavourTest(unittest.TestCase):
    """Removal or a gift, in return for peace (Adam, 2026-11-18)."""

    def setUp(self):
        self.book = DealBook(["1-A", "2-B", "3-C", "4-D"])

    def test_removal_needs_a_way_to_pay(self):
        bots = {"1-A": Offerer({"type": "removal", "to": "2-B", "against": "3-C", "rounds": 2}), "2-B": Accepter()}
        self.assertEqual(self.book.offer_phase(favour_state(hand=()), bots), [])   # nothing that removes
        msgs = self.book.offer_phase(favour_state(turn=9), bots)
        self.assertEqual([m["event"] for m in msgs], ["offer", "accept"])
        self.assertIn("1-A removes something of 3-C's within 2 rounds, for peace for 2 rounds", msgs[0]["text"])
        self.assertEqual(self.book.view_for("1-A", state(turn=9))["owed"],
                         [{"kind": "removal", "to": "2-B", "against": "3-C", "pay_by": 17, "card_id": None}])

    def removal_deal(self, pay_rounds=None):
        offer = {"type": "removal", "to": "2-B", "against": "3-C"}
        if pay_rounds:
            offer["pay_rounds"] = pay_rounds
        return self.book.offer_phase(favour_state(), {"1-A": Offerer(offer), "2-B": Accepter()})

    def see_board(self, board, turn=6, active="1-A"):
        s = state(turn=turn, active=active)
        s["players"][2]["battlefield"] = [dict(c, controller="3-C") for c in board]
        return self.book.observe(s)

    def gone(self, card):
        return self.book.see_log(f"{card['name']} ({card['id']}) was put into graveyard from Battlefield.", {})

    def test_removing_one_small_creature_does_not_pay(self):
        self.removal_deal()
        squirrel = {"id": 40, "name": "Squirrel", "type": "Creature", "power": 1, "cmc": 0}
        elf = {"id": 41, "name": "Elf", "type": "Creature", "power": 1, "cmc": 1}
        self.see_board([squirrel, elf])
        self.assertEqual(self.gone(squirrel), [])
        self.assertEqual(self.book.view_for("1-A", state(turn=6))["owed"][0]["kind"], "removal")

    def test_removing_their_biggest_creature_pays(self):
        msgs = self.removal_deal()
        self.assertEqual(msgs[1]["deal"]["pay_rounds"], 2)
        bear = {"id": 40, "name": "Bear", "type": "Creature", "power": 2, "cmc": 2}
        elf = {"id": 41, "name": "Elf", "type": "Creature", "power": 1, "cmc": 1}
        self.see_board([bear, elf])
        msgs = self.gone(bear)
        self.assertEqual([m["event"] for m in msgs], ["paid"])
        self.assertEqual(msgs[0]["text"], "1-A removed 3-C's Bear (their biggest creature) for 2-B, as promised")
        self.assertEqual(self.book.view_for("1-A", state(turn=6))["owed"], [])
        self.assertEqual(self.book.offer_phase(state(turn=40, active="2-B"), {}), [])  # paid: no break later
        kinds = [e["kind"] for e in TimelineBuilder().feed(msgs[0])]
        self.assertEqual(kinds, ["deal_paid"])

    def test_engine_pieces_and_big_artifacts_pay(self):
        self.removal_deal()
        pinger = {"id": 40, "name": "Pinger", "type": "Creature", "power": 0, "cmc": 1, "recent_damage": 3}
        dragon = {"id": 41, "name": "Dragon", "type": "Creature", "power": 5, "cmc": 5}
        self.see_board([pinger, dragon])
        self.assertIn("(an engine piece)", self.gone(pinger)[0]["text"])
        self.book.deals[0].paid = False
        rock = {"id": 42, "name": "Mind Stone", "type": "Artifact", "cmc": 2}
        treasure = {"id": 43, "name": "Treasure", "type": "Artifact", "cmc": 0}
        self.see_board([rock, treasure], turn=10)
        self.assertEqual(self.gone(treasure), [])
        self.assertIn("(their biggest artifact)", self.gone(rock)[0]["text"])

    def test_a_wipe_of_small_things_pays(self):
        self.removal_deal()
        tokens = [{"id": 50 + i, "name": "Squirrel", "type": "Creature", "power": 1} for i in range(4)]
        self.see_board(tokens + [{"id": 60, "name": "Dragon", "type": "Creature", "power": 5}])
        self.assertEqual(self.gone(tokens[0]) + self.gone(tokens[1]), [])
        msgs = self.gone(tokens[2])
        self.assertEqual(msgs[0]["text"], "1-A wiped 3 of 3-C's permanents for 2-B, as promised")

    def test_off_turn_removal_counts_only_if_the_payer_aimed_it(self):
        self.removal_deal()
        bear = {"id": 40, "name": "Bear", "type": "Creature", "power": 3}
        self.see_board([bear], turn=7, active="3-C")
        self.assertEqual(self.gone(bear), [])  # someone else's doing
        self.book.deals[0].paid = False
        self.see_board([bear], turn=8, active="4-D")
        self.book.note_target("1-A", target_decision(8, [dict(bear, controller="3-C")]), [0])
        self.assertEqual([m["event"] for m in self.gone(bear)], ["paid"])

    def test_knocking_their_board_down_pays(self):
        self.removal_deal()
        big = [{"id": 40 + i, "name": "Wall", "type": "Creature", "power": 0} for i in range(2)]
        self.see_board(big + [{"id": 45, "name": "Dragon", "type": "Creature", "power": 6}])
        msgs = self.see_board(big)
        self.assertEqual(msgs[0]["text"], "1-A knocked 3-C's board down for 2-B, as promised")

    def test_unpaid_favour_is_a_broken_deal(self):
        self.removal_deal(pay_rounds=1)
        self.assertIn("within 1 round,", self.book.deals[0].describe())
        self.assertEqual(self.book.offer_phase(state(turn=9, active="1-A"), {}), [])   # still has until turn 9
        msgs = self.book.offer_phase(state(turn=10, active="2-B"), {})
        self.assertEqual([m["event"] for m in msgs], ["break"])
        self.assertEqual(msgs[0]["breaker"], "1-A")
        self.assertEqual(msgs[0]["deal"]["broken_how"], "unpaid")
        self.assertIn("by never paying (the promised removal on 3-C never came)", msgs[0]["text"])
        self.assertEqual(self.book.view_for("2-B", state())["revenge"], ["1-A"])

    def test_two_rounds_to_pay(self):
        self.removal_deal(pay_rounds=2)
        self.assertEqual(self.book.offer_phase(state(turn=13, active="1-A"), {}), [])
        self.assertEqual([m["event"] for m in self.book.offer_phase(state(turn=14, active="2-B"), {})], ["break"])

    def test_pay_rounds_must_be_1_or_2(self):
        self.assertEqual(self.removal_deal(pay_rounds=3), [])

    def test_gift_paid_by_helping_the_partner(self):
        bots = {"1-A": Offerer({"type": "gift", "to": "2-B"}), "2-B": Accepter()}
        self.assertEqual(self.book.offer_phase(favour_state(hand=()), bots), [])   # nothing to give
        self.book.offer_phase(favour_state(turn=9, hand=(), board=(PLUNDERER,)), bots)
        players = [{"name": n, "is_player": True} for n in ("2-B", "3-C", "4-D")]
        msgs = self.book.note_target("1-A", target_decision(10, players, api="Token", source="Generous Plunderer"), [0])
        self.assertEqual(msgs[0]["text"], "1-A gives 2-B a gift (Generous Plunderer), as promised")

    def test_removal_on_my_peace_partner_breaks_the_peace(self):
        self.book.offer_phase(state(turn=5, active="3-C"), peace("3-C", "1-A"))
        msgs = self.book.offer_phase(favour_state(turn=9),
                                     {"1-A": Offerer({"type": "removal", "to": "2-B", "against": "3-C"}),
                                      "2-B": Accepter()})
        self.assertEqual([m["event"] for m in msgs], ["offer", "accept", "break"])
        self.assertIn("1-A BREAKS the peace with 3-C by promising a removal on 3-C", msgs[-1]["text"])

    def test_boy_pays_for_an_unpaid_favour_on_its_offer(self):
        from showdown.bots.boy_bot import BoyBot
        from showdown.boys.brain import Step
        from showdown.boys.reward import BROKE_A_DEAL
        boy = BoyBot("favour-test", learn=False)
        which = Step("offer", [{"offer_removal": 1.0}], [1.0], picked=0)
        boy.offer_steps = [Step("offer_whether", [{}, {}], [0.5, 0.5], picked=1), which]
        boy.offer_answered({"id": 7}, True)
        boy.deal_broken({"id": 7, "a": "1-A", "b": "2-B", "broken_how": "unpaid"}, breaker="1-A", player="1-A")
        self.assertEqual(which.deal_bonus, BROKE_A_DEAL)


class NamedRemovalTest(unittest.TestCase):
    """ "Remove Kefka from Kuja": one named card, and only that card pays (Adam, 2026-11-18)."""

    KEFKA = {"id": 70, "name": "Kefka", "type": "Creature", "power": 4, "cmc": 5, "commander": True}
    ELF = {"id": 71, "name": "Elf", "type": "Creature", "power": 1, "cmc": 1}
    DRAGON = {"id": 72, "name": "Dragon", "type": "Creature", "power": 6, "cmc": 6}

    def setUp(self):
        self.book = DealBook(["1-A", "2-B", "3-C", "4-D"])

    def board(self, cards, turn=5, active="1-A"):
        s = favour_state(turn=turn, active=active)
        s["players"][2]["battlefield"] = [dict(c, controller="3-C") for c in cards]
        return s

    def offer(self, card=70):
        s = self.board([self.KEFKA, self.ELF, self.DRAGON])
        offer = {"type": "removal", "to": "2-B", "against": "3-C", "card": card}
        msgs = self.book.offer_phase(s, {"1-A": Offerer(offer), "2-B": Accepter()})
        self.book.observe(s)
        return msgs

    def gone(self, card):
        return self.book.see_log(f"{card['name']} ({card['id']}) was put into graveyard from Battlefield.", {})

    def test_offer_names_the_card(self):
        msgs = self.offer()
        self.assertIn("1-A removes 3-C's Kefka within 2 rounds", msgs[0]["text"])
        self.assertEqual(msgs[1]["deal"]["card_id"], 70)
        self.assertEqual(self.offer(card=999), [])  # not on 3-C's battlefield

    def test_only_the_named_card_pays(self):
        self.offer()
        self.assertEqual(self.gone(self.DRAGON), [])  # big, but not the one promised
        msgs = self.gone(self.KEFKA)
        self.assertEqual(msgs[0]["text"], "1-A removed 3-C's Kefka for 2-B, as promised")

    def test_someone_else_removing_it_ends_the_deal_without_blame(self):
        self.offer()
        self.book.observe(self.board([self.KEFKA, self.ELF], turn=6, active="4-D"))
        msgs = self.gone(self.KEFKA)
        self.assertEqual([m["event"] for m in msgs], ["end"])
        self.assertIn("Kefka is gone, so there's nothing left to pay", msgs[0]["text"])
        self.assertEqual(self.book.offer_phase(state(turn=40, active="2-B"), {}), [])  # no break later
        self.assertEqual(self.book.grudges.get("2-B", set()), set())

    def test_stolen_card_ends_the_deal_too(self):
        self.offer()
        s = self.board([self.ELF], turn=6, active="4-D")
        s["players"][3]["battlefield"] = [dict(self.KEFKA, controller="4-D")]
        msgs = self.book.observe(s)
        self.assertEqual([m["event"] for m in msgs], ["end"])

    def test_biggest_threat_card_and_can_hit(self):
        from showdown.deals import biggest_threat_card, can_hit
        pinger = {"id": 73, "name": "Pinger", "type": "Creature", "power": 0, "cmc": 1, "recent_damage": 6}
        self.assertEqual(biggest_threat_card({"battlefield": [self.ELF, self.DRAGON]})["name"], "Dragon")
        self.assertEqual(biggest_threat_card({"battlefield": [self.DRAGON, pinger]})["name"], "Pinger")
        self.assertIsNone(biggest_threat_card({"battlefield": [{"id": 1, "name": "Squirrel", "type": "Creature", "power": 1},
                                                               {"id": 2, "name": "Elf", "type": "Creature", "power": 1}]}))
        rock = {"id": 74, "name": "Mind Stone", "type": "Artifact", "cmc": 2}
        self.assertTrue(can_hit(BOLT, self.DRAGON))
        self.assertFalse(can_hit(BOLT, rock))
        self.assertTrue(can_hit({"oracle": "Destroy target artifact or enchantment."}, rock))

    def test_boys_get_named_options(self):
        from showdown.boys.features import offer_options
        s = self.board([self.KEFKA, self.ELF], turn=9)
        view = {"kind": "offer_deal", "player": "1-A", "state": s,
                "deals": DealBook(["1-A", "2-B", "3-C", "4-D"]).view_for("1-A", s)}
        feats, offers = offer_options(view)
        named = [(f, o) for f, o in zip(feats, offers) if o.get("card") == 70]
        self.assertTrue(named)
        self.assertEqual(named[0][0]["removal_named_can_hit"], 1.0)
        self.assertTrue(all(o["against"] == "3-C" for _, o in named))


class GangUpReasonTest(unittest.TestCase):
    """Pick the kind of deal first; gang-ups are more tempting with a reason (Adam, 2026-11-20)."""

    def test_harm_is_remembered_for_a_round(self):
        book = DealBook(["1-A", "2-B", "3-C", "4-D"])
        book.observe(state(turn=5, active="3-C"))
        book.see_log("Goblin (12) deals 3 combat damage to 1-A.", {12: "3-C"})
        book.see_log("Elf (13) deals 1 combat damage to 1-A.", {13: "2-B"})  # a ping: not enough
        book.note_target("4-D", target_decision(5, [{"name": "1-A", "is_player": True}], api="LoseLife"), [0])
        self.assertEqual(book.view_for("1-A", state(turn=8))["hurt_me"], ["3-C", "4-D"])
        self.assertEqual(book.view_for("1-A", state(turn=9))["hurt_me"], [])  # a round later: forgotten

    def test_one_option_per_kind_and_gang_reason_features(self):
        from showdown.boys.features import offer_type_options
        s = favour_state(turn=9)
        view = {"state": s, "deals": {"active": [], "trust": {}, "protected": [], "hurt_me": ["3-C"]}}
        opts = offer_type_options(view, ["gang_up", "removal"])
        self.assertEqual(len(opts), 2)
        self.assertEqual(opts[0]["type_gang_vs_hurt_me"], 1.0)
        self.assertNotIn("type_gang_vs_hurt_me", opts[1])

    def test_gang_option_knows_who_hurt_me(self):
        from showdown.boys.features import offer_options
        s = state(turn=9)
        view = {"state": s, "menu": ["gang_up"], "deals": {**DealBook(["1-A", "2-B", "3-C", "4-D"]).view_for("1-A", s),
                                                         "hurt_me": ["3-C"]}}
        feats, offers = offer_options(view)
        for f, o in zip(feats, offers):
            self.assertEqual(f["gang_against_hurt_me"], 1.0 if o["against"] == "3-C" else 0.0)


class PushBackTest(unittest.TestCase):
    """The target of a gang-up pushes back: one real setback per gang member (Adam, 2026-11-20)."""

    def setUp(self):
        self.book = DealBook(["1-A", "2-B", "3-C", "4-D"])
        bots = {"1-A": Offerer({"type": "gang_up", "to": "2-B", "against": "3-C", "rounds": 2}), "2-B": Accepter()}
        self.book.offer_phase(state(turn=9), bots)

    def test_target_pushes_back_against_both_no_grudge(self):
        view = self.book.view_for("3-C", state(turn=9))
        self.assertEqual(view["push_back"], ["1-A", "2-B"])
        self.assertEqual(view["revenge"], [])
        self.assertEqual(view["grudges"], [])
        self.assertEqual(self.book.trust["3-C"]["1-A"], 1.0)  # Adam: push back only, no trust drop

    def test_one_setback_ends_it_for_that_member(self):
        self.book.observe(state(turn=11, active="3-C"))
        msgs = self.book.see_log("Dragon (5) deals 5 combat damage to 1-A.", {5: "3-C"})
        self.assertEqual([m["event"] for m in msgs], ["pushback"])
        self.assertEqual(msgs[0]["text"], "3-C dealt 5 damage to 1-A. 3-C pushed back against 1-A's gang-up.")
        self.assertEqual(self.book.view_for("3-C", state(turn=11))["push_back"], ["2-B"])
        kinds = [e["kind"] for e in TimelineBuilder().feed(msgs[0])]
        self.assertEqual(kinds, ["deal_pushback"])

    def test_over_when_the_gang_up_is(self):
        self.book.observe(state(turn=18, active="3-C"))  # 2 rounds from turn 9: over after turn 17
        self.assertEqual(self.book.view_for("3-C", state(turn=18))["push_back"], [])

    def test_simplebot_hits_the_gang_first(self):
        decision = attack("1-A")
        decision["defenders"] = [d | {"is_player": True} for d in decision["defenders"][1:]]
        decision["attackers"] = [{"id": 7, "power": 3, "can_attack": [1, 2, 3]}]
        decision["state"]["players"][3]["battlefield"] = [card(60, "Giant", "4-D", power=9)]  # D is the leader
        decision["deals"] = {"protected": [], "gang_targets": [], "grudges": [], "revenge": [], "push_back": ["2-B"]}
        self.assertEqual(SimpleBot().declare_attackers(decision)["7"], 1)  # push back against B
        decision["deals"]["push_back"] = []
        self.assertEqual(SimpleBot().declare_attackers(decision)["7"], 3)  # back to the biggest threat


class PeaceOnIceTest(unittest.TestCase):
    """Plain peace deals can be switched off (Adam, 2026-11-19); the other deals still work."""

    def setUp(self):
        deals.PEACE_DEALS = False
        self.book = DealBook(["1-A", "2-B", "3-C", "4-D"])

    def tearDown(self):
        deals.PEACE_DEALS = True

    def test_peace_offers_are_refused_but_gang_ups_work(self):
        bots = {"1-A": Offerer({"type": "peace", "to": "2-B", "rounds": 2}), "2-B": Accepter()}
        self.assertEqual(self.book.offer_phase(state(turn=9), bots), [])
        bots["1-A"] = Offerer({"type": "gang_up", "to": "2-B", "against": "3-C", "rounds": 2})
        self.assertEqual([m["event"] for m in self.book.offer_phase(state(turn=13), bots)], ["offer", "accept"])

    def test_bots_are_told_and_dont_offer_peace(self):
        from showdown.boys.features import offer_options
        menus = []

        class Spy(Bot):
            def offer_deal(self, view):
                menus.append(view["menu"])
                return None
        self.book.offer_phase(state(turn=9), {"1-A": Spy()})
        self.assertNotIn("peace", menus[0])
        s = state(turn=9)
        view = {"kind": "offer_deal", "player": "1-A", "state": s, "menu": menus[0],
                "deals": self.book.view_for("1-A", s)}
        _, offers = offer_options(view)
        self.assertFalse(any(o["type"] == "peace" for o in offers))
        self.assertIsNone(SimpleBot().offer_deal(view))  # SimpleBot's "we're ahead" peace: no deal instead

    def test_environment_switch_turns_it_back_on(self):
        import os
        os.environ["SHOWDOWN_PEACE_DEALS"] = "1"
        try:
            self.assertIn("peace", deals.enabled_deal_types())
        finally:
            del os.environ["SHOWDOWN_PEACE_DEALS"]
        self.assertNotIn("peace", deals.enabled_deal_types())


class SharePlanTest(unittest.TestCase):
    """A recurring gift handed out in turn builds goodwill; skipping someone doesn't."""

    def setUp(self):
        self.book = DealBook(["1-A", "2-B", "3-C", "4-D"])
        self.players = [{"name": n, "is_player": True} for n in ("2-B", "3-C", "4-D")]

    def share(self):
        return self.book.offer_phase(favour_state(turn=9, hand=(), board=(PLUNDERER,)),
                                     {"1-A": Offerer({"type": "share"})})

    def gift(self, to_index, turn=10):
        d = target_decision(turn, self.players, api="Token", source="Generous Plunderer")
        return self.book.note_target("1-A", d, [to_index])

    def test_announce_and_share_in_turn(self):
        msgs = self.share()
        self.assertEqual(msgs[0]["text"], "1-A will share Generous Plunderer in turn: 2-B, then 3-C, then 4-D")
        self.assertEqual(self.book.view_for("1-A", state())["share_next"], "2-B")
        self.assertEqual(self.book.view_for("3-C", state())["sharing_with_me"], ["1-A"])
        self.book.trust["2-B"]["1-A"] = 0.8
        msgs = self.gift(0)
        self.assertEqual(msgs[0]["text"], "1-A shares Generous Plunderer with 2-B, as planned")
        self.assertAlmostEqual(self.book.trust["2-B"]["1-A"], 0.85)
        self.assertEqual(self.book.view_for("1-A", state())["share_next"], "3-C")
        kinds = [e["kind"] for m in msgs for e in TimelineBuilder().feed(m)]
        self.assertEqual(kinds, ["deal_shared"])

    def test_skipping_someone_costs_trust(self):
        self.share()
        msgs = self.gift(2)  # 4-D instead of 2-B
        self.assertEqual(msgs[0]["event"], "skipped")
        self.assertIn("2-B was skipped", msgs[0]["text"])
        self.assertAlmostEqual(self.book.trust["2-B"]["1-A"], 0.9)
        self.assertEqual(self.book.view_for("1-A", state())["share_next"], "2-B")  # after 4-D comes 2-B again

    def test_only_one_plan_and_only_with_a_recurring_gift(self):
        self.assertEqual(self.book.offer_phase(favour_state(turn=5, hand=()), {"1-A": Offerer({"type": "share"})}), [])
        self.share()
        self.assertEqual(self.book.offer_phase(favour_state(turn=13, hand=(), board=(PLUNDERER,)),
                                               {"1-A": Offerer({"type": "share"})}), [])

    def test_simplebot_announces_and_follows_the_plan(self):
        view = {"state": favour_state(turn=2, hand=(), board=(PLUNDERER,)),
                "deals": {"active": [], "trust": {}, "protected": [], "gang_targets": [], "sharing": False}}
        self.assertEqual(SimpleBot().offer_deal(view), {"type": "share"})
        d = target_decision(10, self.players, api="Token", suggested=[2])
        d["deals"] = {"share_next": "3-C"}
        self.assertEqual(SimpleBot().choose_targets(d), [1])
        harmful = target_decision(10, self.players, api="LoseLife")
        harmful["deals"] = {"share_next": "3-C"}
        self.assertIsNone(SimpleBot().choose_targets(harmful))  # not a gift: Forge's pick

    def test_boys_start_out_following_the_plan(self):
        from showdown.boys import features
        from showdown.boys.brain import Brain
        d = target_decision(10, self.players, api="Token", suggested=[])
        d["deals"] = {"share_next": "3-C"}
        d["state"]["you"] = "1-A"
        probs = Brain("fresh").probabilities("target", features.target_options(d))
        self.assertEqual(max(range(3), key=lambda i: probs[i]), 1)


class GiftPlayTest(unittest.TestCase):
    def test_say_yes_to_an_optional_gift_only_when_it_pays_something(self):
        decision = {"kind": "confirm_trigger", "source": PLUNDERER, "description": "you may create a Treasure token"}
        self.assertIsNone(Bot().confirm_trigger(dict(decision, deals={"owed": [], "share_next": None})))
        self.assertTrue(Bot().confirm_trigger(dict(decision, deals={"owed": [], "share_next": "2-B"})))
        self.assertTrue(Bot().confirm_trigger(dict(decision, deals={"owed": [{"kind": "gift", "to": "2-B", "against": None}]})))
        other = dict(decision, source={"name": "Bear", "oracle": "you may draw a card"}, deals={"share_next": "2-B"})
        self.assertIsNone(Bot().confirm_trigger(other))

    def test_boys_see_plays_that_pay(self):
        from showdown.boys import features
        loran = {"index": 0, "card": {"name": "Loran", "oracle": "{T}: You and target opponent each draw a card."},
                 "description": "You and target opponent each draw a card."}
        bolt = {"index": 1, "card": BOLT, "is_spell": True, "description": ""}
        owed = {"owed": [{"kind": "removal", "to": "2-B", "against": "3-C"}], "share_next": "2-B"}
        self.assertEqual(features.favour_play_features(loran, loran["card"], False, owed), {"play_gives_gift": 1.0})
        self.assertEqual(features.favour_play_features(bolt, BOLT, False, owed), {"play_pays_removal": 1.0})
        self.assertEqual(features.favour_play_features(bolt, BOLT, False, {"owed": []}), {})


if __name__ == "__main__":
    unittest.main()


class GangUpTargetTest(unittest.TestCase):
    """Dodging the agreed target costs a little trust; removal on it is liked (Adam, 2026-11-25)."""

    def book(self):
        book = DealBook(["1-A", "2-B", "3-C", "4-D"])
        book.deals.append(deals.Deal(id=1, kind="gang_up", a="1-A", b="2-B", against="3-C", made_turn=5,
                                     expires_turn=12))
        return book

    def test_dodging_the_target_costs_trust(self):
        book = self.book()
        book.check_attack("1-A", attack("1-A"), {"7": 3})  # hits 4-D while 3-C was open
        self.assertAlmostEqual(book.trust["2-B"]["1-A"], 1.0 - deals.DODGE_TRUST_LOSS)  # all of it went elsewhere
        book = self.book()
        small = attack("1-A")
        small["attackers"] = [{"id": 7, "power": 1, "can_attack": [0, 1, 2, 3]},
                              {"id": 8, "power": 4, "can_attack": [0, 1, 2, 3]}]
        book.check_attack("1-A", small, {"7": 3})  # a little pressure on 4-D is fine
        self.assertEqual(book.trust["2-B"]["1-A"], 1.0)
        book = self.book()
        book.check_attack("1-A", attack("1-A"), {})  # staying home is neutral
        self.assertEqual(book.trust["2-B"]["1-A"], 1.0)

    def test_boy_inputs(self):
        from showdown.boys import features
        book = self.book()
        s = state(turn=6)
        decision = dict(attack("1-A"), deals=book.view_for("1-A", s))
        decision["defenders"] = [dict(d, is_player=True) for d in decision["defenders"]]
        decision["state"]["players"][0]["battlefield"] = [{"id": 7, "name": "Bear", "type": "Creature",
                                                           "power": 2, "toughness": 2, "controller": "1-A"}]
        ctx = features.attack_context(decision)
        feats, targets = features.attack_options(decision["attackers"][0], decision, ctx)
        by_target = dict(zip(targets, feats))
        self.assertEqual(by_target[2].get("attack_gang_target"), 1.0)
        self.assertEqual(by_target[3].get("attack_dodges_gang_target"), 1.0)
        self.assertIsNone(by_target[1].get("attack_dodges_gang_target"))  # the partner: that's a break instead

    def test_removal_on_the_target_is_an_input(self):
        from showdown.boys import features
        book = self.book()
        s = state(turn=6)
        bear = {"id": 50, "name": "Bear", "type": "Creature", "power": 2, "toughness": 2, "cmc": 2, "oracle": ""}
        decision = {"kind": "choose_targets", "state": s, "api": "Destroy", "params": {},
                    "description": "Destroy target creature.", "source": {"name": "Doom Blade", "cmc": 2},
                    "deals": book.view_for("1-A", s), "suggested": [0], "min": 1, "max": 1,
                    "candidates": [dict(bear, index=0, controller="3-C", is_player=False),
                                   dict(bear, id=51, index=1, controller="4-D", is_player=False)]}
        feats = features.target_options(decision)
        self.assertEqual(feats[0].get("hurt_gang_target"), 1.0)
        self.assertIsNone(feats[1].get("hurt_gang_target"))


class KingmakingTest(unittest.TestCase):
    """Team up against a far-ahead leader, not with them; a kingmaking gang-up
    gets a 2v2 answer from the two left out (Adam, 2026-12-02)."""

    def table(self, leader_power):
        st = state(you="2-B", lives=(30, 30, 30, 30))
        for p in st["players"]:
            p["battlefield"] = [{"name": "Bear", "type": "Creature", "power": 2}]
        st["players"][2]["battlefield"] = [{"name": "Beast", "type": "Creature", "power": leader_power}]  # 3-C
        return st

    def test_table_lead_grows_with_the_gap(self):
        from showdown.boys import threat
        self.assertEqual(threat.table_lead(self.table(2))[1], 0.0)   # all equal: no leader to speak of
        name, lead = threat.table_lead(self.table(5))
        self.assertEqual(name, "3-C")
        self.assertTrue(0 < lead < 1)
        self.assertEqual(threat.table_lead(self.table(20))[1], 1.0)  # far ahead

    def deals(self, gangs=()):
        return {"active": [], "trust": {}, "protected": [], "gang_targets": [], "grudges": [], "gangs": list(gangs)}

    def offer_prob(self, st, to, against, gangs=()):
        from showdown.boys import features
        from showdown.boys.brain import Brain
        feats, offers = features.offer_options({"state": st, "deals": self.deals(gangs), "menu": ["gang_up"]})
        probs = Brain("fresh").probabilities("offer", feats)
        return sum(p for p, o in zip(probs, offers) if o["to"] == to and o["against"] == against)

    def test_teaming_with_a_far_ahead_leader_starts_disliked(self):
        close, far = self.table(3), self.table(20)
        # Me (2-B) with the leader 3-C against 4-D: rarer the further 3-C is ahead.
        self.assertLess(self.offer_prob(far, "3-C", "4-D"), self.offer_prob(close, "3-C", "4-D"))
        # ...and against the leader with 1-A: more likely the further 3-C is ahead.
        self.assertGreater(self.offer_prob(far, "1-A", "3-C"), self.offer_prob(close, "1-A", "3-C"))

    def test_accepting_the_leaders_offer_starts_disliked(self):
        from showdown.boys import features
        from showdown.boys.brain import Brain
        brain = Brain("fresh")
        st = self.table(20)
        from_leader = {"state": st, "deals": self.deals(),
                       "offer": {"id": 1, "kind": "gang_up", "a": "3-C", "b": "2-B", "against": "4-D"}}
        vs_leader = dict(from_leader, offer={"id": 2, "kind": "gang_up", "a": "1-A", "b": "2-B", "against": "3-C"})
        p_from = brain.probabilities("answer", features.answer_options(from_leader))[0]
        p_vs = brain.probabilities("answer", features.answer_options(vs_leader))[0]
        self.assertLess(p_from, 0.1)
        self.assertGreater(p_vs, p_from)

    def test_left_out_players_answer_a_kingmaking_gang_up(self):
        from showdown.boys import features
        st = self.table(6)
        king = [{"members": ["3-C", "4-D"], "against": "1-A"}]   # the leader teamed up with 4-D
        view = {"state": st, "deals": self.deals(king)}
        self.assertEqual(features.kingmaker_gang(view), ("3-C", {"1-A", "2-B"}))
        self.assertTrue(features.counters_kingmaker(view, "1-A", "3-C"))
        self.assertFalse(features.counters_kingmaker(view, "1-A", "4-D"))   # the 2v2 goes for the leader
        self.assertGreater(self.offer_prob(st, "1-A", "3-C", king), self.offer_prob(st, "1-A", "3-C"))
        # A member of the gang-up sees no kingmaker to answer.
        self.assertEqual(features.kingmaker_gang(dict(view, state=dict(st, you="4-D")))[0], None)

    def test_deal_book_lists_every_gang_up(self):
        book = DealBook(["1-A", "2-B", "3-C", "4-D"])
        book.offer_phase(state(), {"1-A": Offerer({"type": "gang_up", "to": "2-B", "against": "3-C"}),
                                   "2-B": Accepter()})
        self.assertEqual(book.view_for("4-D", state())["gangs"],
                         [{"members": ["1-A", "2-B"], "against": "3-C"}])


class TwoVTwoTest(unittest.TestCase):
    """A and B gang up on C; D joins C against A: a 2v2 (Adam, 2026-12-28)."""

    def setUp(self):
        self.book = DealBook(["1-A", "2-B", "3-C", "4-D"])
        self.book.offer_phase(state(turn=5), {"1-A": Offerer({"type": "gang_up", "to": "2-B", "against": "3-C"}),
                                              "2-B": Accepter()})
        self.msgs = self.book.offer_phase(state(turn=8, active="4-D", you="4-D"),
                                          {"4-D": Offerer({"type": "gang_up", "to": "3-C", "against": "1-A"}),
                                           "3-C": Accepter()})

    def test_both_partners_see_the_joiner_as_enemy(self):
        self.assertEqual(self.book.view_for("1-A", state(turn=8))["enemy_side"], ["4-D"])
        self.assertEqual(self.book.view_for("2-B", state(turn=8))["enemy_side"], ["4-D"])

    def test_it_works_both_ways(self):
        self.assertEqual(self.book.view_for("3-C", state(turn=8))["enemy_side"], ["2-B"])
        self.assertEqual(self.book.view_for("4-D", state(turn=8))["enemy_side"], ["2-B"])

    def test_the_accept_line_names_the_2v2(self):
        accept = next(m for m in self.msgs if m.get("event") == "accept")
        self.assertIn("That makes it a 2v2: 4-D and 3-C against 1-A and 2-B", accept["text"])

    def test_no_2v2_without_a_joiner(self):
        book = DealBook(["1-A", "2-B", "3-C", "4-D"])
        msgs = book.offer_phase(state(turn=5), {"1-A": Offerer({"type": "gang_up", "to": "2-B", "against": "3-C"}),
                                                "2-B": Accepter()})
        self.assertEqual(book.view_for("1-A", state())["enemy_side"], [])
        self.assertNotIn("2v2", next(m for m in msgs if m.get("event") == "accept")["text"])

    def test_it_ends_with_the_other_gang_up(self):
        self.book.deals[-1].ended = "test"
        self.assertEqual(self.book.view_for("2-B", state(turn=9))["enemy_side"], [])

    def test_hitting_the_joiner_is_not_dodging(self):
        self.book.trust["2-B"]["1-A"] = 0.5
        self.book.check_attack("1-A", attack("1-A", turn=9), {"7": 3})  # A hits D, C was open
        self.assertAlmostEqual(self.book.trust["2-B"]["1-A"], 0.5)

    def test_simplebot_attacks_the_joiner_like_the_target(self):
        # Before, the gang-up target C always came first. Now D counts the same,
        # so the usual order decides: D is on 1 life and can be finished.
        decision = attack("2-B", turn=9)
        decision["state"]["players"][3]["life"] = 1
        for d in decision["defenders"]:
            d["is_player"] = True
        decision["deals"] = self.book.view_for("2-B", decision["state"])
        self.assertEqual(SimpleBot().declare_attackers(decision)["7"], 3)

    def test_boy_features_and_reward(self):
        from showdown.boys import features
        from showdown.boys.reward import DAMAGE, TWO_V_TWO_HIT
        from showdown.bots.boy_bot import BoyBot
        decision = attack("2-B", turn=9)
        for d in decision["defenders"]:
            d["is_player"] = True
        decision["deals"] = self.book.view_for("2-B", decision["state"])
        ctx = features.attack_context(decision)
        opts, targets = features.attack_options(decision["attackers"][0], decision, ctx)
        at_d = opts[targets.index(3)]
        self.assertEqual(at_d.get("attack_enemy_side"), 1.0)
        self.assertNotIn("attack_dodges_gang_target", at_d)
        self.assertNotIn("attack_dodges_gang_target", opts[targets.index(2)])
        # 4 combat damage to D: the usual damage reward plus the 2v2 bonus.
        boy = BoyBot("two-v-two-test", learn=False)
        boy.two_v_two[9] = {"3-C", "4-D"}
        boy.attacked[9] = {7}
        boy.hit_weights[9] = {"4-D": 1.0}
        boy.combat_hits[(9, 7, "4-D")] = 4
        from showdown.boys.brain import Step
        step = Step("attack", [{"stay_home": 1.0}], [1.0], picked=0)
        step.turn, step.attacker = 9, 7
        self.assertAlmostEqual(boy._attack_bonus(step), 4 * DAMAGE + 4 * TWO_V_TWO_HIT)

    def test_leader_hits_do_not_earn_both_bonuses(self):
        from showdown.boys.brain import Step
        from showdown.boys.reward import DAMAGE, GANG_HIT_LEADER, TWO_V_TWO_HIT
        from showdown.bots.boy_bot import BoyBot
        boy = BoyBot("two-v-two-test", learn=False)
        boy.two_v_two[9] = {"3-C", "4-D"}
        boy.gang_leader[9] = "3-C"
        boy.attacked[9] = {7, 8}
        boy.hit_weights[9] = {"3-C": 1.0, "4-D": 1.0}
        boy.combat_hits[(9, 7, "3-C")] = 4
        boy.combat_hits[(9, 8, "4-D")] = 2
        at_leader = Step("attack", [{"stay_home": 1.0}], [1.0], picked=0)
        at_leader.turn, at_leader.attacker = 9, 7
        at_joiner = Step("attack", [{"stay_home": 1.0}], [1.0], picked=0)
        at_joiner.turn, at_joiner.attacker = 9, 8
        self.assertAlmostEqual(boy._attack_bonus(at_leader), 4 * DAMAGE + 4 * GANG_HIT_LEADER)
        self.assertAlmostEqual(boy._attack_bonus(at_joiner), 2 * DAMAGE + 2 * TWO_V_TWO_HIT)


def board(st, name, power):
    """Give ``name`` one creature of ``power`` (threat counts power most)."""
    for p in st["players"]:
        if p["name"] == name:
            p["battlefield"] = [{"id": 90 + len(name), "name": "Beast", "type": "Creature", "power": power,
                                 "toughness": power}]
    return st


class Leaver(Bot):
    def leave_deal(self, view):
        return True


class RunawayGangUpTest(unittest.TestCase):
    """Gang-ups and a player far ahead of the table (Adam, 2026-12-28):
    the job is done once they're level again, and a partner who runs away can
    be left openly or betrayed."""

    def gang(self, st, against="3-C"):
        book = DealBook(["1-A", "2-B", "3-C", "4-D"])
        book.offer_phase(st, {"1-A": Offerer({"type": "gang_up", "to": "2-B", "against": against, "rounds": 0}),
                              "2-B": Accepter()})
        return book

    def test_job_done_when_the_runaway_is_level_again(self):
        book = self.gang(board(state(turn=5), "3-C", 20))   # C: 24 threat, the others ~4-6
        self.assertTrue(book.deals[0].vs_runaway)
        msgs = book.offer_phase(state(turn=6, active="2-B", you="2-B"), {})  # C's board is gone
        self.assertFalse(book.has_deal("1-A", "2-B", 6))
        self.assertIn("no longer far ahead", book.deals[0].ended)
        self.assertTrue(any("no longer far ahead" in m["text"] for m in msgs))
        self.assertEqual(book.grudges, {})

    def test_kept_trust_when_tested(self):
        book = self.gang(board(state(turn=5), "3-C", 20))
        book.deals[0].tested = True
        book.trust["1-A"]["2-B"] = 0.8
        msgs = book.offer_phase(state(turn=6, active="2-B", you="2-B"), {})
        self.assertEqual([m["event"] for m in msgs], ["kept"])
        self.assertIn("gang-up is done", msgs[0]["text"])
        self.assertAlmostEqual(book.trust["1-A"]["2-B"], 0.9)

    def test_still_far_ahead_keeps_the_gang_up(self):
        book = self.gang(board(state(turn=5), "3-C", 20))
        st = board(board(state(turn=6, active="2-B", you="2-B"), "3-C", 12), "1-A", 6)  # 15.5 vs 10.5: 1.48x
        book.offer_phase(st, {})
        self.assertTrue(book.has_deal("1-A", "2-B", 6))

    def test_ordinary_gang_ups_run_their_course(self):
        book = self.gang(state(turn=5))          # nobody far ahead when it was made
        self.assertFalse(book.deals[0].vs_runaway)
        book.offer_phase(state(turn=6, active="2-B", you="2-B"), {})
        self.assertTrue(book.has_deal("1-A", "2-B", 6))

    def test_2v2_the_other_gang_up_stays(self):
        book = self.gang(board(state(turn=5), "3-C", 20))
        book.offer_phase(board(state(turn=8, active="4-D", you="4-D"), "3-C", 20),
                         {"4-D": Offerer({"type": "gang_up", "to": "3-C", "against": "1-A"}), "3-C": Accepter()})
        self.assertEqual(book.view_for("1-A", state(turn=8))["enemy_side"], ["4-D"])
        book.offer_phase(state(turn=9, active="1-A", you="1-A"), {})
        self.assertFalse(book.has_deal("1-A", "2-B", 9))
        self.assertTrue(book.has_deal("3-C", "4-D", 9))   # that one wasn't against a runaway
        self.assertEqual(book.view_for("1-A", state(turn=9))["enemy_side"], [])

    def test_partner_runs_away_honest_exit(self):
        book = self.gang(state(turn=5))
        st = board(state(turn=6, active="1-A", you="1-A"), "2-B", 20)   # B ran far ahead
        self.assertEqual(book.view_for("1-A", st)["runaway_partners"], ["2-B"])
        book.last_offer_turn = 5
        msgs = book.offer_phase(st, {"1-A": Leaver()})
        self.assertFalse(book.has_deal("1-A", "2-B", 6))
        self.assertTrue(any("openly leaves" in m["text"] for m in msgs))
        self.assertEqual(book.grudges, {})
        self.assertEqual(book.revenge_owed("2-B"), [])
        self.assertAlmostEqual(book.trust["2-B"]["1-A"], 1.0 - deals.LEAVE_TRUST_LOSS)
        self.assertAlmostEqual(book.trust["3-C"]["1-A"], 1.0)

    def test_staying_is_allowed_and_only_asked_when_partner_runs_away(self):
        asked = []

        class Stayer(Bot):
            def leave_deal(self, view):
                asked.append(view["partner"])
                return False

        book = self.gang(state(turn=5))
        book.offer_phase(state(turn=6, active="1-A", you="1-A"), {"1-A": Stayer()})
        self.assertEqual(asked, [])                     # B isn't far ahead: nothing to ask
        book.offer_phase(board(state(turn=10, active="1-A", you="1-A"), "2-B", 20), {"1-A": Stayer()})
        self.assertEqual(asked, ["2-B"])
        self.assertTrue(book.has_deal("1-A", "2-B", 10))

    def test_simplebot_leaves_openly(self):
        self.assertTrue(SimpleBot().leave_deal({}))

    def test_betraying_a_runaway_partner(self):
        book = self.gang(state(turn=5))
        st = board(state(turn=6, active="1-A", you="1-A"), "2-B", 20)
        book.observe(st)
        decision = attack("1-A")
        msgs = book.check_attack("1-A", decision, {"7": 1})   # A hits B
        self.assertEqual(msgs[0]["event"], "break")
        self.assertIn("BETRAYS", msgs[0]["text"])
        self.assertTrue(msgs[0]["deal"]["broke_runaway"])
        self.assertEqual(book.grudges, {"2-B": {"1-A"}})                     # B swears revenge
        self.assertAlmostEqual(book.trust["2-B"]["1-A"], 1.0 - deals.VICTIM_TRUST_LOSS)
        self.assertAlmostEqual(book.trust["3-C"]["1-A"], 1.0)                # the table understands

    def test_ordinary_betrayal_unchanged(self):
        book = self.gang(state(turn=5))
        book.observe(state(turn=6))
        msgs = book.check_attack("1-A", attack("1-A"), {"7": 1})
        self.assertNotIn("BETRAYS", msgs[0]["text"])
        self.assertAlmostEqual(book.trust["3-C"]["1-A"], 1.0 - deals.OTHERS_TRUST_LOSS)

    def test_boy_inputs_and_reward(self):
        from showdown.boys import features
        from showdown.boys.brain import Step
        from showdown.boys.reward import BROKE_A_DEAL
        from showdown.bots.boy_bot import BoyBot
        book = self.gang(state(turn=5))
        st = board(state(turn=6, active="1-A", you="1-A"), "2-B", 20)
        decision = attack("1-A")
        decision["state"] = st
        for d in decision["defenders"]:
            d["is_player"] = True
        decision["deals"] = book.view_for("1-A", st)
        ctx = features.attack_context(decision)
        opts, targets = features.attack_options(decision["attackers"][0], decision, ctx)
        at_b = opts[targets.index(1)]
        self.assertEqual(at_b.get("attack_breaks_deal"), 1.0)
        self.assertEqual(at_b.get("attack_runaway_partner"), 1.0)
        # Leaving: [stay, leave], SimpleBot's hint on leave.
        stay, leave = features.leave_options({"state": st, "partner": "2-B", "deal": book.deals[0].to_dict(),
                                              "deals": decision["deals"]})
        self.assertEqual(leave["simple_prior"], 1.0)
        self.assertEqual(stay["simple_prior"], 0.0)
        self.assertGreater(leave["leave_partner_lead"], 0.0)
        # Turning on a runaway partner costs no BROKE_A_DEAL; an ordinary betrayal does.
        boy = BoyBot("runaway-test", learn=False)
        step = Step("attack", [{"attack_breaks_deal": 1.0}], [1.0], picked=0)
        boy.steps.append(step)
        boy.deal_broken({"id": 1, "broken_how": "attack", "broke_runaway": True}, "1-A", "1-A")
        self.assertEqual(step.deal_bonus, 0.0)
        boy.deal_broken({"id": 1, "broken_how": "attack"}, "1-A", "1-A")
        self.assertAlmostEqual(step.deal_bonus, BROKE_A_DEAL)

    def test_the_viewer_shows_it(self):
        book = self.gang(state(turn=5))
        book.last_offer_turn = 5
        msgs = book.offer_phase(board(state(turn=6, active="1-A", you="1-A"), "2-B", 20), {"1-A": Leaver()})
        builder = TimelineBuilder()
        kinds = [e["kind"] for m in msgs for e in builder.feed(m)]
        self.assertIn("deal_end", kinds)


class RunawayBetrayalNudgeTest(unittest.TestCase):
    def test_nudge_puts_a_runaway_partner_where_a_fresh_boy_starts(self):
        import importlib.util
        from pathlib import Path
        spec = importlib.util.spec_from_file_location(
            "nudge", Path(__file__).resolve().parent.parent / "scripts" / "fair_start_runaway_betrayal.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        brain = {"weights": {"attack": {"attack_breaks_deal": -14.1}, "target": {"hurt_partner": -9.45}}}
        changes = mod.nudge(brain)
        self.assertAlmostEqual(brain["weights"]["attack"]["attack_runaway_partner"], 14.1)
        self.assertAlmostEqual(brain["weights"]["target"]["hurt_runaway_partner"], 7.45)
        self.assertEqual(brain["weights"]["attack"]["attack_breaks_deal"], -14.1)   # the general dislike stays
        self.assertEqual(len(changes), 2)
        self.assertEqual(mod.nudge(brain), [])   # a second run changes nothing
