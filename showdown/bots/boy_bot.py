"""BoyBot: a bot that learns. One of "The Boys".

Each Boy has a name and a brain (showdown/boys/brain.py) saved in
boys/<name>.json. For every decision it:

  1. turns each option into features (showdown/boys/features.py),
  2. asks the brain to pick one (likely the best-scoring, sometimes another),
  3. remembers the choice.

When the game ends, it works out a reward (showdown/boys/reward.py) and the
brain learns from every remembered choice. Then the brain is saved, so the
next game starts a little smarter.

So far a Boy decides mulligans, what to play (or pass), the target of the
play it chose (when there is one target), and attacks. Blocks and other
choices are still Forge's AI, like for the other bots.

Use it with:  python -m showdown.run_game --bots boy:Kaiba simple simple simple
Train it with: python -m showdown.batch --bots boy:Kaiba simple simple simple --games 20
"""

from __future__ import annotations

import bisect
import os
import random

from showdown.bots.base import Bot, Decision, wants_to_give
from showdown.bots.simple_bot import own_graveyard_pick
from showdown.boys import block, modes, critic, discard, explain, features, may, order, profile, sacrifice, scry, threat
from showdown.boys.brain import Step
from showdown.boys.reward import (BROKE_A_DEAL, DAMAGE_TAKEN, GOOD_ANSWER, GOOD_ANSWER_MIN, OFFER_DECLINED, OFFER_MADE, PARTNER_BROKE_MY_DEAL, TWO_V_TWO_HIT,
                                  attack_bonus, creature_value, damage_weight, game_reward,
                                  gang_with_leader_cost, mulligan_bonus, turn_bonus)
from showdown.boys.storage import load_brain, save_brain

HAND_LIMIT = 7  # maximum hand size at the end of your turn
DEAL_KINDS = {"offer_whether", "offer_type", "offer", "answer", "leave"}
HINT = "simple_prior"  # SimpleBot's pick, as an input (hidden now and then while training: hint_dropout)
# SHOWDOWN_NO_HINT=1: never show the Boys SimpleBot's pick (replays: how they play on their own).
NO_HINT = os.environ.get("SHOWDOWN_NO_HINT") == "1"
FORGE_HINT = "forge_suggested"  # Forge's AI's pick, as an input (hidden now and then: forge_hint_dropout)
# SHOWDOWN_NO_FORGE_HINT=1: never show the Boys Forge's pick either.
NO_FORGE_HINT = os.environ.get("SHOWDOWN_NO_FORGE_HINT") == "1"
MULTI_TARGET = "multi_target"  # forge_hint_dropout key for "pick several targets" (handover step 2)
SACRIFICE = "sacrifice"  # forge_hint_dropout key for "which creature to sacrifice" (handover step 4, costs)
SCRY = "scry"  # forge_hint_dropout key for "keep on top or bottom" (handover step 5, scry first)
DISCARD = "discard"  # forge_hint_dropout key for "which card from my hand to discard" (handover step 4)
MAY = "may"  # forge_hint_dropout key for "you may ..." optional triggers (handover step 5)
ORDER = "order"  # forge_hint_dropout key for "which of my triggers resolves first" (handover step 5)
BLOCK = "block"  # forge_hint_dropout key for "which creature blocks which attacker" (handover step 3)
DAMAGE = "damage"  # decision kind: which blockers my attacker kills (uses the "block" switch)
MAX_BLOCKERS_PER_ATTACKER = 3  # double and triple blocks; more is almost never worth it


LOOP_GUARD = 40  # the same ability more often than this in one turn: pass (choose_play)
NO_CHANGE_START = 8  # uses in a row that changed nothing before "repeat_no_change" shows (Adam)


def table_fingerprint(state: dict) -> str:
    """What's on the table, compactly: life, cards in each zone, and each
    permanent's tapped state, size, counters and what it's attached to.
    Two equal fingerprints = the last action changed nothing anyone can see."""
    rows = []
    for p in state.get("players", []):
        perms = sorted((str(c.get("id")), bool(c.get("tapped")), c.get("power"), c.get("toughness"),
                        str(c.get("counters", "")), str(c.get("attached_to", c.get("attached", ""))))
                       for c in p.get("battlefield", []))
        rows.append((p.get("name"), p.get("life"), p.get("hand_size", len(p.get("hand", []))),
                     p.get("library_size"), len(p.get("graveyard", [])), len(p.get("exile", [])), perms))
    return repr((rows, state.get("stack_size", 0)))


def activation_key(option: dict) -> tuple | None:
    """Which ability an option activates (None for spells and lands)."""
    if option.get("is_land") or option.get("is_spell"):
        return None
    return option.get("card", {}).get("id"), option.get("description", "")


def play_labels(options: list[dict]) -> list[str]:
    """Names for the play options (and "pass" last), for the Reasons tab."""
    out = []
    for o in options:
        name = o.get("card", {}).get("name", "?")
        out.append(name if o.get("is_land") or o.get("is_spell") else f"{name} (ability)")
    return out + ["pass"]


def short(text: str, n: int = 40) -> str:
    text = " ".join(str(text).replace("CARDNAME", "it").split()).rstrip(".")
    return text if len(text) <= n else text[:n - 1] + "…"


def _with_leader_cost(state: dict, partner: str | None, deals: dict | None = None) -> float:
    """Reward cost of a gang-up with ``partner``: something only if they lead the
    table (not me), more the further ahead (reward.py, "Teaming up with the leader").

    Free when the other two players already teamed up: then the leader and I are
    the two left out, and answering with our own gang-up makes it a 2v2 (Adam
    likes that, 2026-12-28). But not when the leader is a runaway (1.5x the next
    threat): then the right play is to join the other two against them (1v3)."""
    top, lead = threat.table_lead(state)
    me = state.get("you")
    if partner is None or partner != top or top == me:
        return 0.0
    others = {p["name"] for p in state.get("players", []) if not p.get("lost")} - {me, partner}
    if len(others) == 2 and features.runaway_leader(state) != top and any(set(g.get("members", [])) == others for g in (deals or {}).get("gangs", [])):
        return 0.0
    return gang_with_leader_cost(lead)


class BoyBot(Bot):
    def __init__(self, boy_name: str, learn: bool = True, explore: bool = True,
                 seed: int | None = None) -> None:
        self.name = f"boy:{boy_name}"
        self.brain = load_brain(boy_name)
        self.look_ahead = self.brain.look_ahead   # Forge's look-ahead for this seat (brain.py)
        self.learn = learn
        self.explore = explore
        self.rng = random.Random(seed)
        self.steps: list[Step] = []          # every choice made this game
        self.reasons: list[dict] = []        # why, for the viewer's Reasons tab (explain.py); taken by pop_reasons()
        self.last_state: dict | None = None  # the table as we last saw it
        self.search_picks: dict = {}         # earlier picks of the search going on now (choose_card)
        self.result: dict | None = None      # filled in by game_over()
        self.deck_file: str | None = None    # my deck file, set by the game runner (deck profile)
        self.deck: str | None = None         # our commander's name, as first seen (for the critic)
        # What happened on each of our own turns:
        #   {turn: [damage to opponents, knockouts, cards drawn, cards discarded to hand size]}
        self.turn_effects: dict[int, list[float]] = {}
        # For judging each attack on its own (reward.py, "Attacks are judged one creature at a time"):
        self.combat_hits: dict[tuple[int, int, str], int] = {}  # (turn, creature id, opponent) -> damage
        self.knocked_out: dict[int, set[str]] = {}               # turn -> opponents who went out on it
        self.lost: dict[int, dict[int, float]] = {}              # turn -> {my creature id: value} that died
        self.attacked: dict[int, set[int]] = {}                  # turn -> ids of my creatures that attacked
        self.hit_weights: dict[int, dict[str, float]] = {}       # turn -> damage weight per opponent
        self.gang_leader: dict[int, str] = {}                    # turn -> table leader I had a gang-up against
        self.two_v_two: dict[int, set[str]] = {}                 # turn -> the other side of a 2v2 I was in
        # Damage I take (reward.py, "Damage you take"): my own turns so far, and
        # {my own turn: life I lost on other players' turns after it, until my next turn}.
        self.my_turns: list[int] = []
        self.taken: dict[int, int] = {}
        # Good answers (reward.py, "A good answer pays too"): {my own turn: look-ahead
        # gain of the answers I cast on other players' turns after it}.
        self.answers: dict[int, float] = {}
        # Abilities I activated this turn ({(card id, text): times}) and how many
        # of those uses in a row changed nothing on the table (choose_play: the
        # "repeat_no_change" input and the loop guard).
        self.activations: dict[tuple, int] = {}
        self.no_change: dict[tuple, int] = {}
        self.last_activation: tuple | None = None   # (key, table fingerprint when I picked it)
        self.activation_turn = -1
        self.accepted: dict[int, Step] = {}  # deal id -> the "accept" choice that made the deal
        self.offer_steps: list[Step] = []    # the two choices behind the offer we just made
        self.offered: dict[int, Step] = {}   # deal id -> the "which deal" choice of an offer that was accepted

    def _observe(self, state: dict) -> None:
        """Compare the table with last time to see what happened on our turn.

        Life lost and players knocked out between two of our decisions are
        credited to the turn of the earlier decision, if that was our turn.
        So are our own card changes: cards drawn (our library got smaller)
        and cards thrown away to hand size at the end of the turn (we ended
        with more than 7 and the hand shrank before our next decision).
        """
        prev = self.last_state
        self.last_state = state
        for p in state.get("players", []):
            if p["name"] == state.get("you"):
                for turn, cid, target, n in p.get("combat_hits", []):
                    self.combat_hits[(turn, cid, target)] = n  # seen again on later decisions: same entry
        self._observe_damage_taken(prev, state)
        # .get(): during mulligans there is no active player or turn yet.
        if prev is None or prev.get("active_player") != prev.get("you"):
            return
        me = prev["you"]
        before = {p["name"]: p for p in prev["players"]}
        effects = self.turn_effects.setdefault(prev.get("turn", 0), [0, 0, 0, 0])
        leading = threat.i_lead(prev)
        for p in state["players"]:
            old = before.get(p["name"])
            if old is None or old.get("lost"):
                continue
            if p["name"] == me:
                self._observe_cards(old, p, effects, turn_ended=state.get("turn") != prev.get("turn"))
                self._observe_losses(old, p, prev.get("turn", 0))
                continue
            # Damage to a big threat counts more (reward.damage_weight).
            lost = max(0, old.get("life", 0) - p.get("life", 0))
            if lost:
                effects[0] += lost * damage_weight(threat.threat_rank(prev, p["name"]), leading)
            if p.get("lost"):
                effects[1] += 1
                self.knocked_out.setdefault(prev.get("turn", 0), set()).add(p["name"])

    def _observe_damage_taken(self, prev: dict | None, state: dict) -> None:
        """Life I lost on other players' turns, filed under my last own turn.

        I may get no decision at all on another player's turn (nothing to cast),
        so the drop is often first seen at the start of my next turn: anything
        between two looks that isn't inside one of my own turns counts."""
        me, turn = state.get("you"), state.get("turn")
        if state.get("active_player") is None or turn is None:
            return  # mulligans
        same_own_turn = (prev is not None and prev.get("active_player") == me
                         and state["active_player"] == me and prev.get("turn") == turn)
        if prev is not None and self.my_turns and not same_own_turn:
            old = next((p for p in prev.get("players", []) if p["name"] == me), None)
            new = next((p for p in state.get("players", []) if p["name"] == me), None)
            if old is not None and new is not None and "life" in old and "life" in new:
                lost = max(0, old["life"] - new["life"])
                if lost:
                    mine = self.my_turns[-1]
                    self.taken[mine] = self.taken.get(mine, 0) + lost
        if state["active_player"] == me and (not self.my_turns or self.my_turns[-1] != turn):
            self.my_turns.append(turn)

    def _round_of(self, turn: int) -> int | None:
        """The round a choice made on this turn belongs to: my own turn at or before it."""
        i = bisect.bisect_right(self.my_turns, turn)
        return self.my_turns[i - 1] if i else None

    def _damage_taken_after(self, turn: int) -> int:
        """Life lost in the round a choice made on this turn belongs to (my turn and the
        other players' turns after it)."""
        return self.taken.get(self._round_of(turn), 0)

    def _note_answer(self, state: dict, picked: dict) -> None:
        """A play on another player's turn that the look-ahead says clearly helped."""
        gain = picked.get("what_if_gain", 0.0)
        if state.get("active_player") in (None, state.get("you")) or gain < GOOD_ANSWER_MIN:
            return
        mine = self._round_of(state.get("turn", 0))
        if mine is not None:
            self.answers[mine] = self.answers.get(mine, 0.0) + gain

    def _observe_losses(self, old: dict, new: dict, turn: int) -> None:
        """My creatures that died since my last decision (on my own turn)."""
        if "battlefield" not in new:
            return  # the final table may not list cards: nothing to compare
        now = {c.get("id") for c in new["battlefield"]}
        gone_to = {c.get("id") for zone in ("graveyard", "exile") for c in new.get(zone, [])}
        mine = threat.creatures(old)
        for card in mine:
            cid = card.get("id")
            if cid not in now and (cid in gone_to or card.get("token")):  # not just bounced to hand
                copies = [c for c in mine if c.get("name") == card.get("name")]  # identical cards, same worth
                self.lost.setdefault(turn, {})[cid] = creature_value(card, copies)

    @staticmethod
    def _observe_cards(old: dict, new: dict, effects: list[int], turn_ended: bool) -> None:
        if "library_size" in old and "library_size" in new:
            effects[2] += max(0, old["library_size"] - new["library_size"])  # drawn (or searched)
        if turn_ended and "hand_size" in old and "hand_size" in new and old["hand_size"] > HAND_LIMIT:
            # Over the limit at our last decision, fewer cards now: discarded at cleanup.
            discarded = max(0, min(old["hand_size"] - HAND_LIMIT, old["hand_size"] - new["hand_size"]))
            # Cards that are useful in the graveyard (flashback, Bloodghast...) don't count.
            seen = {c.get("id") for c in old.get("graveyard", [])}
            useful = sum(1 for c in new.get("graveyard", [])
                         if c.get("id") not in seen and (c.get("graveyard_use") or c.get("discard_me")))
            effects[3] += max(0, discarded - useful)

    def pop_reasons(self) -> list[dict]:
        """The reasons for the choices made since the last call (one decision can have several picks)."""
        out, self.reasons = self.reasons, []
        return out

    def _pick(self, kind: str, options: list[features.Features], labels: list[str] | None = None,
              hint_kind: str | None = None) -> int:
        if NO_HINT or (self.learn and self.brain.hint_dropout and self.rng.random() < self.brain.hint_dropout):
            # Training without the hint now and then: decide (and learn) from
            # my own inputs, not from what SimpleBot would do.
            options = [{k: v for k, v in o.items() if k != HINT} for o in options]
        # hint_kind: which share of forge_hint_dropout applies ("multi_target"
        # for several targets: same inputs as "target", its own weaning step).
        forge_share = self.brain.forge_hint_dropout.get(hint_kind or kind, 0.0)
        if NO_FORGE_HINT or (self.learn and forge_share and self.rng.random() < forge_share):
            # The same for Forge's AI's pick (targets first: Adam, 2026-12-07).
            options = [{k: v for k, v in o.items() if k != FORGE_HINT} for o in options]
        step = self.brain.choose(kind, options, self.rng, explore=self.explore)
        step.turn = self.last_state.get("turn", 0) if self.last_state else 0
        if self.deck is None and self.last_state:
            self.deck = critic.my_commander(threat.me(self.last_state))
        step.situation = critic.situation(self.last_state, self.deck)
        self.steps.append(step)
        # Deal choices show up in the Politics tab already.
        reason = None if kind in DEAL_KINDS else explain.explain(self.brain, kind, options, step.picked,
                                                                 step.probs, labels)
        if reason is not None:
            self.reasons.append(reason)
        return step.picked

    # --- decisions ---------------------------------------------------------------

    def keep_hand(self, decision: Decision) -> bool:
        self._observe(decision["state"])
        keep = self._pick("mulligan", features.mulligan_options(decision), ["keep", "mulligan"]) == 0  # option 0 = keep
        step = self.steps[-1]
        step.pregame = True
        # The first mulligan is free; each one after it costs a card.
        if not keep and decision.get("mulligans_so_far", 0) > 0:
            step.bonus = mulligan_bonus(1)
        return keep

    def choose_play(self, decision: Decision) -> int | None:
        self._observe(decision["state"])
        options = decision["options"]
        feats = features.play_options(decision)
        turn = decision["state"].get("turn", 0)
        if turn != self.activation_turn:
            self.activations, self.no_change, self.last_activation, self.activation_turn = {}, {}, None, turn
        table = table_fingerprint(decision["state"])
        if self.last_activation is not None:
            # Did my last ability change anything on the table?
            key, before = self.last_activation
            self.no_change[key] = self.no_change.get(key, 0) + 1 if table == before else 0
            self.last_activation = None
        keys = [activation_key(o) for o in options]
        for f, key in zip(feats, keys):
            streak = self.no_change.get(key, 0) if key is not None else 0
            if streak >= NO_CHANGE_START:
                # The same ability used again and again this turn with nothing
                # changing (Nahiri re-equipping Plate Armor to herself for free,
                # 2026-12-12). Repeats that DO change things (a pump that keeps
                # growing a creature) never get this. Learnable (brain.py).
                f["repeat_no_change"] = min(1.0, (streak - NO_CHANGE_START + 1) / 10)
        picked = self._pick("play", feats, play_labels(options))
        if picked < len(options):
            key = keys[picked]
            if key is not None:
                self.activations[key] = self.activations.get(key, 0) + 1
                self.last_activation = (key, table)
                if self.activations[key] > LOOP_GUARD:
                    # Loop guard, not a play rule: an ability used this often in
                    # one turn is a loop that would run the game into the time
                    # limit. Pass instead.
                    return None
            self._note_answer(decision["state"], feats[picked])
        # The extra last option is "pass".
        return None if picked == len(options) else options[picked]["index"]

    def choose_targets(self, decision: Decision) -> list[int] | None:
        self._observe(decision["state"])
        decision["deck_profile"] = self._deck_profile()
        if not decision["candidates"]:
            return None
        if decision.get("max", 1) != 1:
            # Several targets at once: Forge's AI for now, except "up to N cards
            # from your own graveyard", where Forge's AI picks none (see SimpleBot).
            graveyard = own_graveyard_pick(decision)
            if graveyard is not None:
                return graveyard
            # Forge handover step 2 (Adam, 2026-12-11): a Boy whose brain has a
            # "multi_target" share in forge_hint_dropout picks several targets
            # himself, with Forge's picks as a hint. Other Boys (the old Boys,
            # our yardsticks) keep Forge's picks, as before.
            if decision.get("suggested") and MULTI_TARGET not in self.brain.forge_hint_dropout:
                return None
            # "X target creatures" before X is known reaches us with max 0:
            # Forge's AI has picked how many; keep its pick.
            if decision.get("max", 1) <= 0:
                return None
            # Forge's AI picked nobody for "up to N targets" (Wicked Slumber cast
            # at no one while three players had creatures): then I pick them.
            return self._pick_several_targets(decision)
        picked = self._pick("target", features.target_options(decision),
                            [c.get("name", "?") for c in decision["candidates"]])
        return [decision["candidates"][picked]["index"]]

    def _deck_profile(self) -> dict | None:
        """What my deck as a whole wants (boys/profile.py), read once per deck.
        None without a deck file or Forge's card files: then milling.py uses
        what it can see of my cards instead."""
        if not self.deck_file:
            return None
        try:
            p = profile.deck_profile(self.deck_file)
        except (OSError, ValueError):
            return None
        return {"self_mill_value": p["self_mill_value"], "exile_use": p["exile_use"]}

    def _pick_several_targets(self, decision: Decision) -> list[int]:
        """Up to N targets, one at a time: each time another one or "stop".
        "stop" is an input of its own (target_stop), so the Boy can learn when
        one or two targets are enough. Stopping before the first one (no
        targets at all, like Forge's AI) is "target_none": it starts strongly
        disliked (brain.py), since it mostly wastes the spell, but stays
        possible for the rare time it's right (Adam, 2026-12-07)."""
        cands = list(decision["candidates"])
        feats = features.target_options(decision)
        chosen: list[int] = []
        while cands and len(chosen) < decision.get("max", 1):
            # Below the minimum ("two target creatures") there is no "stop" yet.
            can_stop = len(chosen) >= decision.get("min", 0)
            stop = [{"target_stop": 1.0} if chosen else {"target_none": 1.0}] if can_stop else []
            options = feats + stop
            labels = [c.get("name", "?") for c in cands] + (["stop" if chosen else "no targets"] if can_stop else [])
            picked = self._pick("target", options, labels, hint_kind=MULTI_TARGET)
            if picked == len(cands):
                break
            chosen.append(cands.pop(picked)["index"])
            feats.pop(picked)
        return chosen

    def choose_mode(self, decision: Decision) -> list[int] | None:
        """Modes one at a time: each step picks a mode not chosen yet, or "stop"
        (once enough are chosen). Features: boys/modes.py."""
        self._observe(decision["state"])
        if not decision.get("modes"):
            return None
        chosen: list[int] = []
        by_index = {m["index"]: m.get("description", "") for m in decision["modes"]}
        while True:
            feats, picks = modes.mode_options(decision, chosen)
            if not feats:
                break
            labels = [short(by_index.get(i, "stop")) for i in picks]
            pick = picks[self._pick("mode", feats, labels)]
            if pick is None:
                break
            chosen.append(pick)
        return chosen

    def pay_keyword_cost(self, decision: Decision) -> int | None:
        self._observe(decision["state"])
        pay = self._pick("keyword_cost", features.keyword_cost_options(decision), ["skip it", "pay it"]) == 1
        return decision.get("max", 1) if pay else 0

    def choose_sacrifice(self, decision: Decision) -> int | None:
        """Which creature a sacrifice cost gives up (Forge handover step 4,
        sacrifice costs first: Adam, 2026-12-13). Only a Boy whose brain has a
        "sacrifice" share in forge_hint_dropout picks, with Forge's pick as a
        hint; the old Boys (our yardsticks) keep Forge's pick."""
        self._observe(decision["state"])
        cands = decision.get("candidates") or []
        if len(cands) < 2 or SACRIFICE not in self.brain.forge_hint_dropout:
            return None
        picked = self._pick("sacrifice", sacrifice.pick_options(decision), [c.get("name", "?") for c in cands])
        return cands[picked]["index"]

    def choose_scry(self, decision: Decision) -> list[int] | None:
        """Which looked-at cards stay on top (Forge handover step 5, scry
        first: Adam, 2026-12-18). One keep-or-bottom choice per card, with
        Forge's pick as a hint (boys/scry.py). Only a Boy whose brain has a
        "scry" share in forge_hint_dropout decides; the old Boys (our
        yardsticks) keep Forge's pick. Kept cards stay in the order they were."""
        self._observe(decision["state"])
        cands = decision.get("candidates") or []
        if not cands or SCRY not in self.brain.forge_hint_dropout:
            return None
        keep = []
        for card in cands:
            name = card.get("name", "?")
            if self._pick(SCRY, scry.scry_options(card, decision), [f"{name} on top", f"{name} to the bottom"]) == 0:
                keep.append(card["index"])
        return keep

    def choose_discard(self, decision: Decision) -> list[int] | None:
        """Which cards from my hand I discard (Forge handover step 4,
        discards: Adam, 2026-12-21). As many as Forge's AI would discard,
        one at a time, with Forge's pick as a hint (boys/discard.py). Only a
        Boy whose brain has a "discard" share in forge_hint_dropout decides;
        without it (the old Boys, and Prime until it's switched on) Forge
        keeps deciding."""
        self._observe(decision["state"])
        cands = list(decision.get("candidates") or [])
        if not cands or DISCARD not in self.brain.forge_hint_dropout:
            return None
        decision["deck_profile"] = self._deck_profile()
        count = max(decision.get("min", 0), min(len(decision.get("suggested") or []), decision.get("max", len(cands))))
        chosen: list[int] = []
        while cands and len(chosen) < count:
            picked = self._pick(DISCARD, discard.discard_options(cands, decision),
                                [f"discard {c.get('name', '?')}" for c in cands])
            chosen.append(cands.pop(picked)["index"])
        return chosen
    def confirm_trigger(self, decision: Decision) -> bool | None:
        """An optional ("you may ...") trigger of mine: yes or no (Forge
        handover step 5, "may" choices: Adam, 2026-12-21), with Forge's
        answer as a hint (boys/may.py). A gift I owe always comes first.
        Only a Boy whose brain has a "may" share in forge_hint_dropout
        decides; without it Forge keeps deciding."""
        gift = wants_to_give(decision)
        if gift is not None:
            return gift
        self._observe(decision["state"])
        if MAY not in self.brain.forge_hint_dropout:
            return None
        name = (decision.get("source") or {}).get("name", "?")
        return self._pick(MAY, may.may_options(decision), [f"use {name}", f"skip {name}"]) == 0
    def order_triggers(self, decision: Decision) -> list[int] | None:
        """Several of my abilities trigger at once: in which order (Forge
        handover step 5, trigger order: Adam, 2026-12-21)? I pick the one to
        resolve next, one at a time, with Forge's order as a hint
        (boys/order.py); the stack order is the reverse. Only a Boy whose
        brain has an "order" share in forge_hint_dropout decides; without it
        Forge keeps deciding."""
        self._observe(decision["state"])
        cands = list(decision.get("candidates") or [])
        if len(cands) < 2 or ORDER not in self.brain.forge_hint_dropout:
            return None
        resolve: list[int] = []
        while len(cands) > 1:
            forge_next = cands[-1]["index"]  # Forge's last on the stack resolves first
            picked = self._pick(ORDER, order.order_options(cands, decision, forge_next),
                                [f"{c.get('name', '?')} first" for c in cands])
            resolve.append(cands.pop(picked)["index"])
        resolve.append(cands[0]["index"])
        return list(reversed(resolve))
    def declare_blockers(self, decision: Decision) -> dict[str, int] | None:
        """My blocks (Forge handover step 3, blocking: Adam, 2026-12-21).
        Attackers biggest first; for each, "no block" or one free creature of
        mine. Then, for each blocked attacker, more blockers one at a time
        (double blocks; menace needs two) until "that's enough". Forge's
        blocks are the hint (boys/block.py). Only a Boy whose brain has a
        "block" share in forge_hint_dropout decides; without it Forge keeps
        its blocks. Returns {"<blocker id>": attacker id}."""
        self._observe(decision["state"])
        attackers = sorted(decision.get("attackers") or [], key=lambda a: -a.get("power", 0))
        if not attackers or BLOCK not in self.brain.forge_hint_dropout:
            return None
        blockers = {b["id"]: b for b in decision.get("blockers") or []}
        table = block._on_table(decision["state"])
        used: set[int] = set()
        groups: dict[int, list[dict]] = {}
        unblocked = 0
        later = sum(max(a.get("power", 0), 0) for a in attackers)

        def free_for(a: dict) -> list[dict]:
            return [blockers[i] for i in a.get("can_block", []) if i in blockers and i not in used]

        for a in attackers:
            power = max(a.get("power", 0), 0)
            later -= power
            free = free_for(a)
            opts = block.block_options(a, free, decision, unblocked + power + later)
            name = a.get("name", "?")
            picked = self._pick(BLOCK, opts, [f"let {name} through"] + [f"block {name} with {b.get('name', '?')}" for b in free])
            if picked == 0:
                unblocked += power
            else:
                b = free[picked - 1]
                used.add(b["id"])
                groups[a["id"]] = [b]
        # Second pass: double (or bigger) blocks on the attackers I blocked.
        for a in attackers:
            group = groups.get(a["id"])
            if not group:
                continue
            menace = "menace" in block._kw(a, table)
            name = a.get("name", "?")
            while len(group) < MAX_BLOCKERS_PER_ATTACKER:
                free = free_for(a)
                if not free and not (menace and len(group) == 1):
                    break
                enough = "take back the block on" if menace and len(group) == 1 else "enough blockers on"
                picked = self._pick(BLOCK, block.extra_options(a, group, free, decision, menace),
                                    [f"{enough} {name}"] + [f"also block {name} with {b.get('name', '?')}" for b in free])
                if picked == 0:
                    break
                b = free[picked - 1]
                used.add(b["id"])
                group.append(b)
            if menace and len(group) == 1:
                used.discard(group[0]["id"])  # one blocker can't block a menace creature
                del groups[a["id"]]
        return {str(b["id"]): aid for aid, group in groups.items() for b in group}

    def assign_damage(self, decision: Decision) -> list[int] | None:
        """My attacker is blocked by several creatures: which ones does its
        damage kill, in order (blocking handover, Adam 2026-12-21)? Forge's
        split is the hint (boys/block.py). Same "block" switch as blocking."""
        self._observe(decision["state"])
        cands = list(decision.get("candidates") or [])
        if len(cands) < 2 or BLOCK not in self.brain.forge_hint_dropout:
            return None
        left = decision.get("damage", 0)
        kill: list[int] = []
        while True:
            can = [c for c in cands if 0 < c.get("lethal", 0) <= left]
            if not can:
                break
            picked = self._pick(DAMAGE, block.damage_options(can, decision, left),
                                ["that's all"] + [f"kill {c.get('name', '?')}" for c in can])
            if picked == 0:
                break
            c = can[picked - 1]
            kill.append(c["id"])
            left -= c["lethal"]
            cands.remove(c)
        return kill

    def choose_card(self, decision: Decision) -> int | None:
        self._observe(decision["state"])
        if not decision["candidates"]:
            return None
        picked = self._pick("pick_card", features.pick_options(decision, self._picked_before(decision)),
                            [c.get("name", "?") for c in decision["candidates"]])
        card = decision["candidates"][picked]
        key = self._search_key(decision)
        if self.search_picks.get("key") != key:
            self.search_picks = {"key": key, "cards": []}
        self.search_picks["cards"].append(card)
        return card["index"]

    @staticmethod
    def _search_key(decision: Decision) -> tuple:
        """One search = the same card searching, in the same turn and phase."""
        state = decision["state"]
        return ((decision.get("source") or {}).get("id"), state.get("turn"), state.get("phase"))

    def _picked_before(self, decision: Decision) -> list[dict]:
        """Cards picked earlier by this same search that are still on their
        way (not yet on my battlefield or in my hand, and not offered again):
        Cultivate's first land while I pick the second one."""
        if self.search_picks.get("key") != self._search_key(decision):
            return []
        me = threat.me(decision["state"])
        here = {c.get("id") for c in me.get("battlefield", []) + me.get("hand", [])}
        here |= {c.get("id") for c in decision["candidates"]}
        return [c for c in self.search_picks["cards"] if c.get("id") not in here]

    def declare_attackers(self, decision: Decision) -> dict[str, int]:
        self._observe(decision["state"])
        ctx = features.attack_context(decision)
        attacks: dict[str, int] = {}
        for attacker in decision["attackers"]:
            option_features, targets = features.attack_options(attacker, decision, ctx)
            names = {d["index"]: d.get("name", "?") for d in decision.get("defenders", [])}
            labels = [f"{attacker.get('name', '?')} stays home" if t is None else
                      f"{attacker.get('name', '?')} at {names.get(t, '?')}" for t in targets]
            target = targets[self._pick("attack", option_features, labels)]
            step = self.steps[-1]
            step.attacker = attacker["id"]  # this choice is judged by this creature alone (game_over)
            if target is not None:
                attacks[str(attacker["id"])] = target
                self.attacked.setdefault(step.turn, set()).add(attacker["id"])
                ctx["tax_left"] -= features.attack_tax(attacker, target)  # mana left for the next ones
        state = decision["state"]
        leading = threat.i_lead(state)
        self.hit_weights[state.get("turn", 0)] = {
            p["name"]: damage_weight(threat.threat_rank(state, p["name"]), leading)
            for p in state.get("players", []) if p["name"] != state.get("you") and not p.get("lost")}
        top, _ = threat.table_lead(state)
        if top is not None and top != state.get("you") and top in decision.get("deals", {}).get("gang_targets", []):
            self.gang_leader[state.get("turn", 0)] = top  # hits on them pay a bit extra (reward.GANG_HIT_LEADER)
        deals = decision.get("deals", {})
        if deals.get("enemy_side"):  # in a 2v2: hits on the other side pay a bit extra (reward.TWO_V_TWO_HIT)
            self.two_v_two[state.get("turn", 0)] = set(deals["enemy_side"]) | set(deals.get("gang_targets", []))
        return attacks

    # --- deals -------------------------------------------------------------------------

    def offer_deal(self, view: Decision) -> dict | None:
        # Three steps: "offer anything this turn?", then "which kind of deal?"
        # (gang-up, removal, gift...), then "which one exactly?".
        self.offer_steps = []
        if self._pick("offer_whether", features.offer_whether_options(view)) == 0:
            return None
        whether = self.steps[-1]
        feats, offers = features.offer_options(view)
        if not offers:
            return None  # we already have deals with everyone
        types = list(dict.fromkeys(o["type"] for o in offers))  # each kind once, in order
        kind = types[self._pick("offer_type", features.offer_type_options(view, types))]
        which_kind = self.steps[-1]
        mine = [i for i, o in enumerate(offers) if o["type"] == kind]
        offer = offers[mine[self._pick("offer", [feats[i] for i in mine])]]
        whether.deal_bonus += OFFER_MADE  # asking isn't free (reward.py, "Politics")
        if offer["type"] == "gang_up":
            self.steps[-1].deal_bonus += _with_leader_cost(view["state"], offer["to"], view.get("deals"))
        self.offer_steps = [whether, which_kind, self.steps[-1]]
        return offer

    def offer_answered(self, deal: dict, accepted: bool) -> None:
        """A "no" costs both offer choices a little more (reward.py, "Politics")."""
        if not accepted:
            for step in self.offer_steps:
                step.deal_bonus += OFFER_DECLINED
        elif self.offer_steps and "id" in deal:
            self.offered[deal["id"]] = self.offer_steps[-1]  # remembered in case we don't pay a favour
        self.offer_steps = []

    def answer_deal(self, view: Decision) -> bool:
        accept = self._pick("answer", features.answer_options(view)) == 0  # option 0 = accept
        if accept and view["offer"].get("kind") == "gang_up":
            self.steps[-1].deal_bonus += _with_leader_cost(view["state"], view["offer"].get("a"), view.get("deals"))
        if accept and "id" in view.get("offer", {}):
            self.accepted[view["offer"]["id"]] = self.steps[-1]  # remembered for deal_broken
        return accept

    def leave_deal(self, view: Decision) -> bool:
        """Our gang-up partner ran far ahead: leave openly? [stay, leave] (features.leave_options)."""
        return self._pick("leave", features.leave_options(view)) == 1

    def deal_broken(self, deal: dict, breaker: str, player: str) -> None:
        """Politics penalties (see "Politics" in showdown/boys/reward.py)."""
        if breaker == player and deal.get("broke_runaway"):
            # We turned on a partner who had run far ahead of the table: a
            # betrayal in the game (they swear revenge), but no extra cost here
            # (Adam, 2026-12-28: a believable way out, not a crime).
            return
        if breaker == player and deal.get("broken_how") == "unpaid" and deal.get("id") in self.offered:
            # We promised a favour and never paid: the offer that made the deal pays.
            self.offered.pop(deal["id"]).deal_bonus += BROKE_A_DEAL
        elif breaker == player and deal.get("broken_how") == "new_deal":
            # We broke it by agreeing to a deal that went against it: the
            # offer or answer we just made pays.
            for step in reversed(self.steps):
                if step.kind in ("offer", "answer"):  # (the "offer_type" step before it isn't charged)
                    step.deal_bonus += BROKE_A_DEAL
                    break
        elif breaker == player and deal.get("broken_how") == "harm":
            # We broke it by aiming removal (or other harm) at our partner, or
            # with a board wipe that cost them more than our target: the
            # choice that did it pays.
            for step in reversed(self.steps):
                picked = step.options[step.picked]
                if (step.kind == "target" and picked.get("hurt_partner")) or \
                        (step.kind == "play" and picked.get("wipe_breaks_deal")):
                    step.deal_bonus += BROKE_A_DEAL
                    break
        elif breaker == player:
            # We broke it, with the attack we just chose: our latest attack
            # choice that went at a deal partner.
            for step in reversed(self.steps):
                if step.kind == "attack" and step.options[step.picked].get("attack_breaks_deal"):
                    step.deal_bonus += BROKE_A_DEAL
                    break
        elif deal.get("id") in self.accepted:
            # We accepted this deal and the partner broke it: that "yes" was a mistake.
            self.accepted.pop(deal["id"]).deal_bonus += PARTNER_BROKE_MY_DEAL

    # --- after the game -------------------------------------------------------------

    def _attack_bonus(self, step: Step) -> float:
        """One attack choice: what that creature dealt, who it finished, and whether it died."""
        if step.attacker not in self.attacked.get(step.turn, set()):
            return 0.0  # stayed home: nothing gained, nothing lost
        weights = self.hit_weights.get(step.turn, {})
        damage, hit, leader_damage, team_damage = 0.0, set(), 0.0, 0
        foes = self.two_v_two.get(step.turn, set())
        for (turn, cid, target), n in self.combat_hits.items():
            if turn == step.turn and cid == step.attacker:
                damage += n * weights.get(target, 1.0)
                hit.add(target)
                if target == self.gang_leader.get(turn):
                    leader_damage += n
                elif target in foes:  # (a hit on the leader already earns GANG_HIT_LEADER: no double bonus)
                    team_damage += n
        knockouts = len(hit & self.knocked_out.get(step.turn, set()))
        return (attack_bonus(damage, knockouts, self.lost.get(step.turn, {}).get(step.attacker, 0.0), leader_damage)
                + TWO_V_TWO_HIT * team_damage)

    def game_over(self, result: dict, player: str) -> None:
        players = result.get("players", [])
        opponents = [p for p in players if p["name"] != player]
        won = result.get("winner") == player
        if won:
            outlived = len(opponents)
        else:
            # Opponents already out the last time we saw the table, while we were alive.
            seen = self.last_state["players"] if self.last_state else []
            outlived = sum(1 for p in seen if p["name"] != player and p.get("lost"))
        reward = game_reward(won, outlived, len(opponents))

        # Damage dealt between our last decision and the end of the game counts too.
        if self.last_state is not None:
            final = {"players": players, "you": player}
            self._observe({**self.last_state, **final})
        for step in self.steps:
            if step.pregame:
                continue  # mulligans got their bonus when they were made
            if step.attacker is not None:
                step.bonus = self._attack_bonus(step) + step.deal_bonus
                continue
            damage, knockouts, drawn, discarded = self.turn_effects.get(step.turn, (0, 0, 0, 0))
            # Creatures that died on my turn without attacking (my own wipe, a sacrifice...).
            attacked = self.attacked.get(step.turn, set())
            lost = sum(v for cid, v in self.lost.get(step.turn, {}).items() if cid not in attacked)
            step.bonus = (turn_bonus(damage, knockouts, drawn, discarded, lost)
                          + DAMAGE_TAKEN * self._damage_taken_after(step.turn)
                          + GOOD_ANSWER * self.answers.get(self._round_of(step.turn), 0.0)
                          + step.deal_bonus)
        damage = sum(e[0] for e in self.turn_effects.values())
        knockouts = sum(e[1] for e in self.turn_effects.values())

        advantage = None
        if self.learn and self.steps:
            advantage = self.brain.learn(self.steps, reward)
            save_brain(self.brain)
        self.result = {"won": won, "outlived": outlived, "reward": reward,
                       "advantage": advantage, "choices": len(self.steps),
                       "damage": round(damage, 2), "knockouts": knockouts,
                       "damage_taken": sum(self.taken.values()),
                       "good_answers": round(sum(self.answers.values()), 2),
                       "drawn": sum(e[2] for e in self.turn_effects.values()),
                       "discarded": sum(e[3] for e in self.turn_effects.values())}
        self.steps = []
        self.deck = None
        self.search_picks = {}
        self.accepted = {}
        self.offer_steps = []
        self.offered = {}
        self.combat_hits, self.knocked_out, self.lost, self.attacked, self.hit_weights = {}, {}, {}, {}, {}
        self.gang_leader = {}
        self.two_v_two = {}
        self.my_turns, self.taken, self.answers = [], {}, {}
        self.activations, self.no_change, self.last_activation, self.activation_turn = {}, {}, None, -1
