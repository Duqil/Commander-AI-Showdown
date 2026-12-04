"""Spell finishes: spot when spells could finish a player, or did finish one.

This is a WATCHER only. It reads the game's timeline (the same events the
viewer shows) and adds a few lines of its own. No bot sees them and no reward
uses them, so training is not affected at all.

It adds three kinds of events (see EVENT_KINDS in viewer/events.py):

    finish_chance  At the start of a player's main phase: "with the spells in
                   hand and the mana on the table, 2-Kuja could finish 3-Garnet
                   this turn". Only shown when SPELLS are part of the plan (a
                   plain "attack for lethal" isn't news).
    finish_missed  The turn ended and that player is still alive. Often the
                   estimate was too hopeful (a blocker, a counterspell, wrong
                   colours of mana), sometimes it was a real miss.
    finish         A player was just finished. Tells the story of the turn:
                   which spells were cast, what dealt the damage, any damage
                   doublers, and how many players went down in that turn.

Every chance and finish gets a "wild" score: more spells, more damage
sources, doublers, and more players finished at once make it wilder. The
command below lists the wildest moments of your saved games:

    python -m showdown.finishes                 # all games in games/
    python -m showdown.finishes some-game.json.gz --top 5

(Careful with replays you haven't watched yet: a "finish" line tells who went out.)

The estimate is ROUGH on purpose. It reads card text with a few patterns that
work for any card ("deals 3 damage to any target", "each opponent loses 2
life", "creatures you control get +2/+0", "whenever you cast a noncreature
spell, ... deals 1 damage to each opponent", "deals double that damage").
It does not check mana colours, counterspells or tricks, and it guesses that
blockers chump the biggest attackers. No card is named anywhere in here.

Python ideas used here:
  * a "dataclass" (@dataclass) - a small class that is mostly named fields.
  * itertools.combinations - every way to pick k items out of a list.
  * a "generator" of events - feed() returns a list of new events each time.
"""

from __future__ import annotations

import argparse
import gzip
import itertools
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

from showdown.viewer.events import Event, make_event

# --- reading card text ---------------------------------------------------------

WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
         "seven": 7, "eight": 8, "nine": 9, "ten": 10}
NUM = r"(\d+|x|one|two|three|four|five|six|seven|eight|nine|ten)"

# "deals 3 damage to any target", "deals X damage to each opponent", ...
BURN = re.compile(r"deals " + NUM + r" damage to (any target|any one target|target player|target opponent"
                  r"|target player or planeswalker|each opponent|each player|each other player)")
# "each opponent loses 2 life", "target player loses X life"
DRAIN = re.compile(r"(each opponent|target opponent|target player|each player|each other player) loses "
                   + NUM + r" life")
ONE_PUMP = re.compile(r"target creature (?:you control )?gets \+" + NUM + r"/")
TEAM_PUMP = re.compile(r"creatures you control get \+" + NUM + r"/")
# "Whenever you cast a noncreature spell, this token deals 1 damage to each opponent."
ENGINE = re.compile(r"whenever you cast an? ?(noncreature|instant or sorcery|creature)? spell[^.]*?"
                    r"(?:deals " + NUM + r" damage to each opponent|each opponent loses " + NUM + r" life)")
# "If a Wizard you control would deal damage to a permanent or player, it deals double that damage instead."
DOUBLER = re.compile(r"if an? (\w+(?: \w+)?) you control would deal damage[^.]*double that damage")
ETB_LINE = re.compile(r"when [^.]*enters")
UNBLOCKABLE = re.compile(r"can't be blocked")
FLY = re.compile(r"\bflying\b")
REACH = re.compile(r"\breach\b")
HASTE = re.compile(r"\bhaste\b")
MAKES_MANA = re.compile(r"\{t\}[^:]*: add ")


def number(word: str, x: int) -> int:
    word = word.lower()
    if word == "x":
        return x
    return WORDS.get(word) or int(word)


def text(card: dict) -> str:
    return (card.get("oracle") or "").lower()


def is_type(card: dict, *names: str) -> bool:
    return any(n in (card.get("type") or "") for n in names)


def first_line(card: dict) -> str:
    """Keyword line (Flying, haste...) is the card's first line of text."""
    return text(card).split("\n")[0]


@dataclass
class Effect:
    """What casting one card from hand would do toward a finish."""
    card: dict
    cost: int
    burn_one: list = field(default_factory=list)    # numbers or "x": damage/life loss to the chosen target
    burn_all: list = field(default_factory=list)    # ...to every opponent
    pump_one: list = field(default_factory=list)    # +N power on one unblocked attacker
    pump_team: list = field(default_factory=list)   # +N power on every unblocked attacker
    haste_power: int = 0                            # a haste creature that can attack right away
    noncreature: bool = False
    instant_or_sorcery: bool = False
    has_x: bool = False

    @property
    def name(self) -> str:
        return self.card.get("name", "?")


def read_effect(card: dict) -> Effect:
    t = text(card)
    spell = is_type(card, "Instant", "Sorcery")
    eff = Effect(card, int(card.get("cmc") or 0), noncreature=not is_type(card, "Creature"),
                 instant_or_sorcery=spell, has_x="{x}" in (card.get("cost") or "").lower())
    # Instants and sorceries do it when cast; permanents only "when it enters".
    lines = t.split("\n") if spell else [ln for ln in t.split("\n") if ETB_LINE.search(ln)]
    for line in lines:
        for m in BURN.finditer(line):
            (eff.burn_all if m[2].startswith("each") else eff.burn_one).append(m[1])
        for m in DRAIN.finditer(line):
            (eff.burn_all if m[1].startswith("each") else eff.burn_one).append(m[2])
        if spell:
            eff.pump_one += ONE_PUMP.findall(line)
            eff.pump_team += TEAM_PUMP.findall(line)
    if is_type(card, "Creature") and HASTE.search(first_line(card)):
        try:
            eff.haste_power = int(card.get("power") or 0)
        except ValueError:
            pass
    return eff


@dataclass
class Engine:
    """A permanent that hurts every opponent whenever its controller casts a spell."""
    card: dict
    when: str      # "noncreature", "instant or sorcery", "creature" or "" (any spell)
    amount: int

    def fires_for(self, eff: Effect) -> bool:
        if self.when == "noncreature":
            return eff.noncreature
        if self.when == "instant or sorcery":
            return eff.instant_or_sorcery
        if self.when == "creature":
            return not eff.noncreature
        return True


def engines(battlefield: list[dict]) -> list[Engine]:
    found = []
    for c in battlefield:
        m = ENGINE.search(text(c))
        if m:
            found.append(Engine(c, m[1] or "", number(m[2] or m[3], 0)))
    return found


def doublers(battlefield: list[dict]) -> list[tuple[dict, str]]:
    """(card, which sources) for "would deal damage ... double that damage" permanents."""
    return [(c, m[1]) for c in battlefield for m in [DOUBLER.search(text(c))] if m]


def doubled(source: dict, dbl: list[tuple[dict, str]]) -> int:
    """How many times a source's damage doubles (Wizard doubler + Wizard token = 2x)."""
    times = 1
    for _card, who in dbl:
        words = who.split()
        if who in ("source", "permanent") or any(w.rstrip("s") in (source.get("type") or "").lower()
                                                 for w in words if w not in ("creature", "red", "blue")):
            times *= 2
        elif "creature" in words and is_type(source, "Creature"):
            times *= 2
    return times


# "Whenever you cast your first instant or sorcery spell each turn, copy that spell."
COPY_SPELL = re.compile(r"whenever you cast [^.]*instant or sorcery spell[^.]*copy that spell")
# "The first instant or sorcery spell you cast each turn has casualty 2." (sacrifice a creature: copy it)
CASUALTY = re.compile(r"instant or sorcery spell[^.]*has casualty (\d+)")


def copiers(battlefield: list[dict]) -> list[str]:
    """Permanents that copy my (first) instant or sorcery each turn. Casualty
    only counts if I have a creature big enough to sacrifice."""
    found = []
    for c in battlefield:
        t = text(c)
        if COPY_SPELL.search(t):
            found.append(c.get("name", "?"))
        m = CASUALTY.search(t)
        if m and any(is_type(o, "Creature") and o is not c and power(o) >= int(m[1]) for o in battlefield):
            found.append(f"{c.get('name', '?')}'s casualty")
    return found


# --- estimating a finish -------------------------------------------------------

def mana_available(player: dict) -> int:
    """One mana per untapped mana source, plus a land drop if a land is in hand."""
    n = sum(1 for c in player.get("battlefield", [])
            if not c.get("tapped") and (c.get("produces") or is_type(c, "Land") or MAKES_MANA.search(text(c)))
            and not (is_type(c, "Creature") and c.get("sick")))
    return n + int(any(is_type(c, "Land") for c in player.get("hand", [])))


def power(card: dict) -> int:
    try:
        return max(0, int(card.get("power") or 0))
    except ValueError:
        return 0


def unblocked_attackers(me: dict, opp: dict, extra: tuple = ()) -> list[int]:
    """Power of each attacker that gets through, if the opponent's untapped
    creatures chump-block the biggest attackers they can. ``extra``: haste
    creatures cast from hand this turn."""
    attackers = sorted([c for c in me.get("battlefield", [])
                        if is_type(c, "Creature") and not c.get("tapped") and power(c) > 0
                        and (not c.get("sick") or HASTE.search(first_line(c)))] + list(extra),
                       key=power, reverse=True)
    blockers = [c for c in opp.get("battlefield", []) if is_type(c, "Creature") and not c.get("tapped")]
    fliers = sum(1 for b in blockers if FLY.search(first_line(b)) or REACH.search(first_line(b)))
    ground = len(blockers) - fliers
    through = []
    for a in attackers:
        if UNBLOCKABLE.search(text(a)):
            through.append(power(a))
        elif FLY.search(first_line(a)):
            if fliers:
                fliers -= 1
            else:
                through.append(power(a))
        elif ground:
            ground -= 1
        elif fliers:
            fliers -= 1
        else:
            through.append(power(a))
    return through


@dataclass
class Plan:
    attacker: str
    target: str
    spells: list[Effect]
    engines: list[Engine]
    doublers: list[dict]
    combat: int
    damage: dict          # opponent -> estimated damage this turn
    kills: list[str]      # opponents it would finish
    lives: dict           # opponent -> life now
    turn: int = 0         # the turn it was spotted
    mana: int = 0         # mana it thinks the player has (for X)
    copied: str | None = None   # the spell that gets copied
    copiers: list = field(default_factory=list)  # names of what copies it

    @property
    def wild(self) -> float:
        return wild_score(len(self.spells), len(self.engines), len(self.kills), bool(self.doublers),
                          bool(self.combat), max(self.damage[k] for k in self.kills))

    def describe(self) -> str:
        x = self.mana - sum(e.cost for e in self.spells)  # spare mana goes into the first X spell
        names = []
        for e in self.spells:
            if e.has_x and x >= 0:
                names.append(f"{e.name} with X={x}")
                x = -1
            else:
                names.append(e.name)
        parts = [f"casting {', '.join(names)}"]
        if self.engines:
            cards = list({id(g.card): g.card.get("name", "?") for g in self.engines}.values())
            firing = len(self.engines) // max(1, len(cards))
            parts.append(f"{short_list(cards)} on the table: +{sum(g.amount for g in self.engines)} damage "
                         f"from their triggers ({firing} spell{'s' if firing > 1 else ''} cast)")
        if self.copied:
            parts.append(f"{self.copied} copied {len(self.copiers)}x ({', '.join(self.copiers)})")
        if self.doublers:
            parts.append("doubled by " + ", ".join(sorted({d.get('name', '?') for d in self.doublers})))
        if self.combat and self.target in self.kills:
            parts.append(f"{self.combat} combat damage if they chump the biggest attackers")
        who = " and ".join(f"{k} ({self.damage[k]} predicted damage, {self.lives[k]} life left)" for k in self.kills)
        return f"Spell finish possible: {self.attacker} could finish {who}: " + "; ".join(parts) + "."


def wild_score(spells: int, sources: int, kills: int, doubler: bool, combat: bool, damage: int) -> float:
    """A simple 'how wild is this' number. Bigger = wilder. Each part is easy to read off:
    2 per spell, 1 per extra damage source, 4 per extra player finished at once,
    2 for a damage doubler, 1 per 10 damage, and 1 more if no combat was needed."""
    return round(2 * spells + sources + 4 * (kills - 1) + 2 * doubler + damage / 10 + (0 if combat else 1), 1)


MAX_PIECES = 12  # at most 2**12 = 4096 combinations to try


def best_plan(state: dict) -> Plan | None:
    """The cheapest-looking set of spells that finishes the most opponents this
    turn, or None if no plan with spells in it gets anyone."""
    players = state.get("players", [])
    me = next((p for p in players if p.get("name") == state.get("active_player")), None)
    opps = [p for p in players if p is not me and not p.get("lost") and p.get("life", 0) > 0]
    if me is None or not opps:
        return None
    eng = engines(me.get("battlefield", []))
    dbl = doublers(me.get("battlefield", []))
    mana = mana_available(me)
    effects = [read_effect(c) for c in me.get("hand", []) if not is_type(c, "Land")]
    useful = [e for e in effects if e.cost <= mana and (e.burn_one or e.burn_all or e.pump_one or e.pump_team
                                                         or e.haste_power or any(g.fires_for(e) for g in eng))]
    useful = sorted(useful, key=lambda e: e.cost)[:MAX_PIECES]
    if not useful:
        return None
    lives = {o["name"]: o.get("life", 0) for o in opps}
    by_name = {o["name"]: o for o in opps}
    through = {o["name"]: unblocked_attackers(me, o) for o in opps}
    spell_source = {"type": "Instant"}
    copies = copiers(me.get("battlefield", []))

    def damage_for(spells: tuple[Effect, ...], target: str) -> tuple[dict, int, list, list]:
        left = mana - sum(e.cost for e in spells)
        x_left = left  # all spare mana goes into the first X spell
        hits = dict.fromkeys(lives, 0)
        hasty = tuple(e.card for e in spells if e.haste_power)
        attackers = unblocked_attackers(me, by_name[target], hasty) if hasty else through[target]
        combat = sum(attackers)
        if attackers:
            combat += sum(number(n, 0) for e in spells for n in e.pump_one)
            combat += len(attackers) * sum(number(n, 0) for e in spells for n in e.pump_team)
        hits[target] += combat
        used_eng: list = []
        used_dbl: list = []
        best_copy = (0, 0, None)  # (damage to target, to each other opponent, spell): what a copy would add
        for e in spells:
            x = x_left if e.has_x else 0
            if e.has_x:
                x_left = 0
            times = doubled(e.card if e.card.get("type") else spell_source, dbl)
            one = sum(number(n, x) for n in e.burn_one) * times
            each = sum(number(n, x) for n in e.burn_all) * times
            hits[target] += one
            for o in hits:
                hits[o] += each
            if copies and e.instant_or_sorcery and one + each > best_copy[0]:
                best_copy = (one + each, each, e)
            if (e.burn_one or e.burn_all) and times > 1:
                used_dbl += [d for d, _ in dbl]
            for g in eng:
                if g.fires_for(e):
                    t2 = doubled(g.card, dbl)
                    if t2 > 1:
                        used_dbl += [d for d, _ in dbl]
                    used_eng.append(g)
                    for o in hits:
                        hits[o] += g.amount * t2
        copied = best_copy[2]
        if copied:  # copies aren't cast, so they don't fire spell triggers
            for o in hits:
                hits[o] += len(copies) * (best_copy[0] if o == target else best_copy[1])
        return hits, combat, used_eng, used_dbl, copied

    best = None
    best_key = None
    for target in lives:
        base_kills = 1 if sum(through[target]) >= lives[target] else 0
        for k in range(1, len(useful) + 1):
            for spells in itertools.combinations(useful, k):
                if sum(e.cost for e in spells) > mana:
                    continue
                hits, combat, used_eng, used_dbl, copied = damage_for(spells, target)
                kills = [o for o in hits if hits[o] >= lives[o]]
                if len(kills) <= base_kills:
                    continue  # combat alone did that already: not a spell finish
                key = (len(kills), -k, -sum(e.cost for e in spells))
                if best_key is None or key > best_key:
                    best_key = key
                    best = Plan(me["name"], target, list(spells), used_eng, list({id(d): d for d in used_dbl}.values()),
                                combat, hits, kills, lives, mana=mana,
                                copied=copied.name if copied else None, copiers=copies)
    return best


def short_list(names: list[str], most: int = 6) -> str:
    """'A ×3, B, C and 4 more': repeats counted, long lists cut short."""
    counts: dict[str, int] = {}
    for n in names:
        counts[n] = counts.get(n, 0) + 1  # dicts keep the order names first appeared
    items = [f"{n} ×{k}" if k > 1 else n for n, k in counts.items()]
    if len(items) > most:
        return ", ".join(items[:most]) + f" and {len(items) - most} more"
    return ", ".join(items)


# --- watching a game -----------------------------------------------------------

LIFE_LINE = re.compile(r"^Life: (?P<who>.+?) (?P<old>-?\d+) > (?P<new>-?\d+)$")
CAST_LINE = re.compile(r"^(?P<who>.+?) cast (?P<card>.+)$")
ACTIVATE_LINE = re.compile(r"^(?P<who>.+?) activated (?P<card>.+)$")
DAMAGE_LINE = re.compile(r"^(?P<source>.+?) \((?P<id>\d+)\) deals (?P<amount>\d+) "
                         r"(?P<kind>non-combat |combat )?damage to (?P<target>.+?)\.$")
LOST_LINE = re.compile(r"^(?P<who>.+?) has lost because (?P<why>.+)$")
MAIN1 = "Main phase, precombat"


@dataclass
class TurnStory:
    turn: int = 0
    active: str | None = None
    start_life: dict = field(default_factory=dict)
    casts: dict = field(default_factory=dict)        # player -> [card names in order]
    damage: dict = field(default_factory=dict)       # victim -> [(source, amount, combat)]
    doublers: set = field(default_factory=set)
    finished: dict = field(default_factory=dict)     # finisher -> [victims]


class FinishWatcher:
    """Feed it timeline events one by one; it returns the extra events to add."""

    def __init__(self) -> None:
        self.life: dict[str, int] = {}
        self.out: set[str] = set()
        self.story = TurnStory()
        self.check_main = False
        self.chances: list[Plan] = []
        self.state: dict | None = None

    def feed(self, ev: Event) -> list[Event]:
        if ev.get("kind") in FINISH_KINDS:
            return []  # already annotated
        new: list[Event] = []
        t = ev.get("text") or ""
        cat = ev.get("category")
        turn = ev.get("turn", 0)
        if cat == "TURN" and t.startswith("Turn "):
            new += self._end_turn(turn)
            self.story = TurnStory(turn, ev.get("player"), dict(self.life))
            m = re.match(r"Turn \d+ \((.+)\)$", t)
            if m:
                self.story.active = m[1]
        elif cat == "PHASE" and t.endswith(MAIN1):
            self.check_main = True
        elif cat == "STACK_ADD" and (m := CAST_LINE.match(t)):
            self.story.casts.setdefault(m["who"], []).append(m["card"].split(" targeting ")[0])
        elif cat == "DAMAGE" and (m := DAMAGE_LINE.match(t)):
            self.story.damage.setdefault(m["target"], []).append(
                (m["source"], int(m["amount"]), m["kind"] == "combat ", self._controller(int(m["id"]))))
        elif cat == "EFFECT_REPLACED" and "double" in t.lower():
            name = t.split(" — ")[0]
            self.story.doublers.add(name if " — " in t and "would" not in name else "a damage doubler")
        elif cat == "LIFE" and (m := LIFE_LINE.match(t)):
            who, new_life = m["who"], int(m["new"])
            self.story.start_life.setdefault(who, int(m["old"]))
            self.life[who] = new_life
            if new_life <= 0 and who not in self.out:
                new.append(self._finish(who, turn, "life total reached 0"))
        elif cat == "GAME_OUTCOME" and (m := LOST_LINE.match(t)) and m["who"] not in self.out:
            new.append(self._finish(m["who"], turn, m["why"]))
        if "state" in ev:
            self.state = ev["state"]
            for p in self.state.get("players", []):
                self.life.setdefault(p["name"], p.get("life", 0))
            if (self.check_main and self.state.get("phase") == "MAIN1"
                    and self.state.get("stack_size", 0) == 0):
                self.check_main = False
                plan = best_plan(self.state)
                if plan:
                    plan.turn = turn
                    self.chances.append(plan)
                    new.append(make_event("finish_chance", plan.describe(), turn=turn, player=plan.attacker,
                                          category="FINISH", attacker=plan.attacker, kills=plan.kills,
                                          spells=[e.name for e in plan.spells], wild=plan.wild,
                                          damage=plan.damage))
        return new

    def with_event(self, ev: Event) -> list[Event]:
        """``ev`` together with the lines it causes, in the order to show them:
        a "didn't take it" line goes before the next turn's "Turn N" line,
        and nothing goes after "game over"."""
        extra = self.feed(ev)
        if ev.get("kind") == "game_over" or (ev.get("category") == "TURN" and ev.get("kind") == "log"):
            return extra + [ev]
        return [ev] + extra

    def _controller(self, card_id: int) -> str | None:
        """Who controls this card, as of the last table we saw."""
        for p in (self.state or {}).get("players", []):
            for zone in ("battlefield", "command", "graveyard", "exile", "hand"):
                for c in p.get(zone, []):
                    if c.get("id") == card_id:
                        return c.get("controller") or p.get("name")
        return None

    def _finish(self, victim: str, turn: int, why: str) -> Event:
        self.out.add(victim)
        s = self.story
        hits = s.damage.get(victim, [])
        # Whoever controls the last thing that hurt them; else whoever's turn it is.
        finisher = (hits[-1][3] if hits and hits[-1][3] else None) or s.active or "?"
        s.finished.setdefault(finisher, []).append(victim)
        casts = s.casts.get(finisher, [])
        sources = sorted({src for src, *_ in hits})
        combat = any(h[2] for h in hits)
        last = hits[-1] if hits else None
        start = s.start_life.get(victim, self.life.get(victim, 0))
        lost = start - self.life.get(victim, 0)
        n_out = len(s.finished[finisher])
        wild = wild_score(len(casts), max(0, len(sources) - 1), n_out, bool(s.doublers), combat, max(0, lost))
        if why != "life total reached 0":
            how = f"({why})"
        elif last and not last[2]:
            how = f"Last hit: {last[0]} ({last[1]} non-combat damage)."
        elif last:
            how = f"Last hit: {last[0]} in combat."
        else:
            how = "Life loss, no damage."
        headline = f"{finisher} finished {victim}!" if finisher != victim else f"{victim} is out on their own turn!"
        bits = [headline]
        if casts:
            bits.append(f"Spells this turn: {short_list(casts)}.")
        if sources:
            bits.append(f"Damage from: {short_list(sources)}.")
        if s.doublers:
            bits.append(f"Doubled by {', '.join(sorted(s.doublers))}.")
        bits.append(how)
        if lost > 0:
            bits.append(f"{start} life to {self.life.get(victim, 0)} in one turn.")
        if n_out > 1:
            bits.append(f"That's {n_out} players this turn!")
        if any(victim in plan.kills and plan.turn == turn for plan in self.chances):
            bits.append("The spotter saw this one coming.")
        return make_event("finish", " ".join(bits), turn=turn, player=finisher, category="FINISH", headline=headline,
                          finisher=finisher, victim=victim, spells=casts, sources=sources, wild=wild,
                          combat=combat, players_this_turn=n_out)

    def _end_turn(self, turn: int) -> list[Event]:
        new = []
        for plan in self.chances:
            alive = [k for k in plan.kills if k not in self.out]
            if alive:
                new.append(make_event(
                    "finish_missed", f"{plan.attacker} didn't take the spell finish on {' and '.join(alive)} "
                    f"(the estimate may have been too hopeful).", turn=turn, player=plan.attacker,
                    category="FINISH", attacker=plan.attacker, missed=alive))
        self.chances = []
        return new


FINISH_KINDS = ("finish", "finish_chance", "finish_missed")


def has_finish_lines(events: list[Event]) -> bool:
    return any(e.get("kind") in FINISH_KINDS for e in events)


def annotate(events: list[Event]) -> list[Event]:
    """A copy of a finished timeline with the finish events added in place."""
    if has_finish_lines(events):
        return events
    watcher = FinishWatcher()
    out: list[Event] = []
    for ev in events:
        out += watcher.with_event(ev)
    for i, ev in enumerate(out):
        ev["seq"] = i
    return out


# --- the command line report ---------------------------------------------------

def moments(path: Path) -> list[dict]:
    with gzip.open(path, "rt", encoding="utf-8") as f:
        events = json.load(f)["events"]
    found = []
    for ev in annotate([dict(e) for e in events]):
        if ev["kind"] in ("finish", "finish_chance"):
            found.append({"game": path.name, "turn": ev["turn"], "kind": ev["kind"],
                          "wild": ev["data"]["wild"], "text": ev["text"]})
    return found


def main(argv: list[str] | None = None) -> None:
    from showdown.viewer.session import GAMES_DIR
    parser = argparse.ArgumentParser(description="List the wildest spell finishes in saved games.")
    parser.add_argument("files", nargs="*", type=Path, help="saved games (.json.gz); default: all of games/")
    parser.add_argument("--top", type=int, default=10, help="how many to show (default 10)")
    parser.add_argument("--kind", choices=["finish", "finish_chance", "all"], default="all")
    args = parser.parse_args(argv)
    files = args.files or sorted(GAMES_DIR.glob("*.json.gz"))
    if not files:
        sys.exit("No saved games found.")
    found = [m for f in files for m in moments(f) if args.kind in ("all", m["kind"])]
    # A turn that finished several players gives one "finish" per player: keep the wildest.
    best: dict = {}
    for m in found:
        key = (m["game"], m["turn"], m["kind"])
        if m["kind"] == "finish_chance" or key not in best or m["wild"] > best[key]["wild"]:
            best[key if m["kind"] == "finish" else id(m)] = m
    found = sorted(best.values(), key=lambda m: m["wild"], reverse=True)
    label = {"finish": "DID ", "finish_chance": "COULD"}
    print(f"{len(found)} spell-finish moments in {len(files)} games. Wildest first:\n")
    for m in found[:args.top]:
        print(f"[{label[m['kind']]}] wild {m['wild']:>4}  {m['game']}  turn {m['turn']}\n    {m['text']}\n")


if __name__ == "__main__":
    main()
