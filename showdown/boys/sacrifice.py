"""Sacrifice as a cost: what it costs, and which creature to give up (Adam, 2026-12-13).

Some plays cost a creature: "Sacrifice a creature: target opponent gains
control of Jinxed Idol." Before this, Prime saw such an ability as free, and
Forge's AI then sacrificed its "worst" creature, which was often the
commander (Forge's rating gives a commander no extra value).

Two parts, both learnable (starting values in brain.py):

1. The price, as inputs on the play choice (``play_features``):
   sac_cost             this play sacrifices something
   sac_cost_commander   ... and only a commander could pay it
   sac_cost_card        ... the cheapest one is a real card: its mana value / 7
   sac_cost_token       ... the cheapest one is a token
   sac_cost_doomed      ... one of them is about to die anyway (blocked by a
                        bigger creature): sacrificing it costs next to nothing
   (A card someone else owns, or one that hurts me at my upkeep, counts as
   cheap; "commander" means MY commander, not one I stole.)
   same_ability_on_stack  my use of this very ability is already waiting on
                        the stack (using it again often does nothing more)
   dump_drawback        the play gives away my own permanent that hurts me at
                        my upkeep ("deals 2 damage to you")
   dump_drawback_early  ... and my next upkeep is still far away (1.0 right
                        after my own upkeep): waiting costs nothing yet, and
                        a cheaper creature (a token) may come along

2. Which creature goes (``pick_options``, the "sacrifice" choice), with
   Forge's pick as a hint (forge_suggested). Only Boys whose brain has a
   "sacrifice" share in forge_hint_dropout pick; others keep Forge's pick.

Nothing here looks at card names: only tokens, commanders, mana value,
combat and rules-text patterns.
"""

from __future__ import annotations

import re
from typing import Any

from showdown.boys import combat

Features = dict[str, float]

# "At the beginning of your upkeep, Jinxed Idol deals 2 damage to you",
# "At the beginning of your upkeep, you lose 1 life", "... sacrifice a creature".
UPKEEP_HARM = re.compile(
    r"at the beginning of your upkeep,[^.]*(damage to you|you lose \d+ life|you lose x life|sacrifice a)",
    re.IGNORECASE)
# Creatures that come back: "return ... from your graveyard to the battlefield", undying, persist...
COMES_BACK = re.compile(r"return (it|this card|this creature)[^.]*from your graveyard|"
                        r"\b(undying|persist|unearth|encore|embalm|eternalize|escape)\b", re.IGNORECASE)
# A creature that goes away at the end of the turn anyway.
LEAVES_AT_END = re.compile(r"at the beginning of (the|your) end step, (sacrifice|exile) (it|this)", re.IGNORECASE)


def _flag(condition: bool) -> float:
    return 1.0 if condition else 0.0


def _power(card: dict) -> int:
    return int(card.get("power") or 0)


def _deathtouch(card: dict) -> bool:
    kws = [str(k).lower() for k in (card.get("keywords") or []) + (card.get("gained_keywords") or [])]
    return any(k.startswith("deathtouch") for k in kws)


def doomed(card: dict, state: dict[str, Any]) -> bool:
    """Is this creature about to die anyway?

    In combat, once blocks are known: the creatures fighting it deal at least
    its remaining toughness (or one has deathtouch). Also a creature its own
    text sacrifices or exiles at the end of the turn. A guess: tricks and
    first strike can still change the fight.
    """
    if LEAVES_AT_END.search(card.get("oracle") or ""):
        return True
    if state.get("phase") not in combat.AFTER_BLOCKS or "power" not in card:
        return False
    cid = card.get("id")
    everyone = [c for p in state.get("players", []) for c in p.get("battlefield", [])]
    if card.get("blocking"):
        foes = [c for c in everyone if c.get("id") in set(card.get("blocks") or [])]
    elif card.get("attacking"):
        foes = [c for c in everyone if c.get("blocking") and cid in (c.get("blocks") or [])]
    else:
        return False
    if not foes:
        return False
    left = int(card.get("toughness") or 0) - int(card.get("damage") or 0)
    return any(_deathtouch(f) and _power(f) > 0 for f in foes) or sum(_power(f) for f in foes) >= left


def comes_back(card: dict) -> bool:
    return bool(COMES_BACK.search(card.get("oracle") or ""))


def my_commander(card: dict, state: dict[str, Any]) -> bool:
    """My own commander (a stolen commander is someone else's: losing it costs me little)."""
    return bool(card.get("commander")) and card.get("owner", state.get("you")) == state.get("you")


def stolen(card: dict, state: dict[str, Any]) -> bool:
    """A card I control but someone else owns (I took it, or they handed it to me)."""
    return card.get("owner", state.get("you")) != state.get("you")


def hurts_me(card: dict) -> bool:
    """A permanent that hurts whoever controls it at their upkeep: good riddance."""
    return bool(UPKEEP_HARM.search(card.get("oracle") or ""))


def keep_value(card: dict, state: dict[str, Any]) -> float:
    """How much I'd miss this card, for finding the cheapest one to give up
    (only to describe the price; the pick itself is learned)."""
    if doomed(card, state) or hurts_me(card):
        return 0.0
    if card.get("token"):
        return 0.1 + _power(card) / 20
    value = card.get("cmc", 0) / 7 + _power(card) / 10
    if comes_back(card) or stolen(card, state):
        value /= 3
    if my_commander(card, state):
        value += 5.0
    return value


def _my_upkeep_distance(state: dict[str, Any]) -> float:
    """How far my next upkeep is, as a share of a full round: 1.0 on my own
    turn (my upkeep just passed), 1/N on the turn of the player right before me."""
    alive = [p["name"] for p in state.get("players", []) if not p.get("lost")]
    me, active = state.get("you"), state.get("active_player")
    if me not in alive or active not in alive:
        return 0.0
    n = len(alive)
    steps = (alive.index(me) - alive.index(active)) % n
    return 1.0 if steps == 0 else steps / n


def gives_away_drawback(option: dict) -> bool:
    """The play hands this very permanent to an opponent (no card target),
    and the permanent hurts its controller at their upkeep."""
    card = option.get("card", {})
    if not UPKEEP_HARM.search(card.get("oracle") or ""):
        return False
    for e in option.get("effects", []):
        if e.get("api") == "GainControl" and "Opponent" in (e.get("params", {}).get("ValidTgts") or ""):
            return True
    return False


def same_on_stack(option: dict, state: dict[str, Any]) -> bool:
    """My use of this card's ability is already waiting on the stack."""
    if option.get("is_spell") or option.get("is_land"):
        return False
    cid = option.get("card", {}).get("id")
    me = state.get("you")
    return any(s.get("kind") == "ability" and s.get("controller") == me and s.get("card", {}).get("id") == cid
               for s in state.get("stack", []))


def play_features(option: dict, state: dict[str, Any]) -> Features:
    """The price inputs for one play option (see the module text)."""
    out: Features = {}
    if same_on_stack(option, state):
        out["same_ability_on_stack"] = 1.0
    if gives_away_drawback(option):
        out["dump_drawback"] = 1.0
        out["dump_drawback_early"] = _my_upkeep_distance(state)
    price = option.get("sacrifice_cost")
    if not price or not price.get("candidates"):
        return out
    cands = price["candidates"]
    cheapest = min(cands, key=lambda c: keep_value(c, state))
    out["sac_cost"] = float(price.get("amount", 1) or 1)
    out["sac_cost_commander"] = _flag(my_commander(cheapest, state))
    out["sac_cost_token"] = _flag(bool(cheapest.get("token")))
    out["sac_cost_doomed"] = _flag(doomed(cheapest, state))
    real = not (cheapest.get("token") or my_commander(cheapest, state) or doomed(cheapest, state)
                or hurts_me(cheapest) or stolen(cheapest, state))
    out["sac_cost_card"] = cheapest.get("cmc", 0) / 7 if real else 0.0
    return out


def pick_options(decision: dict[str, Any]) -> list[Features]:
    """One option per creature (or permanent) that could be sacrificed."""
    state = decision["state"]
    suggested = decision.get("suggested")
    out = []
    for c in decision["candidates"]:
        out.append({
            "sac_pick": 1.0,
            "forge_suggested": _flag(c.get("index") == suggested),
            "sac_pick_commander": _flag(my_commander(c, state)),
            "sac_pick_token": _flag(bool(c.get("token"))),
            "sac_pick_card": 0.0 if c.get("token") else c.get("cmc", 0) / 7,
            "sac_pick_power": _power(c) / 10,
            "sac_pick_doomed": _flag(doomed(c, state)),
            "sac_pick_comes_back": _flag(comes_back(c)),
            # Someone else's card I control: it was never mine to keep.
            "sac_pick_stolen": _flag(stolen(c, state)),
            # A permanent that hurts me at my upkeep (when an artifact can pay too).
            "sac_pick_hurts_me": _flag(hurts_me(c)),
            "sac_pick_creature": _flag("Creature" in c.get("type", "")),
        })
    return out
