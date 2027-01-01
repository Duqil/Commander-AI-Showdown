"""Why did a Boy choose that? Reasons for the viewer's "Reasons" log tab.

A Boy scores every option as a sum of inputs times weights (brain.py) and
takes the best one. So the honest answer to "why this and not that?" is: the
inputs where the chosen option scored more than the runner-up. We show the
top few, in plain words, plus:

* how sure he was (his chance of picking it), and
* whether he followed SimpleBot's pick ("follows"), went his own way
  ("own call"), or had no hint to go by ("no hint": SimpleBot had no pick
  for this kind of choice, or the hint was hidden while training).
  The viewer says it in words: "Same as SimpleBot", "His own choice
  (SimpleBot: ...)", "No SimpleBot advice".

This is what drove the choice, not a plan or a feeling: a Boy has no plan
beyond the decision in front of him.
"""

from __future__ import annotations

from showdown.boys import cards, facts

HINT = "simple_prior"

# Plain words for common inputs. Others are shown by name, with spaces.
LABELS = {
    "forge_would_play": "Forge's AI likes it",
    "pass_on_my_main": "passing in my main phase",
    "land_drop": "a land drop",
    "spell_on_my_main": "casting in my main phase",
    "creature_spell": "a creature",
    "cast_commander": "my commander",
    "keeps_instant_up": "keeps mana for an instant",
    "taps_out_holding_instant": "taps out while holding an instant",
    "target_is_leader": "the biggest threat",
    "target_threat_rank": "further down the threat list",
    "target_is_weakest": "the weakest player",
    "i_lead_target_threat_rank": "further down the list, while I lead",
    "i_lead_target_is_leader": "my biggest threat, while I lead",
    "target_killable": "can be finished off",
    "target_low_life": "low on life",
    "target_recent_heal": "has been gaining life",
    "target_bad_block": "a blocker would kill it",
    "target_trade_block": "a blocker would trade with it",
    "target_double_block": "two blockers would kill it",
    "target_blockers_outnumbered": "more attackers than blockers",
    "target_weak": "not a threat right now",
    "attack_breaks_deal": "breaks a deal",
    "attack_gang_target": "the player we ganged up on",
    "attack_enemy_side": "the other side of a 2v2",
    "attack_revenge": "revenge for a broken deal",
    "attack_push_back": "pushing back at a gang-up",
    "attack_valuable_at_risk": "a valuable creature could die",
    "attack_last_creatures_at_risk": "one of my last creatures could die",
    "stay_home": "staying home",
    "hurt_partner": "hurts a deal partner",
    "attack_runaway_partner": "the partner who ran far ahead",
    "hurt_runaway_partner": "the partner who ran far ahead",
    "target_ward_unpayable": "ward I can't pay",
    "target_commander": "a commander",
    "mode_lasting": "lasting value",
    "mode_impulse_now": "card playable now",
    "mode_impulse_next_turn": "card playable next turn",
    "mode_impulse_wasted": "the card would likely be wasted",
    "keep_good_lands": "a good number of lands",
    "mulligan_deeper": "another mulligan costs a card",
    "attack": "attacking at all",
    "attack_small": "a small attacker",
    "attack_grudge": "a grudge",
    "target_blockers": "has blockers",
    "play_in_combat": "playing during combat",
    "pass_in_fight": "passing during a fight",
    "trick_my_unblocked": "a pump for my unblocked attacker",
    "pass_keeping_instant_mana": "keeping mana for an instant",
    "pass_with_nothing_to_hold": "passing with nothing to hold mana for",
    "pass_will_discard": "passing means discarding at end of turn",
    "instant_speed_spell": "an instant-speed spell",
    "instant_removal_no_rush": "removal that could wait",
    "taps_out_holding_counter_ahead": "tapping out while ahead, holding a counter",
    "enemy_spell_only_mine": "only my own things to aim at",
    "forge_suggested": "Forge's AI suggests it",
    "target_stop": "enough targets already",
    "target_none": "no targets at all",
    "ability_forge_would_play": "an ability Forge's AI would use",
    "ability": "using an ability",
    "ability_on_my_turn": "using an ability on my turn",
    "keep_color_coverage": "covers my colors",
    "keep_land_distance": "close to the ideal land count",
    "pick_land_new_color": "a new color",
    "pick_land_color_value": "colors my cards need",
    "home_power": "a good blocker to keep home",
    "what_if_gain": "look-ahead: the board gets better",
    "what_if_loss": "look-ahead: the board gets worse",
    "what_if_known": "look-ahead was possible",
    "pass_with_opponent_stack": "letting an opponent's spell resolve",
    "pass_with_stack": "letting my own spell resolve",
    "respond_to_stack": "answering my own spell",
    "respond_to_opponent": "answering an opponent's spell",
    "help_takes_my_keyword": "takes a keyword away from my creature",
    "hurt_takes_their_keyword": "takes a keyword away from their creature",
    "side_loses_mine": "my creatures lose abilities",
    "side_loses_theirs": "their creatures lose abilities",
    "side_gains_mine": "my creatures gain keywords",
    "side_gains_theirs": "their creatures gain keywords",
    "evasion_gain_mine": "my creatures become hard to block",
    "evasion_gain_theirs": "their creatures become hard to block",
    "land_unlocks_play": "this land lets me cast more this turn",
    "repeat_no_change": "the same ability again, and it changed nothing",
    "mill_me": "mill myself", "mill_me_fuel": "my deck wants cards in my graveyard",
    "mill_me_decking": "my library would get small", "mill_opponent": "mill an opponent",
    "mill_opp_feeds": "their cards like a full graveyard", "mill_opp_decking": "their library would get small",
    "attack_burns_library": "hitting them makes them draw (eats their library)",
    "opp_choice": "opponents choose what I get", "opp_choice_worst": "worth it even with their best pick",
    "opp_choice_dodges": "opponents can dodge for free",
    "land_unlocks_commander": "this land lets me cast my commander",
    "spell_discounted": "cheaper right now",
    "discount_enabler_first_fits": "makes a spell in my hand cheaper, both fit",
    "discount_waits_for_enabler": "would be cheaper after another card",
    "spell_hits_nothing": "the spell has nothing to hit right now",
    "ability_no_impact": "look-ahead: this ability changes nothing",
    "what_if_card_quality": "look-ahead: draws a card or sets up my draws",
    "discard": "discard it",
    "discard_land": "a land (either face)",
    "discard_land_when_short": "a land, and I'm short on lands",
    "discard_land_flooded": "a land, but I have plenty",
    "discard_land_new_color": "a land with a color I need",
    "discard_spell_castable": "a spell I can cast soon",
    "discard_spell_expensive": "a spell I can't pay for soon",
    "discard_spell_cmc": "a big spell",
    "discard_commander": "my commander",
    "discard_graveyard_wanted": "my deck wants it in the graveyard",
    "discard_commander_graveyard_deck": "my commander, and my deck brings things back",
    "may_yes": "use it",
    "may_no": "skip it",
    "may_has_cost": "it costs something",
    "may_draw": "it draws cards",
    "may_lose_life": "I lose life",
    "may_mill_me": "it mills my own cards",
    "may_life_swap_gain": "swapping life helps me",
    "order_next": "resolve it next",
    "order_makes_things": "it makes things",
    "order_counts_things": "it counts things (better after the makers)",
    "order_pumps_all": "it pumps all my creatures (better after the makers)",
    "order_draws": "it draws cards",
    "order_removal": "it removes something",
    "block": "block it",
    "block_none": "let it through",
    "block_kills_attacker": "my blocker kills it",
    "block_blocker_dies": "my blocker dies",
    "block_chump": "a chump block",
    "block_free": "nobody dies",
    "block_blocker_value": "a valuable blocker dies",
    "block_blocker_commander": "my commander blocks",
    "block_attacker_commander": "stops commander damage",
    "block_saves": "saves me life",
    "block_none_damage": "I take the damage",
    "block_none_lethal": "the damage would kill me",
    "block_extra": "add another blocker",
    "block_extra_kills": "together they kill it",
    "block_extra_menace": "menace needs two blockers",
    "block_enough": "enough blockers",
    "dmg_kill": "kill it",
    "dmg_kill_cost": "costs a lot of my damage",
    "dmg_kill_value": "a valuable blocker",
    "dmg_kill_commander": "it's a commander",
    "dmg_kill_power": "it hits hard",
    "dmg_stop": "that's all",
    "dmg_stop_trample": "damage tramples over",
    "scry_keep": "keep it on top",
    "scry_bottom": "to the bottom",
    "scry_land": "a land (either face)",
    "scry_land_when_short": "a land, and I'm short on lands",
    "scry_land_none_in_hand": "a land, and none in my hand",
    "scry_land_flooded": "a land, but I have plenty",
    "scry_land_new_color": "a land with a color I need",
    "scry_spell_castable": "a spell I can cast soon",
    "scry_spell_expensive": "a spell I can't pay for soon",
    "scry_spell_cmc": "a big spell",
    "target_already_has": "it already has what this gives",
    "keep_good_lands_with_back": "enough lands if I count cards with a land on the back",
    "pick_land_back": "can be played as a land (back face)",
    "pick_land_back_when_short": "a land on the back, and I'm short on lands",
    "cast_triggers_mine": "casting it sets off my cards' triggers",
    "sac_cost": "it costs a sacrifice",
    "sac_cost_commander": "it would cost my commander",
    "sac_cost_card": "it would cost a real card",
    "sac_cost_token": "it would only cost a token",
    "sac_cost_doomed": "it would cost a creature that dies anyway",
    "same_ability_on_stack": "I already used it (still on the stack)",
    "dump_drawback": "gets rid of my card that hurts me",
    "dump_drawback_early": "my upkeep is still far away",
    "sac_pick": "a sacrifice",
    "sac_pick_commander": "my commander",
    "sac_pick_token": "a token",
    "sac_pick_card": "a real card",
    "sac_pick_power": "its power",
    "sac_pick_doomed": "it dies anyway",
    "sac_pick_comes_back": "it comes back",
    "sac_pick_stolen": "not my own card",
    "sac_pick_hurts_me": "it hurts me at my upkeep",
    "sac_pick_creature": "a creature",
}


def label(name: str) -> str:
    if facts.is_fact_feature(name):
        # "card:fact:cast:draws" -> "card text: draws"
        return "card text: " + name.removeprefix(facts.PREFIX).split(":", 1)[-1].replace("_", " ")
    if cards.is_shared(name):
        return "card role"
    if cards.is_card_feature(name):
        return "card memory"
    return LABELS.get(name, name.replace("_", " "))


def explain(brain, kind: str, options: list[dict], picked: int, probs: list[float],
            labels: list[str] | None = None) -> dict | None:
    """One reason record, or None when there was nothing to choose."""
    if len(options) < 2:
        return None
    name = (lambda i: labels[i]) if labels and len(labels) == len(options) else (lambda i: f"option {i + 1}")
    scores = [brain.score(kind, o) for o in options]
    runner = max((i for i in range(len(options)) if i != picked), key=lambda i: scores[i])
    simple = next((i for i, o in enumerate(options) if o.get(HINT)), None)
    # Hidden hint (training only) or no pick from SimpleBot: nothing to follow.
    follow = "no hint" if simple is None else "follows" if simple == picked else "own call"
    w = brain.weights.get(kind, {})
    from showdown.boys.brain import DEFAULT_WEIGHTS  # here: brain imports a lot

    def parts(o: dict) -> dict[str, float]:
        out: dict[str, float] = {}
        for k, v in o.items():
            if k == HINT or (cards.is_card_feature(k) and not brain.card_memory):
                continue
            out[label(k)] = out.get(label(k), 0.0) + w.get(k, DEFAULT_WEIGHTS.get(k, 0.0)) * v
        return out

    mine, theirs = parts(options[picked]), parts(options[runner])
    diff = {k: mine.get(k, 0.0) - theirs.get(k, 0.0) for k in set(mine) | set(theirs)}
    reasons = []
    for k, v in sorted(diff.items(), key=lambda kv: -kv[1])[:3]:
        if v < 0.3:
            break
        # Mostly a minus on the 2nd choice: it's a reason against that one.
        against = theirs.get(k, 0.0) < 0 and abs(theirs.get(k, 0.0)) > abs(mine.get(k, 0.0))
        reasons.append((k, round(v, 1), "against" if against else "for"))
    return {"kind": kind, "picked": name(picked), "runner_up": name(runner),
            "sure": round(probs[picked], 2), "follow": follow,
            "simple_pick": name(simple) if simple is not None and simple != picked else None,
            "reasons": reasons}


KIND_WORDS = {"play": "Plays", "attack": "Attacks", "target": "Targets", "mode": "Chooses mode",
              "mulligan": "Mulligan", "pick_card": "Picks", "keyword_cost": "Extra cost", "sacrifice": "Sacrifices",
              "scry": "Scry", "discard": "Discard", "may": "May", "order": "Trigger order", "block": "Block", "damage": "Combat damage"}


def strength(v: float) -> str:
    return "strong" if v >= 3 else "medium" if v >= 1 else "slight"


def sentence(r: dict) -> str:
    """Readable lines, e.g.:
    Attacks: Weaver at 4-Nahiri. His own choice (SimpleBot: Weaver at 1-Riku). 74% sure.
    Reason: the biggest threat (strong). Against the 2nd choice, Weaver at 1-Riku: a blocker would kill it (strong).
    """
    who = {"follows": "Same as SimpleBot", "no hint": "No SimpleBot advice"}.get(
        r["follow"], f"His own choice (SimpleBot: {r.get('simple_pick')})")
    text = f"{KIND_WORDS.get(r['kind'], r['kind'])}: {r['picked']}. {who}. {round(r['sure'] * 100)}% sure."
    pro = [f"{k} ({strength(v)})" for k, v, side in r["reasons"] if side == "for"]
    con = [f"{k} ({strength(v)})" for k, v, side in r["reasons"] if side == "against"]
    if pro:
        text += " Reason: " + ", ".join(pro) + "."
    if con:
        text += f" Against the 2nd choice, {r['runner_up']}: " + ", ".join(con) + "."
    if not pro and not con:
        text += f" Only just ahead of the 2nd choice, {r['runner_up']}."
    return text
