"""Does this target already have what the effect would give it?

Nelly Borca's attack trigger suspects a creature. Aiming it at a creature
that is already suspected changes nothing (Adam's replay notes, 2026-12-16):
another creature would have been suspected (and goaded) too. The same goes
for "target creature gains flying" on a flyer, tapping a tapped creature or
untapping an untapped one.

Read from what Forge says the effect does (its "api" and a few params) and
from the target as the game sees it now (its statuses and current keywords),
never from card names. The answer is the learnable input
``target_already_has`` (starts disliked, brain.py): sometimes it is still
right, for example when nothing better can be targeted.
"""

from __future__ import annotations

import re

# Forge's names for the states an "AlterAttribute" effect can set, and the
# status the bridge shows for them (StateSnapshot.statuses).
ATTRIBUTE_STATUS = {"suspected": "Suspected", "suspect": "Suspected", "saddled": "Saddled",
                    "solved": "Solved", "renowned": "Renowned", "monstrous": "Monstrous"}


def _keywords_given(params: dict) -> set[str]:
    """Keywords a Pump effect hands out: KW$ "Flying & Trample" -> {"flying", "trample"}."""
    kws = set()
    for part in re.split(r"\s*&\s*", params.get("KW", "")):
        name = part.strip().lower()
        if name and " " not in name and ":" not in name:  # plain keywords only, not "Protection:..."
            kws.add(name)
    return kws


def already_has(decision: dict, cand: dict) -> bool:
    """True when the effect would give ``cand`` nothing it doesn't already have."""
    if cand.get("is_player"):
        return False
    api = decision.get("api")
    params = decision.get("params", {}) or {}
    statuses = cand.get("statuses") or []
    you = decision.get("state", {}).get("you")
    if api == "AlterAttribute":
        wanted = {ATTRIBUTE_STATUS.get(a.strip().lower()) for a in params.get("Attributes", "").split(",")}
        wanted.discard(None)
        return bool(wanted) and wanted <= set(statuses)
    if api == "Goad":
        return any(s.startswith("Goaded") and you and you in s for s in statuses)
    if api == "Tap":
        return bool(cand.get("tapped"))
    if api == "Untap":
        return not cand.get("tapped")
    if api == "Pump" and not params.get("NumAtt") and not params.get("NumDef"):
        given = _keywords_given(params)
        have = {k.lower() for k in cand.get("keywords", [])}
        return bool(given) and given <= have
    return False
