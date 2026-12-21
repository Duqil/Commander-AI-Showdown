"""Discard: which card from my hand goes to the graveyard?

Forge handover step 4, discards (Adam, 2026-12-21). Until now Forge's AI
picked every discard: a "discard a card" effect, a looter, or the hand-size
limit at the end of my turn. A Boy whose brain has a "discard" share in
forge_hint_dropout picks himself, one card at a time, with Forge's pick as a
hint ("forge_suggested") that gets hidden more and more, like the other
handover steps. With no "discard" share Forge keeps deciding, so this code
does nothing until it's switched on in the brain file.

Each option is one card from my hand, "throw this one away". The inputs say
what the card would do for me now, never its name:

  discard_land               a land, on either face
  discard_land_when_short    ... and I have few lands (1.0 with none, 0 at 5+)
  discard_land_flooded       ... and I already have plenty (2+ in hand, or 7+ out)
  discard_land_new_color     ... and it makes a color my cards need and I lack
  discard_spell_castable     a spell I could cast soon (my colors, cost <= lands + 1)
  discard_spell_expensive    how far a spell's cost is above what I can pay soon
  discard_spell_cmc          a spell's mana value
  discard_commander          my commander, back in my hand
  discard_graveyard_wanted   my deck uses its graveyard (deck profile, profile.py)
                             and this card is the kind it wants there
  discard_commander_graveyard_deck  my commander, in such a deck (Reanimator:
                             a commander in the graveyard can come back cheaply)

plus the card's memory/text features (cards.py) under the verb "discard", so
a card that likes the graveyard (flashback, madness, reanimation fodder) can
learn to be a good discard. All learnable; the starting values (brain.py)
only say what a player would think first: keep lands when short, throw away
extra lands when flooded and spells I can't pay for.
"""

from __future__ import annotations

from showdown.boys import cards, colors, profile, threat

Features = dict[str, float]


def _flag(b: bool) -> float:
    return 1.0 if b else 0.0


def graveyard_wanted(card: dict, prof: dict | None) -> float:
    """0-1: how much my deck wants this card in my graveyard. graveyard_use
    when the card is a kind my graveyard cards ask for (or they take any
    card), else 0. Only rules text, never a card name (profile.py)."""
    if not prof:
        return 0.0
    wants = prof.get("wants_in_graveyard") or {}
    kinds = profile.card_kinds(card.get("type", ""))
    if "any" in wants or kinds & set(wants):
        return float(prof.get("graveyard_use", 0.0))
    return 0.0


def discard_options(cands: list[dict], decision: dict) -> list[Features]:
    """One option per card still in the running: "discard this one"."""
    state = decision["state"]
    me = threat.me(state)
    in_play = [c for c in me.get("battlefield", []) if colors.is_land(c)]
    in_hand = [c for c in me.get("hand", []) if colors.land_either_face(c)]
    my_lands = len(in_play) + len(in_hand)
    short = max(0, 5 - my_lands) / 5
    flooded = len(in_hand) >= 2 or len(in_play) >= 7
    missing = colors.missing(me)
    reachable = colors.available(me) | set().union(*(colors.produces(c) for c in in_hand), set())
    suggested = set(decision.get("suggested", []))

    options = []
    for card in cands:
        o: Features = {"discard": 1.0, "forge_suggested": _flag(card["index"] in suggested)}
        wanted = graveyard_wanted(card, decision.get("deck_profile"))
        if wanted:
            o["discard_graveyard_wanted"] = wanted
        if card.get("commander"):
            o["discard_commander"] = 1.0
            if wanted:
                o["discard_commander_graveyard_deck"] = wanted
        if colors.land_either_face(card):
            o["discard_land"] = 1.0
            o["discard_land_when_short"] = short
            o["discard_land_flooded"] = _flag(flooded)
            o["discard_land_new_color"] = _flag(bool(colors.produces(card) & missing))
        else:
            cmc = card.get("cmc", 0)
            o["discard_spell_castable"] = _flag(colors.castable_by(card, reachable) and cmc <= len(in_play) + 1)
            o["discard_spell_expensive"] = max(0, cmc - (len(in_play) + 1)) / 5
            o["discard_spell_cmc"] = cmc / 7
        o.update(cards.features("discard", card, state))
        options.append(o)
    return options
