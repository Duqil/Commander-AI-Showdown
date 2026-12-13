"""What a bounce really takes away (Adam 2026-12-13).

"Return target creature to its owner's hand" looks small: the owner just
casts it again. Forge's look-ahead (WhatIf.java) scores it that way: the
creature leaves the board and one card comes back to a hand. But a bounce
often takes away more than that, and the look-ahead can't see it:

  * a token stops existing when it leaves the battlefield: gone for good,
  * counters on it (+1/+1, loyalty...) are lost,
  * auras on it fall off and go to the graveyard (the owner's own auras),
  * a commander costs 2 more to cast again (commander tax).

And one thing goes the other way: MY aura on their creature (a Pacifism)
comes back to... nothing, it falls off too, which frees their creature.

bounce_value: the most extra a bounce spell could take away right now, from
the best target it can reach (0 when no target is worth more than its card).
Read from rules text only ("bounces" fact + a target that isn't mine), no
card names. A learnable input: it starts liked, and training moves it.
"""

from __future__ import annotations

import re

from showdown.boys import facts, removal, threat
from showdown.deals import removes

TOKEN = 1.0          # a token: gone for good
COUNTERS_FULL = 4    # this many counters count as 1.0
AURA = 0.5           # each of its owner's auras that falls off
MY_AURA = -0.5       # each of MY auras on it (that bounce frees their card)
COMMANDER = 0.5      # +2 commander tax to cast it again
CAP = 2.0

_KINDS = ("creature", "artifact", "enchantment", "planeswalker", "permanent")


def is_bounce_spell(option: dict) -> bool:
    """A spell that returns an opponent's permanent to its owner's hand."""
    card = option.get("card", {}) or {}
    if not option.get("is_spell"):
        return False
    text = card.get("oracle", "") or ""
    return "bounces" in facts.facts(card) and removes(text)


def reach(card: dict) -> set[str]:
    """Which kinds of permanent the bounce can aim at (creature if unclear)."""
    text = facts.clean_text(card.get("name", ""), card.get("oracle", "") or "")
    m = removal._TARGET.search(text)
    kinds = set(re.findall("|".join(_KINDS), m.group(1))) if m else set()
    return kinds or {"creature"}


def fits(target: dict, kinds: set[str]) -> bool:
    types = (target.get("type") or "").lower()
    if "land" in types.split() and "permanent" in kinds:
        return False
    return "permanent" in kinds or any(k in types for k in kinds)


def extra_value(target: dict, me: str, board: list[dict]) -> float:
    """What bouncing ``target`` takes away beyond "a card back in hand"."""
    value = 0.0
    if target.get("token"):
        value += TOKEN
    counters = sum(n for n in (target.get("counters") or {}).values() if isinstance(n, (int, float)) and n > 0)
    value += min(1.0, counters / COUNTERS_FULL)
    if target.get("commander"):
        value += COMMANDER
    for aura in board:
        if aura.get("attached_to") != target.get("id") or "Aura" not in (aura.get("type") or ""):
            continue
        value += MY_AURA if aura.get("controller") == me else AURA
    return max(0.0, min(CAP, value))


def bounce_value(option: dict, state: dict) -> float:
    """The best extra value among the opponents' permanents this bounce can hit."""
    if not is_bounce_spell(option):
        return 0.0
    kinds = reach(option["card"])
    me = state.get("you")
    board = [c for p in state.get("players", []) for c in p.get("battlefield", [])]
    best = 0.0
    for p in threat.opponents(state):
        for c in p.get("battlefield", []):
            if fits(c, kinds):
                best = max(best, extra_value(c, me, board))
    return best


def play_features(option: dict, state: dict) -> dict[str, float]:
    value = bounce_value(option, state)
    return {"bounce_value": value} if value else {}
