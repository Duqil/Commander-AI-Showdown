"""Trigger order: several of my abilities trigger at once, which resolves first?

Forge handover step 5, trigger order (Adam, 2026-12-21). Until now Forge's AI
put my simultaneous triggers on the stack in its own order. A Boy whose brain
has an "order" share in forge_hint_dropout orders them himself, with Forge's
order as a hint ("forge_suggested") that gets hidden more and more, like the
other handover steps. With no "order" share Forge keeps deciding, so this code
does nothing until it's switched on in the brain file.

The Boy picks the ability to RESOLVE next, one at a time (that's how a player
thinks: "make the token first, then pump everything"); the stack order is the
reverse. The inputs read the ability's rules text, never a card name:

  order_makes_things   it creates tokens or puts cards onto the battlefield
  order_counts_things  its size depends on a count ("for each", "equal to the
                       number of"): better after the makers
  order_pumps_all      it pumps or puts counters on all my creatures: better
                       after the makers
  order_draws          it draws cards (see more before the rest happens)
  order_removal        it destroys, exiles or deals damage to something

plus the source card's memory/text features (cards.py) under the verb
"order". All learnable; the starting values (brain.py) only say what a
player would think first: make things, then count and pump them.
"""

from __future__ import annotations

import re

from showdown.boys import cards

Features = dict[str, float]

MAKES = re.compile(r"\bcreates?\b|onto the battlefield")
COUNTS = re.compile(r"\bfor each\b|equal to the number|equal to (?:its|your|the) ")
PUMPS_ALL = re.compile(r"creatures you control get|counters? on each|each (?:other )?creature you control")
DRAWS = re.compile(r"\bdraws? (?:a|one|two|three|\w+) cards?|\bdraw a card")
REMOVAL = re.compile(r"\bdestroy|\bexile target|deals? \d+ damage|deals? damage")


def order_options(cands: list[dict], decision: dict, forge_next: int) -> list[Features]:
    """One option per ability still waiting: "this one resolves next".
    forge_next: the candidate index Forge would have resolve next."""
    state = decision["state"]
    options = []
    for c in cands:
        text = (c.get("description") or "").lower()
        o: Features = {"order_next": 1.0}
        if c["index"] == forge_next:
            o["forge_suggested"] = 1.0
        if MAKES.search(text):
            o["order_makes_things"] = 1.0
        if COUNTS.search(text):
            o["order_counts_things"] = 1.0
        if PUMPS_ALL.search(text):
            o["order_pumps_all"] = 1.0
        if DRAWS.search(text):
            o["order_draws"] = 1.0
        if REMOVAL.search(text):
            o["order_removal"] = 1.0
        o.update(cards.features("order", c, state))
        options.append(o)
    return options
