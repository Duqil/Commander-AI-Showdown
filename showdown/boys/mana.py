"""Mana over this turn and the next: tapping out, waiting a turn, which land to play.

Three questions a good player asks every turn, and none of them looks at card
names. Everything is a rough count, good enough to learn from:

1. Keep mana up? Holding an instant (a counterspell, a combat trick) only
   helps if there is mana left to cast it. A big sorcery that taps me out
   throws that away.

2. Wait a turn? Some plays are much better together: an engine ("whenever
   you cast an instant or sorcery...") with spells to feed it. If I can cast
   the engine now but no fuel with it, while next turn I could do both, the
   engine might be better next turn (and the fuel better after the engine).

3. Which land? A land that enters tapped is free on a turn where the extra
   mana wouldn't be used, but costs a whole play on a turn where it would.
"""

from __future__ import annotations

import re

from showdown.boys import colors, commander, timing

_ENTERS_TAPPED = re.compile(r"enters( the battlefield)? tapped", re.I)
_MAKES_MANA = re.compile(r"\{t\}[^.:]*: add", re.I)
_COUNTER = re.compile(r"counter target", re.I)


def enters_tapped(card: dict) -> bool:
    """A land (or other card) that always enters tapped. "Unless ..." lands
    (check lands, fast lands) often come in untapped, so they don't count."""
    text = card.get("oracle", "") or ""
    return bool(_ENTERS_TAPPED.search(text)) and "unless" not in text.lower()


# "Sacrifice it: search your library for a land, put it onto the battlefield tapped"
# (Evolving Wilds and the like): no mana this turn either, so it counts as a tapped land.
_FETCHES_TAPPED = re.compile(r"sacrifice[^:]*: search your library for [^.]*land[^.]*onto the battlefield tapped", re.I)


def slow_land(card: dict) -> bool:
    """A land that gives no mana the turn it's played: enters tapped, or
    fetches a land that enters tapped."""
    return enters_tapped(card) or bool(_FETCHES_TAPPED.search(card.get("oracle", "") or ""))


def makes_mana(card: dict) -> bool:
    """A permanent that taps for mana: a land, a mana rock, a mana creature."""
    return bool(card.get("produces")) or colors.is_land(card) or bool(_MAKES_MANA.search(card.get("oracle", "") or ""))


def untapped_mana(player: dict) -> int:
    """Roughly how much mana I could make right now (one per untapped source)."""
    return sum(1 for c in player.get("battlefield", []) if makes_mana(c) and not c.get("tapped")
               and not (("Creature" in c.get("type", "")) and c.get("sick")))


def mana_next_turn(player: dict) -> int:
    """Roughly my mana next turn: every source untaps, plus a land drop if I hold a land."""
    sources = sum(1 for c in player.get("battlefield", []) if makes_mana(c))
    lands_in_hand = any(colors.is_land(c) for c in player.get("hand", []))
    return sources + int(lands_in_hand)


def spells_in_hand(player: dict) -> list[dict]:
    return [c for c in player.get("hand", []) if not colors.is_land(c) and c.get("cmc") is not None]


def is_instant_speed(card: dict) -> bool:
    return timing.instant_speed({"is_spell": True, "card": card, "description": ""})


def cheapest_instant(player: dict, exclude_id=None) -> int | None:
    """Mana value of the cheapest instant-speed card in my hand (None if none)."""
    costs = [c.get("cmc", 0) for c in spells_in_hand(player)
             if c.get("id") != exclude_id and is_instant_speed(c)]
    return min(costs) if costs else None


def holds_counter(player: dict, exclude_id=None) -> bool:
    return any(c.get("id") != exclude_id and is_instant_speed(c) and _COUNTER.search(c.get("oracle", "") or "")
               for c in spells_in_hand(player))


def tap_out_features(option: dict, player: dict, my_main: bool, lead: float | None = None) -> dict[str, float]:
    """Casting this (at sorcery speed) leaves too little mana for the instant I hold.

    lead: None when I'm not leading the table, else my lead (threat.table_lead,
    0..1). The leader is the one the others try to set back, so keeping a
    counter up pays most then; when I'm behind, nobody bothers with me and
    tapping out for a big play is fine (Adam, 2026-12-06).
    taps_out_holding_counter_ahead: 0.5 when I lead by a little, up to 1.0 by a lot.
    """
    card = option.get("card", {})
    if not my_main or not option.get("is_spell") or timing.instant_speed(option):
        return {}
    cheapest = cheapest_instant(player, exclude_id=card.get("id"))
    if cheapest is None:
        return {}
    left = untapped_mana(player) - card.get("cmc", 0) - option.get("max_x", 0)
    if left >= cheapest:
        return {}
    counter = holds_counter(player, exclude_id=card.get("id"))
    out = {"taps_out_holding_instant": 1.0, "taps_out_holding_counter": float(counter)}
    if counter and lead is not None:
        out["taps_out_holding_counter_ahead"] = 0.5 + 0.5 * lead
    return out


def keep_up_on_pass(player: dict, phase: str, my_main: bool) -> dict[str, float]:
    """Passing my second main phase with mana open for an instant I hold."""
    if not my_main or phase != "MAIN2":
        return {}
    cheapest = cheapest_instant(player)
    if cheapest is None or untapped_mana(player) < cheapest:
        return {}
    return {"pass_keeping_instant_mana": 1.0}


def castable_engines(player: dict, exclude_id=None) -> list[tuple[dict, int]]:
    """Engines I could cast: spells in my hand, and my commanders waiting in
    the command zone (with the commander tax added). (card, mana value)."""
    have = colors.available(player)
    out = []
    for c in spells_in_hand(player) + [c for c in player.get("command", []) if c.get("commander")]:
        if c.get("id") == exclude_id or "Instant" in c.get("type", "") or not commander.engine_types(c):
            continue
        if colors.castable_by(c, have):
            out.append((c, c.get("cmc", 0) + c.get("commander_tax", 0)))
    return out


def combo_timing_features(option: dict, player: dict, my_main: bool) -> dict[str, float]:
    """Engine first, then the spells it powers up (Adam, 2026-12-07).

    An "engine" is a permanent whose text rewards spells I cast afterwards:
    "the first instant or sorcery spell you cast each turn has casualty 2",
    "whenever you cast a modal spell", "the second spell you cast each turn
    costs {2} less". Cast after the engine, a spell gets the bonus; cast
    before, the bonus is lost. Read from card text, never from card names.

    engine_first_fits: this card is an engine, and after it I can still pay
      for a spell in my hand that it powers up, this turn.
    fuel_before_engine_fits: this spell would be powered up by an engine I
      could cast first (in hand or my commander), and both fit this turn.
    engine_early: this card is an engine; the spells it powers up don't fit
      after it this turn, but next turn they get the bonus.
    fuel_while_engine_waits: this spell would be powered up by an engine I
      can't cast together with it now, but could next turn.

    All four are learnable starting likes and dislikes (brain.py), not rules.
    (They replace engine_without_fuel_now / fuel_before_engine, which said
    "wait and cast the engine together with its spells next turn".)
    """
    card = option.get("card", {})
    if not my_main or not option.get("is_spell"):
        return {}
    now = untapped_mana(player)
    later = mana_next_turn(player)
    cost = card.get("cmc", 0) + card.get("commander_tax", 0) + option.get("max_x", 0)
    others = [c for c in spells_in_hand(player) if c.get("id") != card.get("id")]
    feats: dict[str, float] = {}
    kinds = commander.engine_types(card) if "Instant" not in card.get("type", "") else set()
    if kinds:
        fuel = [c.get("cmc", 0) for c in others if commander.feeds(c, kinds)]
        if fuel and cost + min(fuel) <= now:
            feats["engine_first_fits"] = 1.0
        elif fuel and min(fuel) <= later:
            feats["engine_early"] = 1.0
    engines = [cmc for e, cmc in castable_engines(player, exclude_id=card.get("id"))
               if commander.feeds(card, commander.engine_types(e))]
    if any(e + cost <= now for e in engines):
        feats["fuel_before_engine_fits"] = 1.0
    elif any(e + card.get("cmc", 0) <= later for e in engines):  # not now, but next turn
        feats["fuel_while_engine_waits"] = 1.0
    return feats


# "Creatures can't attack you unless their controller pays {2} for each
# creature they control that's attacking you" (Ghostly Prison, Propaganda...).
ATTACK_TAX = re.compile(r"can't attack you[^.]*?unless (?:their|its) controller pays \{(\d+)\}", re.IGNORECASE)


def attack_tax_on(opponent: dict) -> int:
    """Mana per attacking creature to attack this opponent (read from card text)."""
    return sum(int(m.group(1)) for c in opponent.get("battlefield", [])
               for m in ATTACK_TAX.finditer(c.get("oracle") or ""))


def eats_attack_tax(option: dict, state: dict) -> dict[str, float]:
    """Before combat on my turn: would this spell leave too little mana to pay
    the attack tax for even one of my ready attackers, when I could pay it
    now? (Adam, 2026-12-07: taxes make a player think ahead in main phase 1.)

    spell_eats_attack_tax: a learnable small dislike (brain.py), since the
      spell can still be the better play.
    """
    card = option.get("card", {})
    if not option.get("is_spell") or state.get("phase") != "MAIN1" or state.get("active_player") != state.get("you"):
        return {}
    me = next((p for p in state["players"] if p["name"] == state["you"]), {})
    ready = [c for c in me.get("battlefield", []) if "Creature" in c.get("type", "")
             and not c.get("tapped") and not c.get("sick") and c.get("power", 0) > 0]
    if not ready:
        return {}
    taxes = [attack_tax_on(p) for p in state["players"] if p["name"] != state["you"] and not p.get("lost")]
    taxes = [t for t in taxes if t > 0]
    if not taxes:
        return {}
    now = untapped_mana(me)
    left = now - card.get("cmc", 0) - card.get("commander_tax", 0) - option.get("max_x", 0)
    need = min(taxes)
    if now >= need > left:
        return {"spell_eats_attack_tax": 1.0}
    return {}


def land_fit(land: dict, player: dict) -> dict[str, float]:
    """Does this land drop fit this turn's mana?

    tapland_costs_a_play: it enters tapped (or fetches a tapped land), and the
      one extra mana an untapped land gives would be used before my next turn
      (a spell needs exactly one more, or it lets me keep an instant up).
    tapland_on_quiet_turn: it enters tapped, and the extra mana wouldn't be
      used anyway: the best turn to get a tapped land out of the way.
    untapped_land_on_quiet_turn: an untapped land on such a turn, while a
      tapped one could have taken this quiet turn instead.
    """
    now = untapped_mana(player)
    have = colors.available(player) | colors.useful_colors(land, player)
    castable = [c for c in spells_in_hand(player) if colors.castable_by(c, have)]
    # The extra mana is useful before my next turn if a spell needs exactly
    # one more, or if I could cast a spell now and still keep an instant up
    # for the other players' turns only with that extra mana.
    needs_one_more = any(c.get("cmc", 0) == now + 1 for c in castable) or any(
        is_instant_speed(i) and s.get("id") != i.get("id") and not is_instant_speed(s)
        and s.get("cmc", 0) <= now < s.get("cmc", 0) + i.get("cmc", 0) <= now + 1
        for i in castable for s in castable)
    tapped = slow_land(land)
    tapland_in_hand = any(colors.is_land(c) and slow_land(c) and c.get("id") != land.get("id")
                          for c in player.get("hand", []))
    feats = {
        "tapland_costs_a_play": float(tapped and needs_one_more),
        "tapland_on_quiet_turn": float(tapped and not needs_one_more),
        "untapped_land_on_quiet_turn": float(not tapped and not needs_one_more and tapland_in_hand),
    }
    return {k: v for k, v in feats.items() if v}
