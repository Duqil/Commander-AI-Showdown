"""Scry: keep a card on top of my library, or send it to the bottom?

Forge handover step 5, scry first (Adam, 2026-12-18). Forge's AI decides by
the card's front face only: Riku, stuck on two lands with none in hand,
scried away Vastwood Fortification, whose back face is a land (Adam's replay
notes, 2026-12-16). A Boy whose brain has a "scry" share in
forge_hint_dropout decides himself, one card at a time, with Forge's pick as
a hint ("forge_suggested") that gets hidden more and more, like the other
handover steps.

Each card is a choice between two options, "keep on top" and "bottom".
The inputs say what the card would do for me right now, never its name:

  scry_land                 a land, on either face
  scry_land_when_short      ... and I have few lands (1.0 with none, 0 at 5+)
  scry_land_none_in_hand    ... and no land in my hand to play next
  scry_land_flooded         ... but I already have plenty (2+ in hand, or 7+ out)
  scry_land_new_color       ... and it makes a color my cards need and I lack
  scry_spell_castable       a spell I could cast soon (my colors, cost <= lands + 1)
  scry_spell_expensive      how far a spell's cost is above what I can pay soon
  scry_spell_cmc            a spell's mana value (big = late game card)

plus the card's memory/text features (cards.py) under the verb "scry". All
are learnable; the starting values (brain.py) only say what a player would
think first: lands are gold when short, dead when flooded.
"""

from __future__ import annotations

from showdown.boys import cards, colors, threat

Features = dict[str, float]


def _flag(b: bool) -> float:
    return 1.0 if b else 0.0


def scry_options(card: dict, decision: dict) -> list[Features]:
    """[keep on top, bottom] for one looked-at card."""
    state = decision["state"]
    me = threat.me(state)
    in_play = [c for c in me.get("battlefield", []) if colors.is_land(c)]
    in_hand = [c for c in me.get("hand", []) if colors.land_either_face(c)]
    my_lands = len(in_play) + len(in_hand)
    short = max(0, 5 - my_lands) / 5
    missing = colors.missing(me)
    reachable = colors.available(me) | set().union(*(colors.produces(c) for c in in_hand), set())
    suggested = set(decision.get("suggested", []))

    keep: Features = {"scry_keep": 1.0, "forge_suggested": _flag(card["index"] in suggested)}
    if colors.land_either_face(card):
        keep["scry_land"] = 1.0
        keep["scry_land_when_short"] = short
        keep["scry_land_none_in_hand"] = _flag(not in_hand)
        keep["scry_land_flooded"] = _flag(len(in_hand) >= 2 or len(in_play) >= 7)
        keep["scry_land_new_color"] = _flag(bool(colors.produces(card) & missing))
    else:
        cmc = card.get("cmc", 0)
        keep["scry_spell_castable"] = _flag(colors.castable_by(card, reachable) and cmc <= len(in_play) + 1)
        keep["scry_spell_expensive"] = max(0, cmc - (len(in_play) + 1)) / 5
        keep["scry_spell_cmc"] = cmc / 7
    keep.update(cards.features("scry", card, state))
    bottom: Features = {"scry_bottom": 1.0, "forge_suggested": _flag(card["index"] not in suggested)}
    return [keep, bottom]
