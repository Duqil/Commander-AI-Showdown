"""Who has been dealing damage lately? Read from Forge's game log.

Why this exists: bots judge threats by creature power. Some decks win without
big creatures. Kuja makes 0/1 Wizard tokens that ping every opponent whenever
he casts a spell, so a Kuja with four Wizards looks harmless (0 power) while
he drains the whole table. Watching what actually *happened* catches any such
engine, in any deck: pingers, drains, burn, Prisoner's Dilemma, ...

Forge's log has lines like:
    Wizard Token (441) deals 1 non-combat damage to 1-Swarmlord.
    The Swarmlord (100) deals 7 combat damage to 4-Garnet.

DamageTracker remembers those lines and, before each decision, writes the
last round's damage into the game state the bots see:
    player["recent_damage_to"]   {opponent name: damage this player dealt them}
    card["recent_damage"]        damage this card dealt to players
    player["combat_hits"]        [[turn, card id, opponent name, damage], ...]: combat
                                 damage this player's creatures dealt to players, one
                                 entry per creature, opponent and turn. A Boy reads it
                                 to give each attack credit for its own damage only.

"The last round" is the last N turns, where N is the number of players, so
everyone has had one turn.

It also watches healing (Adam 2027-01-01: a deck that gains life every round,
like Garnet, looked no more dangerous than one that simply wasn't hit). Forge
logs every life change as
    Life: Life: 4-Garnet 31 > 35
and each rise counts as healing (lifelink, "you gain 4 life", drains, and a
life swap that leaves you higher). Healing comes in bursts, so it is summed
over the last TWO rounds:
    player["recent_life_gain"]   life this player gained in the last two rounds
"""

from __future__ import annotations

import re
from dataclasses import dataclass

# (?P<name>...) names a part of the match so we can read it as m["name"].
DAMAGE_LINE = re.compile(
    r"^(?P<source>.+?) \((?P<id>\d+)\) deals (?P<amount>\d+) "
    r"(?P<kind>non-combat |combat )?damage to (?P<target>.+?)\.$"
)

# Life: 4-Garnet 31 > 35  (name, life before, life after). The live feed puts
# the category in front once more ("Life: Life: 4-Garnet 31 > 35"), saved games don't.
LIFE_LINE = re.compile(r"^(?:Life: )+(?P<player>.+) (?P<before>-?\d+) > (?P<after>-?\d+)$")

ZONES = ("battlefield", "graveyard", "command", "exile")
HEAL_ROUNDS = 2  # healing is bursty: look back two rounds, not one


@dataclass
class Hit:
    turn: int
    source_id: int
    target: str
    amount: int
    combat: bool = False


class DamageTracker:
    def __init__(self) -> None:
        self.turn = 0
        self.hits: list[Hit] = []
        self.controllers: dict[int, str] = {}  # card id -> who controls (or last controlled) it
        self.gains: list[tuple[int, str, int]] = []  # (turn, player, life gained)

    def see_log(self, line: str) -> None:
        m = DAMAGE_LINE.match(line)
        if m:
            self.hits.append(Hit(self.turn, int(m["id"]), m["target"], int(m["amount"]),
                                 combat=m["kind"] == "combat "))
            return
        if line.startswith("Life: "):  # cheap check first: most lines aren't about life
            m = LIFE_LINE.match(line)
            if m and int(m["after"]) > int(m["before"]):
                self.gains.append((self.turn, m["player"], int(m["after"]) - int(m["before"])))

    def annotate(self, state: dict) -> None:
        """Add recent damage to ``state`` (in place), for the bots to read."""
        self.turn = state.get("turn", self.turn)
        players = state.get("players", [])
        names = {p["name"] for p in players}
        self._learn_controllers(players)

        # Forget hits from before the last round.
        window = max(1, len(players))
        self.hits = [h for h in self.hits if h.turn > self.turn - window]
        self.gains = [g for g in self.gains if g[0] > self.turn - HEAL_ROUNDS * window]
        healed: dict[str, int] = {n: 0 for n in names}
        for _, who, amount in self.gains:
            if who in healed:
                healed[who] += amount

        to: dict[str, dict[str, int]] = {n: {} for n in names}
        by_card: dict[int, int] = {}
        combat: dict[str, dict[tuple[int, int, str], int]] = {n: {} for n in names}
        for h in self.hits:
            dealer = self.controllers.get(h.source_id)
            if h.target not in names or dealer is None or dealer == h.target:
                continue  # hit a creature, or we don't know whose card it was, or self-damage
            to[dealer][h.target] = to[dealer].get(h.target, 0) + h.amount
            by_card[h.source_id] = by_card.get(h.source_id, 0) + h.amount
            if h.combat and dealer in combat:
                key = (h.turn, h.source_id, h.target)
                combat[dealer][key] = combat[dealer].get(key, 0) + h.amount  # double strike: two lines

        for p in players:
            p["recent_damage_to"] = to[p["name"]]
            p["recent_life_gain"] = healed[p["name"]]
            p["combat_hits"] = [[t, cid, target, n] for (t, cid, target), n in combat[p["name"]].items()]
            for card in p.get("battlefield", []):
                card["recent_damage"] = by_card.get(card.get("id"), 0)

    def _learn_controllers(self, players: list[dict]) -> None:
        # A burn spell is in the graveyard by the time we look, so we check
        # every zone we can see. We keep old entries too: a creature that died
        # after hitting someone still counts for its controller.
        for p in players:
            for zone in ZONES:
                for card in p.get(zone, []):
                    if "id" in card:
                        self.controllers[card["id"]] = card.get("controller") or p["name"]
