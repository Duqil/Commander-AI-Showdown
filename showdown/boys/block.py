"""Blocking: which of my creatures blocks which attacker?

Forge handover step 3, blocking (Adam, 2026-12-21). Until now Forge's AI
declared all of my blocks. A Boy whose brain has a "block" share in
forge_hint_dropout blocks himself, with Forge's blocks as a hint
("forge_suggested") that gets hidden more and more, like the other handover
steps. With no "block" share Forge keeps deciding, so this code does nothing
until it's switched on in the brain file.

The Boy goes through the creatures attacking him, biggest first, and for each
one picks "no block" or one of his creatures that can still block it. Then a
second pass: for each attacker he blocked, "add another blocker" (a double or
triple block) or "that's enough". An attacker with menace needs two blockers,
so there "that's enough" with one blocker means "take the block back".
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

and for the second pass:

  block_extra              add one more blocker to a block
  block_extra_kills        ... and now my blockers together kill the attacker
                           (they didn't before)
  block_extra_menace       ... and the attacker has menace (one blocker is
                           not allowed, so this makes the block legal)
  block_enough             "that's enough" (or, with menace and one blocker,
                           take the block back)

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


def group_kills(attacker: dict, group: list[dict], table: dict[int, dict]) -> bool:
    """Do these blockers together deal lethal damage to the attacker?
    (First strike ignored: close enough for a starting guess.)"""
    a_kw = _kw(attacker, table)
    if not group or "indestructible" in a_kw:
        return False
    if any("deathtouch" in _kw(b, table) and b.get("power", 0) > 0 for b in group):
        return True
    return sum(max(b.get("power", 0), 0) for b in group) >= attacker.get("toughness", 0) - attacker.get("damage", 0)


def extra_options(attacker: dict, group: list[dict], free: list[dict], decision: dict,
                  menace: bool) -> list[Features]:
    """[that's enough] + one option per free blocker: "add it to this block"."""
    state = decision["state"]
    table = _on_table(state)
    forge = set(attacker.get("forge_blockers", []))
    a_full = table.get(attacker.get("id"), attacker)
    kills_now = group_kills(attacker, group, table)
    enough: Features = {"block_enough": 1.0}
    if not (forge - {b["id"] for b in group}) or not any(b["id"] in forge for b in free):
        enough["forge_suggested"] = 1.0
    options = [enough]
    for b in free:
        b_full = table.get(b.get("id"), b)
        _, dies = fight(attacker, b, table)
        o: Features = {"block_extra": 1.0}
        if b["id"] in forge:
            o["forge_suggested"] = 1.0
        if not kills_now and group_kills(attacker, group + [b], table):
            o["block_extra_kills"] = 1.0
        if menace and len(group) == 1:
            o["block_extra_menace"] = 1.0
        if dies:
            o["block_blocker_dies"] = 1.0
            o["block_blocker_value"] = (0.3 if b_full.get("token") else b.get("cmc", 0) / 7)
        if b_full.get("commander"):
            o["block_blocker_commander"] = 1.0
        if a_full.get("commander"):
            o["block_attacker_commander"] = 1.0
        o.update(cards.features("block", b, state))
        options.append(o)
    return options


# --- Damage assignment: my attacker was blocked by several creatures --------
#
# Under today's rules the attacker splits its damage as it likes. The Boy
# picks the next blocker to kill, one at a time, or "that's all":
#
#   dmg_kill            kill this blocker next
#   dmg_kill_cost       share of my remaining damage it takes to kill it
#   dmg_kill_value      its mana value (a token counts low)
#   dmg_kill_commander  it is a commander
#   dmg_kill_power      its power (a big blocker hits back next turn too)
#   dmg_stop            stop: the rest goes on as one lump
#   dmg_stop_trample    ... and with trample, how much would reach the player
#                       if every blocker were already dead (share of damage)


def damage_options(cands: list[dict], decision: dict, left: int) -> list[Features]:
    """[that's all] + one option per blocker my remaining damage can kill."""
    state = decision["state"]
    table = _on_table(state)
    damage = max(decision.get("damage", 1), 1)
    stop: Features = {"dmg_stop": 1.0}
    if not any(c.get("forge_damage", 0) >= c.get("lethal", 1) for c in cands):
        stop["forge_suggested"] = 1.0
    if decision.get("trample"):
        stop["dmg_stop_trample"] = max(left - sum(c.get("lethal", 0) for c in cands), 0) / damage
    options = [stop]
    for c in cands:
        full = table.get(c.get("id"), c)
        o: Features = {"dmg_kill": 1.0, "dmg_kill_cost": c.get("lethal", 0) / damage,
                       "dmg_kill_value": 0.3 if full.get("token") else c.get("cmc", 0) / 7,
                       "dmg_kill_power": max(c.get("power", 0), 0) / 5}
        if c.get("forge_damage", 0) >= c.get("lethal", 1):
            o["forge_suggested"] = 1.0
        if full.get("commander"):
            o["dmg_kill_commander"] = 1.0
        o.update(cards.features("kill", c, state))
        options.append(o)
    return options
