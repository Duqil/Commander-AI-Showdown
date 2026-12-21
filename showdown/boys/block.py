"""Blocking: which of my creatures blocks which attacker?

Forge handover step 3, blocking (Adam, 2026-12-21). Until now Forge's AI
declared all of my blocks. A Boy whose brain has a "block" share in
forge_hint_dropout blocks himself, with Forge's blocks as a hint
("forge_suggested") that gets hidden more and more, like the other handover
steps. With no "block" share Forge keeps deciding, so this code does nothing
until it's switched on in the brain file.

The Boy goes through the creatures attacking him, biggest first, and for each
one picks "no block" or one of his creatures that can still block it. (No
double blocks yet: Forge still does those when the Boy doesn't decide. An
attacker with menace needs two blockers, so for now it only gets "no block".)
The inputs say how the fight would go, never a card name:

  block_kills_attacker     my blocker deals lethal damage to it
  block_blocker_dies       it deals lethal damage to my blocker
  block_chump              my blocker dies and the attacker lives
  block_free               nobody dies (a wall, a big blocker)
  block_blocker_value      what my blocker is worth when it dies (mana value)
  block_blocker_commander  my blocker is my commander
  block_attacker_commander the attacker is a commander (commander damage)
  block_saves              share of my life this block saves
  block_none_damage        "no block": share of my life it takes
  block_none_lethal        "no block": all unblocked damage would kill me

plus the blocker's memory/text features (cards.py) under the verb "block".
All learnable; the starting values (brain.py) only say what a player would
think first: good trades are good, chump blocks only when the damage hurts,
never let lethal through.
"""

from __future__ import annotations

from showdown.boys import cards, threat

Features = dict[str, float]


def _on_table(state: dict) -> dict[int, dict]:
    out = {}
    for p in state.get("players", []):
        for c in p.get("battlefield", []):
            if "id" in c:
                out[c["id"]] = c
    return out


def _kw(card: dict, table: dict[int, dict]) -> set[str]:
    full = table.get(card.get("id"), card)
    return {k.lower() for k in full.get("keywords", [])}


def _lethal(power: int, deathtouch: bool, target: dict, target_kw: set[str]) -> bool:
    if power <= 0 or "indestructible" in target_kw:
        return False
    return deathtouch or power >= target.get("toughness", 0) - target.get("damage", 0)


def fight(attacker: dict, blocker: dict, table: dict[int, dict]) -> tuple[bool, bool]:
    """(attacker dies, blocker dies) if this one blocks that one alone."""
    a_kw, b_kw = _kw(attacker, table), _kw(blocker, table)
    a_first = bool({"first strike", "double strike"} & a_kw)
    b_first = bool({"first strike", "double strike"} & b_kw)
    a_kills = _lethal(attacker.get("power", 0), "deathtouch" in a_kw, blocker, b_kw)
    b_kills = _lethal(blocker.get("power", 0), "deathtouch" in b_kw, attacker, a_kw)
    if a_first and not b_first and a_kills:
        return False, True       # my blocker dies before it strikes back
    if b_first and not a_first and b_kills:
        return True, False
    return b_kills, a_kills


def block_options(attacker: dict, free: list[dict], decision: dict, incoming: int) -> list[Features]:
    """[no block] + one option per free blocker that can block this attacker.
    incoming: damage coming at me if this attacker also goes unblocked."""
    state = decision["state"]
    table = _on_table(state)
    life = max(threat.me(state).get("life", 1), 1)
    power = max(attacker.get("power", 0), 0)
    forge = set(attacker.get("forge_blockers", []))
    a_full = table.get(attacker.get("id"), attacker)

    none: Features = {"block_none": 1.0, "block_none_damage": min(power / life, 1.0)}
    if not forge:
        none["forge_suggested"] = 1.0
    if incoming >= life:
        none["block_none_lethal"] = 1.0
    options = [none]
    trample = "trample" in _kw(attacker, table)
    for b in free:
        dies_a, dies_b = fight(attacker, b, table)
        b_full = table.get(b.get("id"), b)
        saved = power if not trample else min(power, max(b.get("toughness", 0) - b.get("damage", 0), 0))
        o: Features = {"block": 1.0, "block_saves": min(saved / life, 1.0)}
        if b["id"] in forge:
            o["forge_suggested"] = 1.0
        if dies_a:
            o["block_kills_attacker"] = 1.0
        if dies_b:
            o["block_blocker_dies"] = 1.0
            o["block_blocker_value"] = (0.3 if b_full.get("token") else b.get("cmc", 0) / 7)
            if not dies_a:
                o["block_chump"] = 1.0
        if not dies_a and not dies_b:
            o["block_free"] = 1.0
        if b_full.get("commander"):
            o["block_blocker_commander"] = 1.0
        if a_full.get("commander"):
            o["block_attacker_commander"] = 1.0
        o.update(cards.features("block", b, state))
        options.append(o)
    return options
