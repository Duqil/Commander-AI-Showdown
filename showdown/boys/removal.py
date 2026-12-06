"""Removal that works: ward, holding instant removal, and board wipes.

Three things a good player checks before pointing removal at something, and
none of them looks at card names (everything is read from rules text):

1. Ward. "Ward {2}" means: when this becomes the target of an opponent's
   spell or ability, counter it unless that player pays {2}. Casting removal
   at it without 2 spare mana just throws the removal away. Better: wait
   until you can pay, or pick another target.

2. Instant removal. Swords to Plowshares can wait for the opponent's turn:
   remove the creature that actually attacks you, or answer what they cast.
   Firing it in your own main phase with nothing urgent going on wastes that.
   Keeping mana up for it is part of the same plan.

3. Board wipes. "Destroy all creatures" or "each player sacrifices a
   creature" hits everyone, you included. Worth it when the others lose more
   than you do. A wipe that costs a gang-up partner more than the player
   you're both after breaks the deal (showdown/deals.py, Adam 2026-11-24).
"""

from __future__ import annotations

import re

from showdown.boys import mana, threat, timing, facts

# "Ward {2}", "Ward {1}{U}". Ward that costs life or cards isn't mana: skipped.
_WARD = re.compile(r"\bward\s*((?:\{[^}]+\})+)", re.I)
_SYMBOL = re.compile(r"\{([^}]+)\}")


def ward_cost(card: dict) -> int:
    """How much mana its ward asks for (0 = no ward, or ward that isn't mana)."""
    m = _WARD.search(card.get("oracle", "") or "")
    if not m:
        return 0
    total = 0
    for sym in _SYMBOL.findall(m.group(1)):
        total += int(sym) if sym.isdigit() else 1
    return total


def spare_mana(player: dict, cost: int) -> int:
    """Mana left after paying ``cost`` (targets are chosen before paying)."""
    return mana.untapped_mana(player) - cost


def ward_unpayable(card: dict, player: dict, cost: int) -> bool:
    """An opponent's card whose ward we couldn't pay after paying ``cost``."""
    ward = ward_cost(card)
    return ward > 0 and spare_mana(player, cost) < ward


def cost_still_to_pay(decision: dict, player: dict) -> int:
    """Mana the spell choosing targets still has to pay. A spell being cast
    picks targets before paying; a permanent already out (an "enters" or
    activated ability) is roughly paid for already."""
    source = decision.get("source", {}) or {}
    on_board = any(c.get("id") == source.get("id") for c in player.get("battlefield", []))
    return 0 if on_board else source.get("cmc", 0) or 0


def best_target(state: dict) -> dict | None:
    """The opponent creature removal would most likely go for: the biggest
    hitter of the biggest threat (power, then mana value)."""
    creatures = [(threat.threat_score(p), c.get("power", 0), c.get("cmc", 0), c)
                 for p in threat.opponents(state) for c in threat.creatures(p)]
    if not creatures:
        return None
    return max(creatures, key=lambda t: (t[1], t[2], t[0]))[3]


def removal_features(option: dict, state: dict, my_main: bool, removes) -> dict[str, float]:
    """Play features for a removal spell (``removes`` reads its text, deals.removes).

    removal_ward_unpayable: the creature it would go for has ward I couldn't
      pay after casting it. Wait a turn, or keep the mana up.
    instant_removal_no_rush: instant-speed removal in my own main phase, while
      nothing is attacking me or dealing damage. It could wait for their turn.
    """
    card = option.get("card", {})
    if not option.get("is_spell") or not removes(card.get("oracle", "") or ""):
        return {}
    me = threat.me(state)
    feats: dict[str, float] = {}
    target = best_target(state)
    cost = card.get("cmc", 0) + option.get("max_x", 0)
    if target is not None and ward_unpayable(target, me, cost):
        feats["removal_ward_unpayable"] = 1.0
    if my_main and timing.instant_speed(option) and not urgent(state):
        feats["instant_removal_no_rush"] = 1.0
    return feats


# Card-text facts of a spell meant for enemies, and of one meant for friends.
ENEMY_FACTS = {"destroys", "exiles", "bounces", "deals_damage", "shrinks", "taps_things", "restricts", "steals"}
FRIEND_FACTS = {"pumps", "protects", "gives_keyword", "plus_counters", "untaps"}
_TARGET = re.compile(r"\btarget ((?:nonland |nontoken |tapped |untapped )*(?:creature|artifact|enchantment|planeswalker|permanent)s?"
                     r"(?:(?:,| or|, or) (?:creature|artifact|enchantment|planeswalker|vehicle|permanent)s?)*)([^.,;]*)")


def only_my_targets(option: dict, state: dict) -> bool:
    """A spell meant for enemies (tap, destroy, exile, damage...) whose targets
    on the table right now are all mine: Stall Out with my own creature as the
    only creature around. A learnable dislike, not a ban: tapping my own
    goaded creature so it can't hit my partner is still a play (Adam, 2026-12-06).

    Only simple cases: one "target <permanent kind>" that can't hit players,
    no "you control" / "an opponent controls" limit, and nothing friendly on
    the card (a pump or protection could be meant for my own creature)."""
    card = option.get("card", {})
    if not option.get("is_spell"):
        return False
    labels = set(facts.facts(card))
    if not labels & ENEMY_FACTS or labels & FRIEND_FACTS or "hits_all" in labels:
        return False
    text = facts.clean_text(card.get("name", ""), card.get("oracle", "") or "")
    if "any target" in text or re.search(r"target (player|opponent)", text):
        return False
    m = _TARGET.search(text)
    if not m or re.search(r"\b(you|an opponent|your opponents) controls?\b", m.group(2)):
        return False
    kinds = set(re.findall(r"creature|artifact|enchantment|planeswalker|vehicle|permanent", m.group(1)))
    nonland = "nonland" in m.group(1)

    def fits(c: dict) -> bool:
        types = (c.get("type") or "").lower()
        if "permanent" in kinds:
            return not (nonland and "land" in types.split())
        return any(k in types for k in kinds)

    me = state.get("you")
    mine = theirs = 0
    for p in state.get("players", []):
        if p.get("lost"):
            continue
        n = sum(1 for c in p.get("battlefield", []) if fits(c))
        if p.get("name") == me:
            mine += n
        else:
            theirs += n
    return mine > 0 and theirs == 0


def urgent(state: dict) -> bool:
    """Is something hurting me right now? Danger is high (an opponent could
    hit me for half my life), or an opponent's card dealt 3+ damage last round."""
    if threat.danger_to_me(state) >= 0.5:
        return True
    return any((c.get("recent_damage") or 0) >= 3 for p in threat.opponents(state) for c in p.get("battlefield", []))


def taps_out_holding_removal(option: dict, state: dict, my_main: bool, removes) -> dict[str, float]:
    """Casting this (at sorcery speed) leaves too little mana for the instant
    removal I hold, while an opponent has a creature worth removing."""
    card = option.get("card", {})
    if not my_main or not option.get("is_spell") or timing.instant_speed(option):
        return {}
    me = threat.me(state)
    held = [c.get("cmc", 0) for c in mana.spells_in_hand(me)
            if c.get("id") != card.get("id") and mana.is_instant_speed(c) and removes(c.get("oracle", "") or "")]
    if not held or best_target(state) is None:
        return {}
    left = mana.untapped_mana(me) - card.get("cmc", 0) - option.get("max_x", 0)
    return {"taps_out_holding_removal": 1.0} if left < min(held) else {}


# --- board wipes --------------------------------------------------------------------

_DESTROY_ALL = re.compile(r"(destroy|exile) all (other )?(creatures|nonland permanents|permanents|artifacts and creatures)", re.I)
_SHRINK_ALL = re.compile(r"(all|each) (other )?creatures? gets? -(\d+)/-(\d+)", re.I)
_DAMAGE_ALL = re.compile(r"deals (\d+) damage to each creature", re.I)
_EACH_SACRIFICES = re.compile(r"each player sacrifices (a|an|one) creature", re.I)


def creature_value(card: dict) -> float:
    """What losing this creature costs: mana value plus power, double for a commander."""
    value = (card.get("cmc") or 0) + max(0, card.get("power") or 0)
    return value * (2 if card.get("commander") else 1)


def wipe_losses(card: dict, state: dict) -> dict[str, float] | None:
    """What each player would lose to this board wipe, or None if it isn't one.

    Read from text: destroy/exile all creatures, all creatures get -X/-X,
    N damage to each creature, each player sacrifices a creature (each
    player gives up their least valuable one).
    """
    text = card.get("oracle", "") or ""
    dies = None
    if _DESTROY_ALL.search(text):
        dies = lambda c: True
    elif (m := _SHRINK_ALL.search(text)):
        dies = lambda c, n=int(m.group(4)): (c.get("toughness") or 0) <= n
    elif (m := _DAMAGE_ALL.search(text)):
        dies = lambda c, n=int(m.group(1)): (c.get("toughness") or 0) <= n
    losses: dict[str, float] = {}
    for p in state.get("players", []):
        if p.get("lost"):
            continue
        mine = threat.creatures(p)
        if dies is not None:
            losses[p["name"]] = sum(creature_value(c) for c in mine if dies(c))
        elif _EACH_SACRIFICES.search(text):
            losses[p["name"]] = min((creature_value(c) for c in mine), default=0.0)
        else:
            return None
    return losses


def wipe_breaks_gang_up(losses: dict[str, float], me: str, deal: dict) -> bool:
    """A gang-up is two players teaming up on someone too big (Adam, 2026-11-24).
    A wipe that costs my partner more than it costs our target hurts the
    team more than the target: that breaks the deal. Costing my partner more
    than me is fine."""
    if deal.get("kind") != "gang_up" or not deal.get("against"):
        return False
    partner = deal["b"] if deal.get("a") == me else deal["a"]
    return losses.get(partner, 0.0) > losses.get(deal["against"], 0.0)


def wipe_features(option: dict, state: dict, deals: dict) -> dict[str, float]:
    """Is this board wipe worth it? Compares what I lose with what the others lose.

    wipe_my_share: my part of everything the wipe destroys (0 = only others lose).
    wipe_good_trade: the biggest threat loses more than I do.
    wipe_partner_share: my deal partners' part of it (they won't like that).
    wipe_breaks_deal: it costs a gang-up partner more than our target (the deal breaks).
    """
    card = option.get("card", {})
    if not option.get("is_spell"):
        return {}
    losses = wipe_losses(card, state)
    if not losses:
        return {}
    total = sum(losses.values())
    if total <= 0:
        return {"wipe_hits_nothing": 1.0}
    me = state.get("you")
    leader = threat.leader(state)
    partners = set(deals.get("protected", []))
    feats = {
        "wipe_my_share": losses.get(me, 0.0) / total,
        "wipe_good_trade": float(leader is not None and leader != me and losses.get(leader, 0.0) > losses.get(me, 0.0)),
        "wipe_partner_share": sum(v for k, v in losses.items() if k in partners) / total,
        "wipe_breaks_deal": float(any(wipe_breaks_gang_up(losses, me, d) for d in deals.get("active", []))),
    }
    return {k: v for k, v in feats.items() if v}
