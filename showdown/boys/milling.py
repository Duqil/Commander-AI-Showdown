"""Milling, decking and "opponents choose" spells (Adam, 2026-12-09/10).

Three things a Boy couldn't see before:

1. Mill myself or an opponent? ("target player mills four cards")
   Before, every mill counted as harm, so milling myself was "hurting my own
   stuff" and could never win, even for Zethi, whose commander wants instants
   in her graveyard. Now a mill target gets its own inputs:
     mill_me_fuel      my deck likes its graveyard (deck profile, profile.py)
     mill_me_decking   I'd get close to an empty library
     mill_opp_feeds    the opponent's visible cards like their graveyard
     mill_opp_decking  the opponent gets close to an empty library
2. Attacking someone whose cards make them draw when they lose life (Vilis):
   the attack also eats their library (attack_burns_library).
3. Spells where each opponent picks one of two options ("fame or fortune"):
   opponents pick what costs them least, so the spell is only worth the
   WORSE option for me, per opponent (opp_choice_worst), and it's weak when
   opponents can dodge for free (opp_choice_dodges: no creature to give).

Everything is read from rules text and the visible board, never from card
names, and every input only starts with a guess (brain.py): training decides.
"""

from __future__ import annotations

import re

from showdown.boys import facts, profile

NUMBERS = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
           "seven": 7, "eight": 8, "nine": 9, "ten": 10, "x": 3}
SAFE_LIBRARY = 20   # this many cards left after a mill: no decking worry at all


def mill_amount(text: str) -> int:
    """"Target player mills four cards" -> 4 (X counts as 3; unknown as 2)."""
    m = re.search(r"\bmills? (\w+|\d+) cards?", (text or "").lower())
    if not m:
        return 2
    word = m.group(1)
    return int(word) if word.isdigit() else NUMBERS.get(word, 2)


def is_mill(decision: dict) -> bool:
    return decision.get("api") == "Mill" or (
        decision.get("api") is None and re.search(r"\bmills?\b", (decision.get("description") or "").lower()))


def decking(library: int, cards: int) -> float:
    """0 while plenty is left after losing ``cards``, up to 1 at an empty library."""
    left = library - cards
    return max(0.0, min(1.0, 1.0 - left / SAFE_LIBRARY))


def visible_profile(player: dict) -> dict:
    """A deck profile from what everyone can see of a player: commander,
    battlefield and graveyard. (Their decklist is secret.)"""
    command = [c for c in player.get("command", []) if c.get("type")]
    cards = command + player.get("battlefield", []) + player.get("graveyard", [])
    return profile.profile_of(cards, {c["name"] for c in command if c.get("commander")})


def graveyard_appetite(prof: dict | None) -> float:
    """0-1: how much filling this graveyard helps. profile's self_mill_value
    tops out around 0.3 for real graveyard decks, so scale it up."""
    return min(1.0, 3.0 * (prof or {}).get("self_mill_value", 0.0))


def mill_target_features(decision: dict, cand: dict, mine: bool, players: dict) -> dict[str, float]:
    """Inputs for one player picked as the target of a mill."""
    who = players.get(cand.get("name"), {})
    n = mill_amount(decision.get("description", ""))
    danger = decking(who.get("library_size", 99), n)
    if mine:
        prof = decision.get("deck_profile") or visible_profile(who)
        return {"mill_me": 1.0, "mill_me_fuel": graveyard_appetite(prof), "mill_me_decking": danger}
    return {"mill_opponent": 1.0, "mill_opp_feeds": graveyard_appetite(visible_profile(who)),
            "mill_opp_decking": danger}


# ---------------------------------------------------------------------------
# Attacks into "whenever you lose life, draw that many" (decking them)
# ---------------------------------------------------------------------------

_DRAWS_ON_DAMAGE = re.compile(r"whenever (?:you lose life|you're dealt damage|~ is dealt damage|"
                              r"a source deals damage to you)[^.]*\bdraw")


def draws_on_damage(player: dict) -> bool:
    return any(_DRAWS_ON_DAMAGE.search(facts.clean_text(c.get("name", ""), c.get("oracle", "")))
               for c in player.get("battlefield", []))


def attack_burns_library(power: int, target: dict | None) -> float:
    """Share of the target's library this hit would make them draw (0 when
    nothing makes them draw on damage)."""
    if not target or power <= 0 or not draws_on_damage(target):
        return 0.0
    return min(1.0, power / max(1, target.get("library_size", 99)) * 2)


# ---------------------------------------------------------------------------
# "Each opponent chooses fame or fortune"
# ---------------------------------------------------------------------------

_CHOOSES = re.compile(r"\b(?:each|target|an) opponents? chooses?\b|for each (?:player|opponent) who chose")
_OPTION = re.compile(r"for each (?:player|opponent) who chose (\w+),? ([^.]*)")


def _option_value(effect: str, opponent: dict) -> float:
    """What I'd get, 0 to 1, if this opponent picks this option."""
    value = 0.0
    if "gain control" in effect and "creature" in effect:
        powers = [max(0, c.get("power", 0)) for c in opponent.get("battlefield", [])
                  if "Creature" in c.get("type", "")]
        value += min(1.0, max(powers, default=0) / 6)
    if re.search(r"\bdraws?\b", effect):
        value += 0.25
    if re.search(r"\bcreate\b", effect):
        value += 0.15
    m = re.search(r"(?:deals?|loses?) (\d+)", effect)
    if m:
        value += min(1.0, int(m.group(1)) / 20)
    if "sacrifice" in effect and opponent.get("battlefield"):
        value += 0.4
    if "discard" in effect and opponent.get("hand_size", 0):
        value += 0.3
    return min(1.0, value)


def opponents_choose_features(card: dict, state: dict) -> dict[str, float]:
    """For a spell where opponents pick: its worst-case worth for me."""
    text = facts.clean_text(card.get("name", ""), card.get("oracle", ""))
    if not _CHOOSES.search(text):
        return {}
    options = _OPTION.findall(text)
    f = {"opp_choice": 1.0}
    opponents = [p for p in state.get("players", []) if p["name"] != state.get("you") and not p.get("lost")]
    if len(options) < 2 or not opponents:
        return f
    worst = [min(_option_value(effect, opp) for _, effect in options) for opp in opponents]
    f["opp_choice_worst"] = sum(worst) / len(worst)
    f["opp_choice_dodges"] = sum(w <= 0.05 for w in worst) / len(worst)
    return f
