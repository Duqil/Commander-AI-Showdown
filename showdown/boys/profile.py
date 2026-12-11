"""A deck profile: what my deck as a whole wants, read from its card text.

    python -m showdown.boys.profile zethi anhelo zidane

A Boy only ever sees the cards in front of him. Some choices depend on the
whole deck, though: "target player mills four cards" is good on myself when my
deck plays cards from the graveyard (Zethi exiles instants from her graveyard),
and bad when it doesn't (Zidane). So at the start of a game the Boy reads his
own decklist once (he knows his own deck, just not its order) and sums it up
in a few numbers between 0 and 1:

    graveyard_use   how much my cards use my own graveyard
    graveyard_fuel  how much of my deck is what those cards want there
                    (instants, creatures, any card...)
    self_mill       how much my cards fill my graveyard themselves
    exile_use       how much my cards play from exile (or count exiled cards)
    instants, creatures   share of the deck (for contrast)

My commander counts like COMMANDER_WEIGHT cards, since it's there every game.
Nothing here is about a named card: only rules text, the same way facts.py
reads it. Reading a deck takes a few milliseconds and is kept per deck, so it
costs nothing next to a game.

The numbers are only *inputs*. How much each one matters is learned, across all
decks, so a new graveyard deck gets help from what the old ones taught.
"""

from __future__ import annotations

import argparse
import re
from functools import lru_cache
from pathlib import Path

from showdown.boys import facts

COMMANDER_WEIGHT = 8   # the commander counts like this many cards
# A sum this big counts as "a lot" (1.0). About 16 cards (or the commander +
# 2) that use the graveyard is a real graveyard deck; Zethi's commander + 6
# cards is close to full.
FULL = 16.0

# Cards that USE my own graveyard. Each pattern is rules text in lower case
# ("~" is the card's own name, reminder text removed: facts.clean_text).
GRAVEYARD_USE = [
    r"from your graveyard",
    r"in your graveyard",
    r"cards? (?:in|from) graveyards?",          # "cast ... from a graveyard"
    r"^(?:flashback|escape|jump-start|retrace|delve|disturb|unearth|embalm|eternalize|"
    r"aftermath|scavenge|encore|dredge|mayhem)\b",
    r"\b(?:delirium|threshold|undergrowth)\b",
]
# Cards that put my own cards into my graveyard (mill myself, surveil, loot).
SELF_MILL = [
    r"(?<!target player )(?<!opponent )(?<!each player )\byou mill\b",
    r"^mill \w+ cards?",
    r"\bsurveil\b",
    r"\bdraw (?:a|two|three) cards?,? then discard",
    r"\bdiscard (?:a|two) cards?, then draw",
    r"\btarget player mills\b",               # can aim at myself
    r"\beach player mills\b",
]
# Cards that play from exile, or care about cards I exiled.
EXILE_USE = [
    r"(?:cast|play)[^.]*from exile",
    r"exiled (?:card|cards|with ~)[^.]*(?:you may (?:cast|play)|copy|copies)",
    r"(?:with|has) an? \w+ counter on it[^.]*(?:cast|copy)",   # "exiled card with a kick counter"
    r"copy each exiled card",
    r"^(?:foretell|plot|suspend)\b",
    r"\bexile the top[^.]*(?:you may (?:cast|play)|until)",
]
FUEL_KINDS = {             # "instant card from your graveyard" -> the deck wants instants there
    "instant": r"instant",
    "sorcery": r"sorcery",
    "creature": r"creature",
    "artifact": r"artifact",
    "enchantment": r"enchantment",
    "land": r"land",
    "planeswalker": r"planeswalker",
    "saga": r"saga",
    "permanent": r"permanent",
}
PERMANENT_TYPES = ("creature", "artifact", "enchantment", "land", "planeswalker", "battle")
# Cards that only want THEMSELVES in the graveyard (flashback, "return ~ from
# your graveyard"): one milled card in a hundred is the right one.
_SELF_ONLY = [
    r"^(?:flashback|jump-start|retrace|unearth|disturb|embalm|eternalize|aftermath|"
    r"scavenge|encore|dredge|mayhem)\b",
    r"(?:return|cast|put) ~[^.]*from your graveyard",
    r"~ is in your graveyard",
]
_TYPE_WORDS = "instant|sorcery|creature|artifact|enchantment|land|planeswalker|saga|permanent"
_FUEL = re.compile(rf"\b((?:{_TYPE_WORDS})"
                   rf"(?:(?:,| or| and|, or) (?:{_TYPE_WORDS}))*)"
                   r"(?: and/or \w+)? cards?[^.]*(?:from|in) your graveyard")


def _hits(text: str, patterns: list[str]) -> bool:
    return any(re.search(p, text, re.M) for p in patterns)


def card_kinds(type_line: str) -> set[str]:
    t = type_line.lower()
    kinds = {k for k in FUEL_KINDS if k in t}
    if any(p in t for p in PERMANENT_TYPES):
        kinds.add("permanent")
    return kinds


def profile_of(cards: list[dict], commanders: set[str]) -> dict:
    """The deck profile, plus which cards counted (for checking by eye).

    cards: one dict per card in the deck (name, type, oracle), as the bridge
    sends them. commanders: the commander names.
    """
    use = mill = exile = 0.0
    wants: dict[str, float] = {}
    why: dict[str, list[str]] = {"graveyard_use": [], "self_mill": [], "exile_use": []}
    nonland = [c for c in cards if "Land" not in c.get("type", "").split()]
    for card in cards:
        name = card["name"]
        text = facts.clean_text(name, card.get("oracle", ""))
        weight = COMMANDER_WEIGHT if name in commanders else 1.0
        label = f"{name} (commander)" if name in commanders else name
        if _hits(text, GRAVEYARD_USE):
            use += weight
            why["graveyard_use"].append(label)
            kinds = set()
            for m in _FUEL.finditer(text):
                kinds |= {k for k, rx in FUEL_KINDS.items() if re.search(rx, m.group(1))}
            if not kinds and _hits(text, _SELF_ONLY):
                kinds = {"self"}
            for k in kinds or {"any"}:
                wants[k] = wants.get(k, 0.0) + weight
        if _hits(text, SELF_MILL):
            mill += weight
            why["self_mill"].append(label)
        if _hits(text, EXILE_USE):
            exile += weight
            why["exile_use"].append(label)

    # What a milled card is worth: the share of the deck that is what my
    # graveyard cards want, weighted by how many of them want it.
    size = max(len(cards), 1)
    total_want = sum(wants.values())
    fuel = 0.0
    for kind, w in wants.items():
        share = 1.0 if kind == "any" else 1 / size if kind == "self" else sum(kind in card_kinds(c.get("type", "")) for c in cards) / size
        fuel += share * w / total_want if total_want else 0.0
    return {
        "graveyard_use": min(use / FULL, 1.0),
        "graveyard_fuel": round(fuel, 3),
        "self_mill": min(mill / FULL, 1.0),
        "exile_use": min(exile / FULL, 1.0),
        # What filling my graveyard is worth to me, all in one: lots of cards
        # that use it AND the milled cards are likely what they want.
        "self_mill_value": round(min(use / FULL, 1.0) * fuel, 3),
        "instants": sum("instant" in card_kinds(c.get("type", "")) for c in nonland) / size,
        "creatures": sum("creature" in card_kinds(c.get("type", "")) for c in nonland) / size,
        "wants_in_graveyard": {k: round(v, 1) for k, v in sorted(wants.items(), key=lambda kv: -kv[1])},
        "why": why,
    }


# ---------------------------------------------------------------------------
# Reading a deck file (decks/forge/*.dck) with Forge's card text
# ---------------------------------------------------------------------------

def read_deck(path: Path) -> tuple[list[str], set[str]]:
    """(every card name, the commander names) from a Forge .dck file."""
    names, commanders, section = [], set(), ""
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line.startswith("["):
            section = line.lower()
            continue
        m = re.match(r"(\d+) (.+?)(\|.*)?$", line)
        if not m:
            continue
        names += [m.group(2)] * int(m.group(1))
        if section == "[commander]":
            commanders.add(m.group(2))
    return names, commanders


@lru_cache(maxsize=64)
def deck_profile(path: str) -> dict:
    """The profile of one deck file, worked out once and kept."""
    from showdown.boys.opinions import card_info   # needs Forge's card files
    names, commanders = read_deck(Path(path))
    info = card_info(set(names))
    cards = [info[n] for n in names if n in info]
    if not cards:
        raise ValueError(f"no card text for {path} (is Forge set up?)")
    return profile_of(cards, commanders)


def main() -> None:
    from showdown.boys.opinions import DECKS_DIR
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("decks", nargs="+", help="deck file names in decks/forge, e.g. zethi")
    ap.add_argument("--why", action="store_true", help="list the cards behind each number")
    args = ap.parse_args()
    for deck in args.decks:
        p = deck_profile(str(DECKS_DIR / f"{deck}.dck"))
        print(f"\n{deck}")
        for key in ("graveyard_use", "graveyard_fuel", "self_mill_value", "self_mill", "exile_use", "instants", "creatures"):
            print(f"  {key:15} {p[key]:.2f}")
        print(f"  wants in graveyard: {p['wants_in_graveyard'] or 'nothing'}")
        if args.why:
            for key, names in p["why"].items():
                print(f"  {key}: {', '.join(names) or '-'}")


if __name__ == "__main__":
    main()
