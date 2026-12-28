"""A Boy's brain: weights, scoring, and learning from rewards.

How a choice is made
--------------------
Each option has features (see features.py). Its *score* is

    score = sum(weight[name] * value for name, value in features.items())

Scores become probabilities with the *softmax* function: e^score, divided by
the total over all options. A higher score means more likely, but never
certain, so the Boy keeps trying other things now and then. That is called
*exploration*, and without it a bot can never discover a better move.

How it learns (the REINFORCE algorithm)
---------------------------------------
During a game the brain remembers every choice: the options' features, their
probabilities, which one it picked, and the situation it was in. After the game
it gets a reward (reward.py) and compares it with what its *critic* expected
from that situation (critic.py):

    advantage = reward - expected reward

For every remembered choice, each weight is nudged by

    learning_rate * advantage * (feature of the picked option - average feature)

Choices also get a bonus for damage and knockouts in their own turn
(reward.py), so a good attack is rewarded right away.

So after a better-than-usual game, whatever the picked options had more of
than the alternatives gets a bit more weight, and after a worse game a bit
less. Over many games the good habits win out. This is the simplest form of
"policy gradient" reinforcement learning, written out by hand so you can read
every step. No numpy or PyTorch needed.

Several games can run at once (batch.py), so all changes go through a lock.
"""

from __future__ import annotations

import math
import random
import threading
from dataclasses import dataclass, field

from showdown.boys import cards, critic

Features = dict[str, float]

# Starting opinions about single features, used until a brain has learned its
# own weight for them. Everything else starts at 0.
#   * simple_prior / forge_suggested: a new Boy trusts SimpleBot's choice (and
#     Forge's suggested target), so its first games look like SimpleBot with
#     some random variation.
#   * attack_breaks_deal: a new Boy mostly keeps its word, but can learn when
#     betrayal pays. attack_grudge / attack_revenge: and it starts out wanting
#     revenge (attack_revenge only until it has set the breaker back once).
#   * attack_zero_power: attacking with a 0-power creature starts very unlikely
#     (about 1 in 20 against staying home), but stays possible: with a combat
#     trick in hand it can be right, and a Boy can learn that.
DEFAULT_WEIGHTS = {"simple_prior": 2.0, "attack_zero_power": -3.0, "forge_suggested": 2.0,
                   "attack_breaks_deal": -1.0, "attack_grudge": 1.0,
                   "mulligan_deeper": -2.0, "hurt_damage_dealer": 2.0,
                   # Removal, damage, -X/-X on your OWN permanent starts strongly
                   # disliked (still learnable: sometimes it pays). Moving your own
                   # creature (blink, bounce) is a separate feature, "move_mine".
                   "hurt_mine": -2.0,
                   # "Up to N targets" and picking none at all mostly wastes the
                   # spell: starts strongly disliked, learnable (boy_bot.py).
                   "target_none": -4.0,
                   # Playing a bounce land as your only land wastes the land drop.
                   "land_bounces_itself": -3.0,
                   # A mild starting liking for casting the commander, which is
                   # always available. Not a rule: training moves it up or down.
                   "cast_commander": 1.0,
                   # Same idea: attacking sets off "whenever ... attacks" abilities.
                   "attack_triggers": 1.0,
                   # And equipping before combat, when a creature can attack this turn.
                   "attach_attacker_ready": 2.0,
                   # but not moving gear that already sits on a ready attacker.
                   "attach_already_on_attacker": -2.0,
                   # Deals (see "Politics" in reward.py). Starting dislikes, all learnable:
                   # offering while nobody has creatures to fight with,
                   "offer_quiet_table": -2.0,
                   # a gang-up neither partner can act on yet (to offer, or to accept),
                   "gang_pointless": -3.0, "accept_gang_pointless": -3.0,
                   # and accepting from someone who broke deals this game
                   # (1 - trust: a broken deal with you makes this 0.5 -> -2.0).
                   "accept_low_trust": -4.0,
                   # The other way around: ganging up on a player far ahead of
                   # everyone (big board or big life lead, see features.runaway_leader)
                   # starts out liked, to offer and to accept.
                   "offer_vs_runaway_leader": 1.0,
                   # Smarter casting (2026-11-16): let X spells grow, save fight
                   # spells for fights, hold a creature whose ETB has nothing to hit.
                   "x_grows_later": -0.8, "x_before_land_drop": -1.0, "x_board_needs_it": 1.0,
                   "x_while_other_plays": -0.4, "x_small": -0.8, "x_before_my_main": -1.0, "combat_spell_outside_combat": -0.8,
                   "combat_spell_in_combat": 0.6, "etb_no_target": -1.2,
                   # A spell that would do nothing right now (cast_value.py, Adam
                   # 2026-12-12): starts disliked, but cast triggers on my board
                   # (Wizards that burn, prowess) can still make it worth it.
                   "spell_hits_nothing": -2.0, "cast_triggers_mine": 1.0,
                   # Adam's replay notes, 2026-12-16 (all learnable): an ability the
                   # look-ahead says changes nothing, a target that already has what
                   # the effect gives (suspected, the keyword), and cards with a land
                   # on the back face (count them as lands when I'm short).
                   "ability_no_impact": -1.5, "target_already_has": -2.0,
                   "keep_good_lands_with_back": 1.5, "pick_land_back_when_short": 1.5,
                   # Adam 2026-12-18: the look-ahead counts a draw (1.0) or a
                   # scry/surveil (0.5) as a small plus (features.card_quality).
                   "what_if_card_quality": 0.4,
                   # Scry (boys/scry.py, handover step 5): lands are gold when I'm
                   # short, dead weight when flooded; spells I can cast soon stay.
                   "scry_land_when_short": 2.0, "scry_land_none_in_hand": 1.0, "scry_land_flooded": -1.5,
                   "scry_land_new_color": 1.0, "scry_spell_castable": 1.0, "scry_spell_expensive": -1.0,
                   # Discard (boys/discard.py, handover step 4): the mirror of scry.
                   # Keep lands when short and spells I can cast soon; throw away
                   # extra lands when flooded and spells I can't pay for yet.
                   "discard_land_when_short": -2.0, "discard_land_flooded": 1.5, "discard_land_new_color": -1.0,
                   "discard_spell_castable": -1.0, "discard_spell_expensive": 1.0, "discard_commander": -3.0,
                   # Reanimator-style decks (Adam, 2026-12-21): a wanted card in the graveyard
                   # is fuel, even my commander. Learnable; no such deck yet.
                   "discard_graveyard_wanted": 1.0, "discard_commander_graveyard_deck": 2.0,
                   # "You may ..." (boys/may.py, handover step 5): free help is a yes;
                   # a price or losing life makes me think; swap life when behind.
                   "may_yes": 0.5, "may_has_cost": -1.0, "may_draw": 0.5, "may_lose_life": -0.5,
                   "may_life_swap_gain": 3.0,
                   # Trigger order (boys/order.py, handover step 5): make things first,
                   # then count or pump them.
                   "order_makes_things": 1.0, "order_counts_things": -1.0, "order_pumps_all": -1.0,
                   # Blocking (boys/block.py, handover step 3): good trades are good,
                   # chump only when the damage hurts, never let lethal through.
                   "block_kills_attacker": 1.5, "block_blocker_dies": -1.5, "block_chump": -1.0,
                   "block_free": 0.5, "block_blocker_value": -1.0, "block_blocker_commander": -2.0,
                   "block_attacker_commander": 0.5, "block_saves": 2.0, "block_none_lethal": -4.0,
                   # Double blocks: only when together they kill it (or menace needs two).
                   "block_extra": -1.0, "block_extra_kills": 2.0, "block_extra_menace": 1.5,
                   # My attacker's damage vs several blockers: kill the most valuable
                   # and dangerous ones I can afford; stopping early wastes damage.
                   "dmg_kill": 1.0, "dmg_kill_value": 1.0, "dmg_kill_power": 0.5,
                   "dmg_kill_commander": 1.5, "dmg_kill_cost": -0.5, "dmg_stop_trample": 1.0,
                   # Sacrifice as a cost (sacrifice.py, Adam 2026-12-13): a play that
                   # costs a creature starts a little disliked, a lot if only my
                   # commander could pay, less for a token or a creature about to die.
                   # Using an ability again while my first use still waits on the
                   # stack, and giving away a "hurts me at my upkeep" permanent long
                   # before my upkeep, start disliked too. All learnable.
                   "sac_cost": -0.5, "sac_cost_commander": -4.0, "sac_cost_card": -2.0,
                   "sac_cost_token": 0.3, "sac_cost_doomed": 1.0,
                   "same_ability_on_stack": -3.0, "dump_drawback_early": -1.5,
                   # Which creature to sacrifice: keep the commander and real cards,
                   # give up tokens, creatures that come back, and ones about to die.
                   "sac_pick_commander": -3.0, "sac_pick_token": 1.0, "sac_pick_card": -1.5,
                   "sac_pick_power": -0.5, "sac_pick_doomed": 2.0, "sac_pick_comes_back": 1.0,
                   "sac_pick_stolen": 1.0, "sac_pick_hurts_me": 2.0,
                   # What a bounce really takes away (bounce.py, Adam 2026-12-13):
                   # a token gone for good, counters, auras, commander tax.
                   "bounce_value": 1.0,
                   # Mana this turn and next (mana.py, 2026-11-16).
                   "taps_out_holding_instant": -0.4, "taps_out_holding_counter": -0.4,
                   "taps_out_holding_counter_ahead": -2.0, "enemy_spell_only_mine": -3.0,
                   "pass_keeping_instant_mana": 0.3,
                   # Passing my main phase with nothing to hold mana for (mana.py,
                   # Adam 2026-12-28): its own learnable number, so a smart hold
                   # and an empty pass no longer share the credit.
                   "pass_with_nothing_to_hold": -1.5,
                   # Passing my second main phase with more than 7 cards: per card that
                   # gets discarded at the end of my turn, up to 3 (mana.discard_on_pass).
                   "pass_will_discard": -1.0,
                   # Engine first (mana.combo_timing_features, Adam 2026-12-07): cast
                   # what powers up my spells before those spells.
                   "engine_first_fits": 1.0, "fuel_before_engine_fits": -1.0,
                   "engine_early": 0.5, "fuel_while_engine_waits": -0.5,
                   # Land drops and discounts (Adam 2026-12-08): a land that lets me
                   # cast more this turn, and casting what makes a spell cheaper first.
                   "land_unlocks_play": 1.5, "land_unlocks_commander": 0.5,
                   # Cracking a fetch land for a color I'm missing (mana.fetch_features,
                   # Adam's replay notes 2026-12-28). Learnable.
                   "fetch_new_color": 2.0, "fetch_unlocks_commander": 1.0,
                   "spell_discounted": 0.5, "discount_enabler_first_fits": 0.5,
                   "discount_waits_for_enabler": -0.5,
                   "tapland_costs_a_play": -1.0,
                   # Milling and "opponents choose" (milling.py, Adam 2026-12-10). Milling
                   # an opponent starts a little liked, myself a little disliked, unless my
                   # deck wants its graveyard (deck profile) and the library is safe.
                   "mill_me": -0.5, "mill_me_fuel": 8.0, "mill_me_decking": -4.0,
                   "mill_opponent": 0.5, "mill_opp_feeds": -1.5, "mill_opp_decking": 3.0,
                   "attack_burns_library": 1.0,
                   # The same ability used 8+ times in a row this turn with nothing
                   # changing (boy_bot.choose_play, Adam 2026-12-12): 0.1 from the 8th,
                   # up to 1.0. Starts disliked, learnable.
                   "repeat_no_change": -3.0,
                   "opp_choice": -0.5, "opp_choice_worst": 2.0, "opp_choice_dodges": -1.0,
                   # Attacks (2026-12-07): paying attack taxes eats mana (learnable),
                   # and a mild pull to stay home when blocking could keep me alive.
                   "attack_tax": -0.5, "home_blocks_save_me": 0.8, "spell_eats_attack_tax": -0.3,
                   "tapland_on_quiet_turn": 0.6, "untapped_land_on_quiet_turn": -0.3,
                   # Crack a fetch land late, at the end step before my turn (features.
                   # fetch_timing_features, Adam 2026-12-28). Learnable.
                   "fetch_can_wait": -1.0, "what_if_gain_can_wait": 0.0,
                   "gang_against_runaway": 2.0, "accept_against_runaway": 2.0,
                   # Deals v3 (2026-11-18): who gains more from a deal (threat.deal_gains).
                   # My gain starts liked, the partner's (weighted by their threat) disliked.
                   "accept_my_gain": 2.0, "accept_their_gain": -2.0,
                   "peace_my_gain": 2.0, "peace_their_gain": -2.0,
                   "gang_my_gain": 1.0, "gang_their_gain": -1.0,
                   # A new deal that goes against one we have is betrayal: starts disliked.
                   "offer_breaks_deal": -2.0, "accept_breaks_deal": -2.0,
                   # Revenge: one real setback on whoever broke a deal with us, then it's over.
                   "attack_revenge": 1.5, "hurt_revenge_target": 1.5,
                   # Favours and sharing (2026-11-18): pay what we promised, follow our
                   # sharing plan, and go easy on players who share with us.
                   "pay_removal": 3.0, "pay_gift": 3.0, "share_planned": 2.0, "attack_my_sharer": -1.0,
                   # A favour is peace with a sweetener: a little more tempting than plain peace.
                   "accept_removal": 1.0, "accept_gift": 1.0,
                   # Pay within 2 rounds instead of 1: easier to keep for the payer,
                   # a little less sure for the one waiting.
                   "removal_pay_slow": 0.3, "gift_pay_slow": 0.3, "accept_pay_slow": -0.3,
                   # A named removal ("remove Kefka from Kuja"): offer it when our removal
                   # can hit that card; accepting likes a clear promise, more so on an engine.
                   "removal_named_can_hit": 0.5, "removal_named": -0.3,
                   "accept_named": 0.3, "accept_named_engine": 0.5,
                   # Gang-ups need a reason (Adam, 2026-11-20): more tempting against someone
                   # far ahead or someone who hurt us lately. Not a rule, just a starting liking.
                   "type_gang_vs_runaway": 1.0, "type_gang_vs_hurt_me": 1.0,
                   "gang_against_hurt_me": 1.0, "accept_against_hurt_me": 1.0,
                   "offer_no_reason": -1.5,
                   # The target of a gang-up pushes back: a milder pull than revenge (1.5).
                   "attack_push_back": 0.75, "hurt_push_back_target": 0.75,
                   # and plays that can pay it (a removal spell, Loran's "each draw").
                   "play_pays_removal": 1.5, "play_gives_gift": 1.5,
                   # Attacking into blockers (features.attack_options): mild starting
                   # pulls, so the Boys think about blocks without being scared to attack.
                   "target_outnumber": 0.5, "attack_valuable_at_risk": -0.75,
                   "attack_last_creatures_at_risk": -0.5,
                   # Replay fixes (Adam's notes, 2026-11-24). Partners: harm on a
                   # partner breaks the deal (deals.py). Ward we can't pay: the
                   # removal is countered. Instant removal can wait for their turn.
                   "hurt_partner": -3.0, "target_ward_unpayable": -3.0,
                   # Taking a keyword away (facts.keywords_taken, Adam 2026-12-04): a mild,
                   # learnable starting guess, like the look-ahead's. Rare, so it would
                   # take ages to learn from 0. Bad on my own creature, fine on theirs.
                   "help_takes_my_keyword": -1.5, "hurt_takes_their_keyword": 0.5,
                   # Whole groups of creatures gaining or losing abilities (sides.py,
                   # Adam 2026-12-04): learnable starting guesses, good for my side,
                   # bad for theirs. Unblockable power (flying vs no flyer/reach) the same.
                   "side_loses_mine": -2.0, "side_loses_theirs": 2.0,
                   "side_gains_mine": 1.0, "side_gains_theirs": -1.0,
                   "evasion_gain_mine": 2.0, "evasion_gain_theirs": -2.0,
                   "removal_ward_unpayable": -1.5, "instant_removal_no_rush": -1.0,
                   "taps_out_holding_removal": -0.75,
                   # Board wipes: worth it when the others lose more than I do.
                   "wipe_my_share": -2.0, "wipe_good_trade": 1.0, "wipe_partner_share": -0.5, "wipe_breaks_deal": -2.0,
                   "hurt_gang_target": 1.0, "attack_dodges_gang_target": -1.0,
                   # A 2v2 (deals.enemy_side): the player who joined our target against us
                   # or our partner. A mild start; the lasting pull is reward.TWO_V_TWO_HIT.
                   "attack_enemy_side": 0.5, "hurt_enemy_side": 0.5,
                   # A partner who ran far ahead of the table (deals.runaway, Adam 2026-12-28):
                   # leaving openly starts a little liked; turning on them makes up for the
                   # starting dislike of breaking a deal (-1 / -3), so it's a real option.
                   "leave_runaway_partner": 0.5, "attack_runaway_partner": 1.0, "hurt_runaway_partner": 1.0,
                   "target_leader_bad_block": -2.0,
                   "wipe_hits_nothing": -2.0,
                   # A bounce land that makes me discard, when another land would do.
                   "land_bounce_full_hand": -1.5,
                   # Gang-ups: join the weakest player's attackers? No. Ask the player
                   # left out (a 2v2) rather than someone already ganging up on me.
                   "gang_against_weakest": -3.0, "accept_against_weakest": -2.0, "gang_to_ganging_me": -2.0,
                   "gang_outsider_vs_ganger": 1.5,
                   # Kingmaking (Adam, 2026-12-02): scaled by how far the table leader is
                   # ahead (threat.table_lead, 0 when close). Teaming up WITH a far-ahead
                   # leader starts strongly disliked, AGAINST them liked. When the leader
                   # teams up with someone, the two left out start out liking a 2v2.
                   "gang_with_leader_lead": -4.0, "accept_with_leader_lead": -4.0,
                   "gang_vs_leader_lead": 2.0, "accept_vs_leader_lead": 2.0,
                   "gang_counter_kingmaker": 2.0, "accept_counter_kingmaker": 2.0,
                   "type_gang_vs_kingmaker": 1.0, "offer_vs_kingmaker": 1.0,
                   # Modes (modes.py): mild starting pulls only, so every mode
                   # keeps getting tried and the Boys learn when each one is best.
                   "mode_impulse_wasted": -0.75, "mode_impulse_now": 0.5, "mode_lasting": 0.25}

# Some decisions learn slower. A mulligan happens once or twice a game, so each
# game moves it a lot, and whether we won is mostly noise for that one choice.
# At full speed Yugi's mulligan weights wandered until he threw away good hands.
KIND_RATE = {"mulligan": 0.25}

# Card memory (cards.py): one learned number per card, for Boys that have it
# switched on. A single card shows up in only some games, so a lucky win
# would push its number around a lot. Two things keep that calm:
#   * CARD_RATE: card numbers learn at half the normal speed;
#   * CARD_SHRINK: once per game, every card number that came up in that game
#     loses 0.5% of its size, so it only stays big if the card keeps earning
#     it. A card he rarely sees can't hold on to an opinion from one lucky game.
#     (It used to shrink at every single decision the card was part of, up to
#     a hundred times a game, while each decision only moves it a little. That
#     kept every card number near zero: after ~3,700 games the biggest was 0.1.)
#     It was 0.5% until 2026-12-04: after ~250,000 games the biggest card
#     number was still only 0.17 (general weights are 2 to 6), so the shrink
#     was erasing most of what was learned. Now 0.05%.
# Roles and card-text facts (cards.SHARED) are shared by many cards and come
# up in almost every game, so neither of these applies to them: they learn
# like any general weight. (Before 2026-12-04 roles were slowed down too, and
# stayed under 0.05 after 250,000 games.)
CARD_RATE = 0.5
CARD_SHRINK = 0.0005

# Type labels (cards.is_type_label: "creature_spell", "card:fact:cast:creature",
# "card:fact:cast:enchantment"...) drift back towards their start a little after
# every game: 0.005% per learned game, about a quarter per training round.
# Why (Adam 2026-12-28): from c50 to c63 these learned "creatures are bad" from
# small game-result pushes, until a good creature (Sinister Concierge, Weaver of
# Harmony) lost to passing. Nothing is banned: what a card DOES (its other
# card-text facts, its own card number, the look-ahead) learns as before; only
# "it's a creature" can't keep growing on its own. A steady push still holds a
# label at about push / TYPE_PULL (the c50-c63 creature push: about -0.8).
TYPE_PULL = 0.00005

DECISION_KINDS = ("mulligan", "play", "attack", "target", "pick_card", "keyword_cost", "offer_whether", "offer_type",
                  "offer", "answer", "mode", "sacrifice")


@dataclass
class Step:
    """One remembered choice."""
    kind: str
    options: list[Features]
    probs: list[float]
    picked: int
    turn: int = 0
    bonus: float = 0.0   # reward for what happened in this step's turn (see reward.py)
    pregame: bool = False  # made before turn 1 (mulligans): its bonus isn't a turn's bonus
    deal_bonus: float = 0.0  # politics penalties (reward.py), added on top of the turn bonus
    situation: dict[str, float] | None = None  # what the critic looks at (critic.situation)
    attacker: int | None = None  # attack choices: the card id of the creature (its bonus is its own: reward.py)


@dataclass
class Brain:
    name: str
    weights: dict[str, dict[str, float]] = field(
        default_factory=lambda: {k: {} for k in DECISION_KINDS})
    baseline: float = 0.0           # running average reward (kept for reports)
    critic: dict[str, float] = field(default_factory=dict)  # expected-reward weights (critic.py)
    bonus_baseline: float = 0.0     # running average turn bonus per choice
    attack_bonus_baseline: float = 0.0  # the same for attack choices (they get their own creature's bonus)
    games: int = 0                  # games learned from
    learning_rate: float = 0.1
    # While training, the share of decisions where SimpleBot's pick ("simple_prior")
    # is hidden, so the Boy has to decide with his own inputs (Adam, 2026-11-24).
    # Tests and replays never hide it. 0 = always shown.
    hint_dropout: float = 0.0
    # The same for Forge's AI's pick ("forge_suggested"), one share per kind of
    # decision, e.g. {"target": 0.33}: handing Forge's decisions over to the Boy
    # bit by bit (Adam, 2026-12-07). Kinds not listed: always shown.
    forge_hint_dropout: dict[str, float] = field(default_factory=dict)
    temperature: float = 1.0        # higher = more random, lower = greedier
    card_memory: bool = False       # learn a number per card too (cards.py)
    # Run Forge's "what happens if" look-ahead for this Boy (features.what_if_features).
    # It makes games slower, so the old yardstick Boys, who never learned to use
    # it, have it switched off in their brain file ("look_ahead": false).
    look_ahead: bool = True

    def __post_init__(self) -> None:
        self._lock = threading.Lock()

    # --- choosing -------------------------------------------------------------

    def score(self, kind: str, features: Features) -> float:
        w = self.weights.setdefault(kind, {})
        # A feature the brain has never seen starts at its default weight (usually 0).
        # Card memory features only count for Boys that have card memory.
        return sum(w.get(name, DEFAULT_WEIGHTS.get(name, 0.0)) * value for name, value in features.items()
                   if self.card_memory or not cards.is_card_feature(name))

    def probabilities(self, kind: str, options: list[Features]) -> list[float]:
        with self._lock:
            scores = [self.score(kind, f) / self.temperature for f in options]
        top = max(scores)  # subtracting the max avoids overflow in exp(); the result is the same
        exps = [math.exp(s - top) for s in scores]
        total = sum(exps)
        return [e / total for e in exps]

    def choose(self, kind: str, options: list[Features], rng: random.Random,
               explore: bool = True) -> Step:
        """Pick an option. explore=False always takes the best-scoring one."""
        probs = self.probabilities(kind, options)
        if explore:
            picked = rng.choices(range(len(options)), weights=probs)[0]
        else:
            picked = max(range(len(options)), key=lambda i: probs[i])
        return Step(kind, options, probs, picked)

    # --- learning -------------------------------------------------------------

    def learn(self, steps: list[Step], reward: float) -> float:
        """Update the weights from one finished game. Returns the average advantage used."""
        with self._lock:
            # The first game has no history, so the baseline starts at its reward.
            if self.games == 0:
                self.baseline = reward
            if "bias" not in self.critic:
                # A new critic starts out guessing the old running average,
                # so a brain from before the critic behaves just like before.
                self.critic["bias"] = self.baseline
            situations = [s.situation or {"bias": 1.0} for s in steps]
            advantages = [max(-2.0, min(2.0, reward - critic.expected(self.critic, sit)))
                          for sit in situations]
            # Each choice also gets its own turn's bonus, compared with the usual bonus.
            # Attack choices are compared with the usual *attack* bonus: they
            # get only their own creature's damage, a smaller number than a
            # whole turn's (reward.py, "Attacks are judged one creature at a time").
            bonuses = [s.bonus for s in steps if not s.pregame and s.attacker is None]
            mean_bonus = sum(bonuses) / len(bonuses) if bonuses else 0.0
            if self.bonus_baseline == 0.0:
                self.bonus_baseline = mean_bonus  # first game with turn bonuses
            attack_bonuses = [s.bonus for s in steps if s.attacker is not None]
            mean_attack = sum(attack_bonuses) / len(attack_bonuses) if attack_bonuses else 0.0
            if self.attack_bonus_baseline == 0.0 and attack_bonuses:
                self.attack_bonus_baseline = mean_attack  # first game with per-creature attack bonuses
            # Spread the update over the game, per kind of decision: a long game
            # (hundreds of priority choices) shouldn't count for more, and the
            # few attack choices shouldn't drown in all the priority choices.
            per_kind: dict[str, int] = {}
            cards_seen: set[tuple[str, str]] = set()  # (kind, card feature) that came up this game
            for step in steps:
                per_kind[step.kind] = per_kind.get(step.kind, 0) + 1
            for step, advantage in zip(steps, advantages):
                if len(step.options) < 2:
                    continue  # no real choice, nothing to learn
                # Turn choices are compared with the usual turn bonus. Mulligans
                # have no turn, so only their own bonus (cards lost) counts.
                usual = (0.0 if step.pregame else
                         self.attack_bonus_baseline if step.attacker is not None else self.bonus_baseline)
                step_advantage = max(-2.0, min(2.0, advantage + step.bonus - usual))
                rate = (self.learning_rate * KIND_RATE.get(step.kind, 1.0) * step_advantage
                        / math.sqrt(per_kind[step.kind]))
                w = self.weights.setdefault(step.kind, {})
                names = set().union(*step.options)
                for name in names:
                    is_card = cards.is_card_feature(name)
                    if is_card and not self.card_memory:
                        continue
                    average = sum(p * f.get(name, 0.0) for p, f in zip(step.probs, step.options))
                    gradient = step.options[step.picked].get(name, 0.0) - average
                    if not gradient:
                        continue
                    if is_card and not cards.is_shared(name):
                        w[name] = w.get(name, 0.0) + CARD_RATE * rate * gradient
                        cards_seen.add((step.kind, name))
                    else:
                        w[name] = w.get(name, DEFAULT_WEIGHTS.get(name, 0.0)) + rate * gradient
            for kind, name in cards_seen:  # the once-per-game shrink (CARD_SHRINK)
                self.weights[kind][name] *= 1 - CARD_SHRINK
            play = self.weights.get("play", {})
            for name in [n for n in play if cards.is_type_label(n)]:  # the pull back (TYPE_PULL)
                if cards.is_card_feature(name) and not self.card_memory:
                    continue
                start = DEFAULT_WEIGHTS.get(name, 0.0)
                play[name] = start + (play[name] - start) * (1 - TYPE_PULL)
            # The critic learns from this game too, *after* it was used, so a
            # game is never judged by a guess that already knew its result.
            critic.learn(self.critic, situations, reward)
            # Move the baseline 5% of the way towards this reward.
            self.baseline += 0.05 * (reward - self.baseline)
            self.bonus_baseline += 0.05 * (mean_bonus - self.bonus_baseline)
            if attack_bonuses:
                self.attack_bonus_baseline += 0.05 * (mean_attack - self.attack_bonus_baseline)
            self.games += 1
            return sum(advantages) / len(advantages) if advantages else 0.0

    # --- saving ----------------------------------------------------------------

    def to_dict(self) -> dict:
        with self._lock:
            data = {
                "name": self.name,
                "games": self.games,
                "baseline": round(self.baseline, 4),
                "bonus_baseline": round(self.bonus_baseline, 4),
                "attack_bonus_baseline": round(self.attack_bonus_baseline, 4),
                "learning_rate": self.learning_rate,
                "temperature": self.temperature,
                "hint_dropout": self.hint_dropout,
                "forge_hint_dropout": dict(self.forge_hint_dropout),
                "look_ahead": self.look_ahead,
                # Expected reward: "bias" is the average, the rest add or subtract.
                "critic": dict(sorted(((k, round(v, 4)) for k, v in self.critic.items()),
                                      key=lambda kv: -abs(kv[1]))),
                # Sorted with the strongest opinions first, so the file is easy to read.
                "weights": {kind: dict(sorted(((k, round(v, 4)) for k, v in w.items()
                                               if not cards.is_card_feature(k)),
                                              key=lambda kv: -abs(kv[1])))
                            for kind, w in self.weights.items()},
            }
            if self.card_memory:
                # Card numbers get their own section at the end, so the general
                # weights above stay short and easy to read.
                data["card_memory"] = True
                data["cards"] = {kind: dict(sorted(((k.removeprefix(cards.PREFIX), round(v, 4))
                                                    for k, v in w.items() if cards.is_card_feature(k)),
                                                   key=lambda kv: -abs(kv[1])))
                                 for kind, w in self.weights.items()}
            return data

    @classmethod
    def from_dict(cls, data: dict) -> "Brain":
        weights = {k: dict(v) for k, v in data["weights"].items()}
        for kind, card_weights in data.get("cards", {}).items():
            weights.setdefault(kind, {}).update(
                {cards.PREFIX + k: v for k, v in card_weights.items()})
        return cls(
            name=data["name"],
            weights=weights,
            baseline=data.get("baseline", 0.0),
            critic=dict(data.get("critic", {})),
            bonus_baseline=data.get("bonus_baseline", 0.0),
            attack_bonus_baseline=data.get("attack_bonus_baseline", 0.0),
            games=data.get("games", 0),
            learning_rate=data.get("learning_rate", 0.1),
            temperature=data.get("temperature", 1.0),
            hint_dropout=data.get("hint_dropout", 0.0),
            forge_hint_dropout=dict(data.get("forge_hint_dropout", {})),
            card_memory=data.get("card_memory", False),
            look_ahead=data.get("look_ahead", True),
        )
