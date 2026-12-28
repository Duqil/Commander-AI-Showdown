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

from showdown.boys import cast_value, colors, commander, discounts, timing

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
FETCHES_TAPPED = re.compile(r"sacrifice[^:]*: search your library for [^.]*land[^.]*onto the battlefield tapped", re.I)


def slow_land(card: dict) -> bool:
    """A land that gives no mana the turn it's played: enters tapped, or
    fetches a land that enters tapped."""
    return enters_tapped(card) or bool(FETCHES_TAPPED.search(card.get("oracle", "") or ""))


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


_X = re.compile(r"\{X\}", re.I)


def least_useful_cost(card: dict, player: dict) -> int:
    """The least mana that makes this spell worth casting: its mana value,
    plus 1 for each {X} in its cost when X=0 would do nothing.

    Swarmlord kept its tapped land in hand because Termagant Swarm {X}{G}
    "needed one more mana" every turn, while at X=0 it makes no tokens
    (Adam's replay notes, 2026-12-28). But X=0 is a real play when the cast
    itself sets something off: a "whenever you cast" card of mine (Kuja's
    Wizards burn everyone, Adam 2026-12-28), my commander's included.
    """
    xs = len(_X.findall(card.get("cost") or ""))
    if xs and _cast_sets_off_something(card, player):
        xs = 0
    return card.get("cmc", 0) + xs


def _cast_sets_off_something(card: dict, player: dict) -> bool:
    """Would casting this card set off a "whenever you cast ..." trigger of
    one of my permanents (cast_value.py reads the triggers)?"""
    state = {"you": player.get("name"), "active_player": player.get("name"), "players": [player]}
    return any(cast_value.matches(card, which, after, state) for c in player.get("battlefield", [])
               if c.get("id") != card.get("id") for which, after in cast_value.triggers(c))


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


def nothing_to_hold_on_pass(player: dict, options: list[dict], my_main: bool) -> dict[str, float]:
    """Passing my main phase while I could cast a spell, with nothing to keep mana for:
    no instant or flash card I could pay for, and no ability (other than a land's)
    I could use on someone else's turn.

    Why (Adam 2026-12-28): when holding mana for an instant paid off, some of the
    credit went to "passing in my main phase" in general, because nothing told a
    smart hold from an empty pass (pass_keeping_instant_mana is only for the second
    main phase). From c50 to c63 plain passing got about 2 points less disliked,
    and Prime passed with good creatures in hand. This input lets empty passes
    learn on their own. A learnable start, not a ban."""
    if not my_main:
        return {}
    if not any(o.get("is_spell") for o in options):
        return {}   # nothing castable: passing is the only real choice
    cheapest = cheapest_instant(player)
    if cheapest is not None and untapped_mana(player) >= cheapest:
        return {}   # an instant or flash card I can pay for: a real hold
    for o in options:
        if not o.get("is_spell") and not o.get("is_land") and "Land" not in o.get("card", {}).get("type", ""):
            return {}   # an ability I could keep mana up for
    return {"pass_with_nothing_to_hold": 1.0}


MAX_HAND = 7
_NO_MAX_HAND = re.compile(r"\byou have no maximum hand size\b", re.IGNORECASE)


def discard_on_pass(player: dict, options: list[dict], phase: str, my_main: bool) -> dict[str, float]:
    """Passing my second main phase with more than 7 cards in hand while I could
    still play one: the extra cards get discarded at the end of my turn.
    Value: cards that would go, up to 3.

    Why (Adam 2026-12-28, Anhelo replay): Prime passed with 8 cards and a castable
    creature, then discarded one. The reward already counts discards (DISCARDED),
    but it lands on every choice of that turn, and nothing at the pass itself said
    "this pass costs a card". Learnable start, not a ban."""
    if not my_main or phase != "MAIN2":
        return {}
    hand = player.get("hand", [])
    extra = len(hand) - MAX_HAND
    if extra <= 0 or any(_NO_MAX_HAND.search(c.get("oracle", "") or "") for c in player.get("battlefield", [])):
        return {}
    if not any(o.get("is_spell") or o.get("is_land") for o in options):
        return {}   # nothing I could play from my hand: the discard can't be helped
    return {"pass_will_discard": float(min(extra, 3))}


def castable_engines(player: dict, exclude_id=None) -> list[tuple[dict, int]]:
    """Engines I could cast: spells in my hand, and my commanders waiting in
    the command zone (with the commander tax added). (card, mana I'd pay)."""
    have = colors.available(player)
    out = []
    for c in spells_in_hand(player) + commanders_waiting(player):
        if c.get("id") == exclude_id or "Instant" in c.get("type", "") or not commander.engine_types(c):
            continue
        if colors.castable_by(c, have):
            out.append((c, discounts.cost(c, player)))
    return out


def commanders_waiting(player: dict) -> list[dict]:
    return [c for c in player.get("command", []) if c.get("commander")]


def powers_up(first: dict, then: dict) -> bool:
    """Is ``then`` better cast after ``first``? Either ``first`` is an engine
    that ``then`` sets off, or ``first`` makes ``then`` cheaper."""
    if "Instant" not in first.get("type", "") and commander.feeds(then, commander.engine_types(first)):
        return True
    return bool(discounts.discount(then, [first]))


def combo_timing_features(option: dict, player: dict, my_main: bool) -> dict[str, float]:
    """Engine first, then the spells it powers up (Adam, 2026-12-07).

    An "engine" is a permanent whose text rewards spells I cast afterwards:
    "the first instant or sorcery spell you cast each turn has casualty 2",
    "whenever you cast a modal spell", "the second spell you cast each turn
    costs {2} less". Cast after the engine, a spell gets the bonus; cast
    before, the bonus is lost. Read from card text, never from card names.

    Since 2026-12-08 a card that makes another one cheaper counts too
    ("costs {2} less if you control a Wizard": the Wizard goes first), and
    all costs below are the discounted ones (discounts.py): Wizard's
    Lightning after a Wizard costs 1, so both can fit in one turn.

    engine_first_fits: this card is an engine, and after it I can still pay
      for a spell in my hand that it powers up, this turn.
    fuel_before_engine_fits: this spell would be powered up by an engine I
      could cast first (in hand or my commander), and both fit this turn.
    engine_early: this card is an engine; the spells it powers up don't fit
      after it this turn, but next turn they get the bonus.
    fuel_while_engine_waits: this spell would be powered up by an engine I
      can't cast together with it now, but could next turn.

    All four are learnable starting likes and dislikes (brain.py), not rules.
    """
    card = option.get("card", {})
    if not my_main or not option.get("is_spell"):
        return {}
    now = untapped_mana(player)
    later = mana_next_turn(player)
    cost = discounts.cost(card, player) + option.get("max_x", 0)
    others = [c for c in spells_in_hand(player) if c.get("id") != card.get("id")]
    feats: dict[str, float] = {}
    if "Instant" not in card.get("type", ""):
        fuel = [discounts.cost(c, player, (card,)) for c in others if powers_up(card, c)]
        if fuel and cost + min(fuel) <= now:
            feats["engine_first_fits"] = 1.0
        elif fuel and min(fuel) <= later:
            feats["engine_early"] = 1.0
    engines = [(e, paid) for e, paid in castable_engines(player, exclude_id=card.get("id")) if powers_up(e, card)]
    engines += [(e, discounts.cost(e, player)) for e in discount_enablers(card, player)
                if all(e is not x for x, _ in engines)]
    after = [paid + discounts.cost(card, player, (e,)) + option.get("max_x", 0) for e, paid in engines]
    if any(total <= now for total in after):
        feats["fuel_before_engine_fits"] = 1.0
    elif any(paid + discounts.cost(card, player, (e,)) <= later for e, paid in engines):  # not now, but next turn
        feats["fuel_while_engine_waits"] = 1.0
    return feats


def discount_enablers(spell: dict, player: dict) -> list[dict]:
    """Cards I could cast (hand, or my commander) that would make ``spell`` cheaper."""
    have = colors.available(player)
    return [c for c in spells_in_hand(player) + commanders_waiting(player)
            if c.get("id") != spell.get("id") and "Instant" not in c.get("type", "")
            and colors.castable_by(c, have) and discounts.enables(c, spell, player) > 0]


def discount_features(option: dict, player: dict, my_main: bool) -> dict[str, float]:
    """Discounts read from card text (discounts.py, Adam 2026-12-08).

    spell_discounted: this spell is cheaper right now, as a share of its
      full price (Wizard's Lightning with a Wizard out: 2/3). Forge already
      charges the lower price; this tells the Boy it's a good deal now.
    discount_enabler_first_fits: casting this card first makes a spell in my
      hand cheaper, and both fit in my mana this turn.
    discount_waits_for_enabler: this spell would be cheaper after a card I
      could cast first, and both would fit this turn: casting it now pays
      full price for nothing.

    Learnable starting guesses (brain.py), not rules.
    """
    card = option.get("card", {})
    if not option.get("is_spell"):
        return {}
    feats: dict[str, float] = {}
    full = discounts.full_cost(card)
    saved = full - discounts.cost(card, player)
    if saved > 0 and full:
        feats["spell_discounted"] = saved / full
    if not my_main:
        return feats
    now = untapped_mana(player)
    cost = discounts.cost(card, player) + option.get("max_x", 0)
    if "Instant" not in card.get("type", "") and any(
            discounts.enables(card, s, player) > 0 and cost + discounts.cost(s, player, (card,)) <= now
            for s in spells_in_hand(player) if s.get("id") != card.get("id")):
        feats["discount_enabler_first_fits"] = 1.0
    if any(discounts.cost(e, player) + discounts.cost(card, player, (e,)) + option.get("max_x", 0) <= now
           for e in discount_enablers(card, player)):
        feats["discount_waits_for_enabler"] = 1.0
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
    # X spells count with X=1 unless X=0 already sets something off (least_useful_cost).
    cost = {c.get("id"): least_useful_cost(c, player) for c in castable}
    needs_one_more = any(cost[c.get("id")] == now + 1 for c in castable) or any(
        is_instant_speed(i) and s.get("id") != i.get("id") and not is_instant_speed(s)
        and cost[s.get("id")] <= now < cost[s.get("id")] + cost[i.get("id")] <= now + 1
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


def mana_sources(player: dict) -> list[set[str]]:
    """My untapped mana sources right now, each as the colors it can make
    (an empty set = colorless only): lands, Treasures, rocks, and mana
    creatures that can tap. Rough: a source that makes two mana counts once."""
    return [colors.useful_colors(c, player) for c in player.get("battlefield", [])
            if makes_mana(c) and not c.get("tapped")
            and not ("Creature" in c.get("type", "") and c.get("sick"))]


def can_pay(card: dict, sources: list[set[str]], amount: int) -> bool:
    """Could these sources pay ``amount`` mana, including every colored
    symbol of the card's cost, each from its own source?"""
    pips = colors.pips(card.get("cost"))
    if amount > len(sources) or len(pips) > len(sources):
        return False
    # Match each colored symbol to a different source (a small matching,
    # tried the simple way: a hand rarely has more than a few symbols).
    owner: dict[int, int] = {}

    def place(i: int, seen: set[int]) -> bool:
        for s, cols in enumerate(sources):
            if s in seen or not (pips[i] & cols):
                continue
            seen.add(s)
            if s not in owner or place(owner[s], seen):
                owner[s] = i
                return True
        return False

    return all(place(i, set()) for i in range(len(pips)))


def castable_now(player: dict, sources: list[set[str]]) -> list[dict]:
    """Spells in my hand and commanders in the command zone that these
    sources could pay for (discounts included, X spells with X=1 unless
    X=0 already sets something off: least_useful_cost)."""
    return [c for c in spells_in_hand(player) + commanders_waiting(player)
            if can_pay(c, sources, discounts.cost(c, player) + least_useful_cost(c, player) - c.get("cmc", 0))]


def land_unlocks(land: dict, player: dict) -> dict[str, float]:
    """Does this land drop let me cast something this turn I couldn't before?

    The Nelly Borca replay (2026-12-08): with a hand of red cards, Prime
    played a land that only makes colorless mana instead of its Mountain,
    and then could cast nothing. Counts my untapped mana sources this turn
    (lands, Treasures, rocks, mana creatures), with their colors, and
    compares what I can pay for with and without the new land.

    land_unlocks_play: how many more spells (my commander included) I could
      cast this turn with this land than without it; 1/3 per spell, max 1.
      A land that enters tapped unlocks nothing this turn.
    land_unlocks_commander: one of those is my commander.

    Learnable starting likes (brain.py), not rules.
    """
    if slow_land(land):
        return {}
    sources = mana_sources(player)
    before = {c.get("id") for c in castable_now(player, sources)}
    after = [c for c in castable_now(player, sources + [colors.useful_colors(land, player)])
             if c.get("id") not in before]
    if not after:
        return {}
    feats = {"land_unlocks_play": min(len(after), 3) / 3}
    if any(c.get("commander") for c in after):
        feats["land_unlocks_commander"] = 1.0
    return feats


# "Search your library for a basic Forest, Island, or Mountain card" (Bountiful
# Landscape), "... for a basic land card" (Evolving Wilds, Myriad Landscape).
_SEARCH = re.compile(r"search your library for (.*?)\bcards?\b", re.I)
BASIC_TYPES = {"Plains": "W", "Island": "U", "Swamp": "B", "Mountain": "R", "Forest": "G"}


def fetch_colors(option: dict, player: dict) -> set[str]:
    """Colors a land's "sacrifice it: search for a land" ability could bring
    (empty if it isn't such an ability). Named basic types give their colors;
    "a basic land card" can be any color of my deck."""
    card = option.get("card", {})
    if not option.get("is_ability") or not colors.is_land(card):
        return set()
    text = option.get("description", "") or ""
    if not _SEARCH.search(text):
        text = card.get("oracle", "") or ""
    m = _SEARCH.search(text)
    if not m or not ("land" in m.group(1).lower() or any(t in m.group(1) for t in BASIC_TYPES)):
        return set()
    named = {c for t, c in BASIC_TYPES.items() if t in m.group(1)}
    return named or colors.identity(player) or set(colors.COLORS)


def fetch_features(option: dict, player: dict) -> dict[str, float]:
    """Cracking a fetch land: does it bring a color I'm missing?

    The Riku replay (Adam's notes, 2026-12-28): Riku kept Bountiful Landscape
    as a colorless land all game while his deck, commander included, needed
    red. Prime knew "this land drop makes a new color" (land_new_color) but
    nothing about fetch abilities, and has learned to dislike land abilities
    in general.

    fetch_new_color: the fetch can bring a color my cards need and I can't
      make yet, not even with the lands in my hand.
    fetch_unlocks_commander: one of those colors is in my waiting
      commander's cost.

    Learnable starting likes (brain.py), not rules.
    """
    can = fetch_colors(option, player)
    if not can:
        return {}
    # Lands in my hand count as mine: they come with my next land drops.
    new = can & colors.missing(colors.with_hand_lands(player))
    if not new:
        return {}
    feats = {"fetch_new_color": 1.0}
    if any(pip & new for c in commanders_waiting(player) for pip in colors.pips(c.get("cost"))):
        feats["fetch_unlocks_commander"] = 1.0
    return feats
