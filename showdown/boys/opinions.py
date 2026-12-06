"""How does a Boy feel about the cards in a deck?

    python -m showdown.boys.opinions "Kaiba Prime" kuja
    python -m showdown.boys.opinions "Kaiba Prime" zuko --verb attack

For every card in the deck it prints the Boy's learned opinion about casting
it (or attacking with it, picking it from a search...), in two parts:

    from text   what the card's rules text says, learned from every card with
                the same facts (facts.py). For a card he has never seen, this
                is his whole starting guess.
    own         what he learned about this very card (card memory, cards.py)

and their sum. 0 means "no opinion": his general rules decide on their own.
For scale, his general weights (in the brain file) are mostly between 1 and 6.

It reads the card text from Forge's card files, so Forge must be set up
(scripts/setup_forge.sh). It only reads the brain; nothing is changed.
"""

from __future__ import annotations

import argparse
import re

from showdown.boys import cards, facts, storage
from showdown.decks.convert import card_texts

DECKS_DIR = storage.REPO_ROOT / "decks" / "forge"


def mana_value(cost: str) -> int:
    """Forge's "ManaCost:2 B R" -> 4. X counts as 0, hybrid as 1."""
    return sum(int(p) if p.isdigit() else 0 if p == "X" else 1 for p in cost.split() if p != "no")


def card_info(names: set[str]) -> dict[str, dict]:
    """name -> the card dict the bridge would send (name, type, cmc, oracle, power, toughness)."""
    out: dict[str, dict] = {}
    for text in card_texts():
        front = text.split("\nALTERNATE")[0]
        m = re.search(r"^Name:(.*)$", front, re.M)
        if not m:
            continue
        name = m.group(1).strip()
        match = name if name in names else next((n for n in names if n.split(" // ")[0] == name), None)
        if match is None:
            continue

        def field(key: str) -> str:
            f = re.search(rf"^{key}:(.*)$", front, re.M)
            return f.group(1).strip() if f else ""
        card = {"name": name, "type": field("Types"), "cmc": mana_value(field("ManaCost")),
                "oracle": field("Oracle")}
        pt = field("PT")
        if "/" in pt:
            p, t = pt.split("/", 1)
            card["power"] = int(p) if p.lstrip("-").isdigit() else 0
            card["toughness"] = int(t) if t.lstrip("-").isdigit() else 0
        out[match] = card
    return out


def deck_names(deck: str) -> list[str]:
    names = []
    for line in (DECKS_DIR / f"{deck}.dck").read_text(encoding="utf-8").splitlines():
        m = re.match(r"\d+ (.+?)(\|.*)?$", line.strip())
        if m and m.group(1) not in names:
            names.append(m.group(1))
    return names


KIND_OF_VERB = {"cast": "play", "use": "play", "cast_combat": "play", "cast_respond": "play",
                "cast_their_turn": "play", "attack": "attack", "hurt": "target", "help": "target",
                "pick": "pick_card"}


def opinions(brain, deck: str, verb: str = "cast") -> list[tuple[str, float, float, list[str]]]:
    """(card, from text, own, its facts) for every non-land card of the deck."""
    w = brain.weights.get(KIND_OF_VERB[verb], {})
    info = card_info(set(deck_names(deck)))
    rows = []
    for name in deck_names(deck):
        card = info.get(name)
        if card is None or "Land" in card["type"].split():
            continue
        if verb == "attack" and "Creature" not in card["type"]:
            continue
        fs = facts.features(verb, card)
        from_text = sum(w.get(k, 0.0) for k in fs)
        own = w.get(f"{cards.PREFIX}{verb.split('_')[0]}:{cards.slug(name)}", 0.0)
        rows.append((name, from_text, own, list(facts.facts(card))))
    return rows


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("boy", help='e.g. "Kaiba Prime"')
    ap.add_argument("deck", help="a deck file name in decks/forge, e.g. kuja")
    ap.add_argument("--verb", default="cast", choices=sorted(KIND_OF_VERB))
    ap.add_argument("--facts", action="store_true", help="also list each card's facts")
    args = ap.parse_args()
    brain = storage.load_brain(args.boy)
    if not brain.card_memory:
        print(f"{args.boy} has no card memory, so no card opinions.")
        return
    rows = sorted(opinions(brain, args.deck, args.verb), key=lambda r: -(r[1] + r[2]))
    print(f"{args.boy} about {args.verb!r} with the cards of {args.deck} (best first)")
    print(f"{'card':40s} {'from text':>9s} {'own':>7s} {'total':>7s}")
    for name, from_text, own, fs in rows:
        print(f"{name[:40]:40s} {from_text:9.2f} {own:7.2f} {from_text + own:7.2f}"
              + (f"   {', '.join(fs)}" if args.facts else ""))
    known = [k for k in brain.weights.get(KIND_OF_VERB[args.verb], {}) if k.startswith(f"{facts.PREFIX}{args.verb}:")]
    if not known:
        print("\n(No card-text facts learned yet: 'from text' fills in as he trains.)")


if __name__ == "__main__":
    main()
