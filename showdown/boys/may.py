""""You may ...": use an optional triggered ability, or not?

Forge handover step 5, "may" choices (Adam, 2026-12-21). Until now Forge's AI
answered every optional trigger of mine ("When Mister Negative enters, you
may exchange your life total with target opponent", "you may draw a card",
"you may pay {2}. If you do, ..."). A Boy whose brain has a "may" share in
forge_hint_dropout answers himself, with Forge's answer as a hint
("forge_suggested") that gets hidden more and more, like the other handover
steps. With no "may" share Forge keeps deciding, so this code does nothing
until it's switched on in the brain file.

Two options, "yes" and "no". The inputs read the ability's rules text, never
a card name:

  may_yes               bias for saying yes (most "may" abilities help me)
  may_has_cost          it asks me to pay something (mana, life, a card,
                        a sacrifice) first
  may_draw              it draws me cards
  may_life_swap_gain    it exchanges life totals: how much I'd gain if I swap
                        with the healthiest opponent (-1..1, 40 life = 1)
  may_lose_life         it makes me lose life
  may_mill_me           it mills or discards my own cards

plus the source card's memory/text features (cards.py) under the verb "may".
All learnable; the starting values (brain.py) only say what a player would
think first: free help is a yes, a life swap is a yes when I'm behind.
"""

from __future__ import annotations

import re

from showdown.boys import cards, threat

Features = dict[str, float]

COST = re.compile(r"\b(?:you may pay|pay \{|pay \d+ life|sacrifice|discard|you may tap|you may exile a card from your hand)")
DRAW = re.compile(r"\bdraws? (?:a|one|two|three|\w+) cards?|\bdraw a card")
SWAP = re.compile(r"exchange (?:your )?life totals?")
LOSE = re.compile(r"\byou lose \d+ life|\blose \d+ life")
MILL_ME = re.compile(r"\bmill|\bput the top \w+ cards? of your library into your graveyard")


def _flag(b: bool) -> float:
    return 1.0 if b else 0.0


def text_of(decision: dict) -> str:
    return (decision.get("description") or "").lower()


def may_options(decision: dict) -> list[Features]:
    """[yes, no] for one optional trigger."""
    state = decision["state"]
    text = text_of(decision)
    forge_yes = decision.get("suggested")
    yes: Features = {"may_yes": 1.0}
    no: Features = {"may_no": 1.0}
    if forge_yes is not None:
        (yes if forge_yes else no)["forge_suggested"] = 1.0
    if COST.search(text):
        yes["may_has_cost"] = 1.0
    if DRAW.search(text):
        yes["may_draw"] = 1.0
    if LOSE.search(text):
        yes["may_lose_life"] = 1.0
    if MILL_ME.search(text):
        yes["may_mill_me"] = 1.0
    if SWAP.search(text):
        me = threat.me(state)
        opps = threat.opponents(state)
        if opps:
            best = max(p.get("life", 0) for p in opps)
            yes["may_life_swap_gain"] = max(-1.0, min(1.0, (best - me.get("life", 0)) / 40))
    source = decision.get("source") or {}
    yes.update(cards.features("may", source, state))
    return [yes, no]
