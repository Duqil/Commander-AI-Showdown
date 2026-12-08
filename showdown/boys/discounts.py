"""Cheaper spells: "this spell costs {2} less if you control a Wizard".

Some cards get cheaper when the right permanent is on my side:

    Wizard's Lightning   "This spell costs {2} less to cast if you control a Wizard."
    many artifacts       "This spell costs {1} less to cast for each artifact you control."
    Nahiri               "Affinity for Equipment" ({1} less for each Equipment)
    Goblin Electromancer "Instant and sorcery spells you cast cost {1} less to cast."

Forge already charges the lower price when the discount is live. What the
Boys didn't see is the *order*: in a Kuja replay (2026-12-08) Prime cast
Wizard's Lightning for 3 mana, while casting The Destined Black Mage (a
Wizard) first would have made the Lightning cost 1, and fit both in the
same turn.

Everything here is read from rules text and type lines, never from card
names, so a new deck's discounts work the same way. Amounts are rough (a
discount only lowers the generic part of a cost, nothing else), which is
good enough to learn from.
"""

from __future__ import annotations

import re

from showdown.boys import colors

# "This spell costs {2} less to cast if you control a Wizard."
_IF_CONTROL = re.compile(r"this spell costs \{(\d+)\} less to cast if you control (?:a|an|another|one or more) ([a-z' -]+?)[.,]", re.I)
# "This spell costs {1} less to cast for each artifact you control."
_FOR_EACH = re.compile(r"this spell costs \{(\d+)\} less to cast for each ([a-z' -]+?) you control", re.I)
# "Affinity for artifacts": {1} less for each one.
_AFFINITY = re.compile(r"affinity for (\w+)", re.I)
# On a permanent: "Instant and sorcery spells you cast cost {1} less to cast."
_REDUCER = re.compile(r"(?:^|[.\n]\s*)([a-z ,-]+?) spells you cast cost \{(\d+)\} less to cast", re.I)
# "Each spell you cast that's red or green costs {1} less to cast."
_REDUCER_THATS = re.compile(r"each spell you cast that's ([a-z ,-]+?) costs \{(\d+)\} less to cast", re.I)
COLOR_WORDS = {"white": "W", "blue": "U", "black": "B", "red": "R", "green": "G"}


def _singular(word: str) -> str:
    word = word.lower().strip()
    return word[:-1] if word.endswith("s") and not word.endswith("ss") else word


def _is_a(permanent: dict, words: str) -> bool:
    """Is this permanent a "Wizard" / an "artifact creature"? Every word of
    the phrase must be in its type line ("legendary creature" needs both)."""
    ctype = permanent.get("type", "").lower()
    parts = [_singular(w) for w in words.split()]
    return bool(parts) and all(p in ctype for p in parts)


def _spell_matches(spell: dict, kinds: str) -> bool:
    """Does "instant and sorcery" / "noncreature" / "artifact" describe this spell?"""
    ctype = spell.get("type", "").lower()
    for kind in re.split(r",\s*|\s+and\s+|\s+or\s+", kinds.lower()):
        kind = _singular(kind.replace("spell", "").strip())
        if not kind:
            continue
        if kind in COLOR_WORDS:  # "Red spells you cast": a {R} in its cost
            if any(COLOR_WORDS[kind] in pip for pip in colors.pips(spell.get("cost"))):
                return True
        elif kind == "noncreature":
            if "creature" not in ctype and "land" not in ctype:
                return True
        elif all(_singular(w) in ctype for w in kind.split()):
            return True
    return False


def reducer_amounts(permanent: dict) -> list[tuple[str, int]]:
    """What a permanent makes cheaper: [("instant and sorcery", 1)]."""
    text = permanent.get("oracle") or ""
    return [(m.group(1).strip(), int(m.group(2))) for pattern in (_REDUCER, _REDUCER_THATS)
            for m in pattern.finditer(text)]


def discount(spell: dict, board: list[dict]) -> int:
    """How much less this spell costs with these permanents on my side."""
    text = spell.get("oracle") or ""
    total = 0
    for m in _IF_CONTROL.finditer(text):
        if any(_is_a(p, m.group(2)) for p in board if p.get("id") != spell.get("id")):
            total += int(m.group(1))
    each = list(_FOR_EACH.finditer(text))
    for m in each:
        total += int(m.group(1)) * sum(1 for p in board if p.get("id") != spell.get("id") and _is_a(p, m.group(2)))
    if not each:  # "Affinity for X" without its reminder text (which the line above reads)
        for m in _AFFINITY.finditer(text):
            total += sum(1 for p in board if _is_a(p, m.group(1)))
    for p in board:
        if p.get("id") == spell.get("id"):
            continue
        for kinds, amount in reducer_amounts(p):
            if _spell_matches(spell, kinds):
                total += amount
    return total


def full_cost(spell: dict) -> int:
    """Printed mana value, plus the commander tax for a commander."""
    return (spell.get("cmc", 0) or 0) + (spell.get("commander_tax", 0) or 0)


def cost(spell: dict, player: dict, extra: tuple[dict, ...] = ()) -> int:
    """What the spell would cost me, with my battlefield (plus ``extra``,
    cards I pretend are already out, e.g. an enabler I cast first).
    A discount only lowers the generic part: colored symbols stay."""
    full = full_cost(spell)
    floor = len(colors.pips(spell.get("cost")))
    return max(min(floor, full), full - discount(spell, list(player.get("battlefield", [])) + list(extra)))


def enables(enabler: dict, spell: dict, player: dict) -> int:
    """How much cheaper ``spell`` gets if ``enabler`` joins my battlefield."""
    if enabler.get("id") == spell.get("id") or colors.is_land(enabler):
        return 0
    return cost(spell, player) - cost(spell, player, (enabler,))
