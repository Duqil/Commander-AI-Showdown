"""One-off "fair start" for answers on other players' turns (Adam 2026-12-13).

Why: in Prime-c43, casting anything on another player's turn had piled up
small learned dislikes ("cast a spell" -2.8, "instant" -1.3, "not my turn"
-0.6, "this is a bounce card" -1.6...). Together they were about 8 points
behind passing, while a clearly good bounce only adds about 4 from the
look-ahead. So Prime waited even at good moments.

This resets those dislikes ONCE. Nothing is banned or forced: every number
stays learnable, and the look-ahead (what_if_gain) still decides which
moments are good. After the reset:

  * off-turn spell, no look-ahead (a quiet moment): about -2 (still waits),
  * off-turn spell at a moment the look-ahead checks, gain 0: about -0.3,
  * so a play the look-ahead calls clearly good (gain ~0.5+) beats passing.

Own main phase stays the same: the "instant" and "reactive spell" dislikes
move into their "on my main" versions instead of disappearing.

Usage (from the repo folder; makes a backup next to the brain first):
    python scripts/fair_start_answers.py "boys/Kaiba Prime.json"            # dry run: shows the changes
    python scripts/fair_start_answers.py "boys/Kaiba Prime.json" --apply    # writes them
Only between rounds, never while a round is training that brain.
"""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

OFF_TURN_BASE = -2.0       # spell + spell_off_turn after the reset
LOOK_AHEAD_KNOWN = 1.7     # what_if_known: a checked moment starts near even
# Card-memory labels (card text facts / roles) for answers: negative ones go to 0.
ANSWER_LABELS = ("role:bounce", "role:counter", "role:removal", "fact:cast:bounces",
                 "fact:cast:counters_spell", "fact:cast:destroys", "fact:cast:exiles")


def fair_start(brain: dict) -> list[tuple[str, float, float]]:
    """Change ``brain`` in place; return (name, before, after) for each change."""
    w = brain["weights"]["play"]
    changes = []

    def put(name: str, value: float, where: dict | None = None) -> None:
        where = w if where is None else where
        before = where.get(name, 0.0)
        if round(before, 4) != round(value, 4):
            where[name] = round(value, 4)
            changes.append((name, before, round(value, 4)))

    # Move the general instant / reactive dislikes into their "on my main" versions.
    for general, mine in (("instant_speed_spell", "instant_on_my_main"), ("reactive_spell", "reactive_on_my_main")):
        moved = w.get(general, 0.0)
        if moved:
            put(mine, w.get(mine, 0.0) + moved)
            put(general, 0.0)
    put("spell_off_turn", OFF_TURN_BASE - w.get("spell", 0.0))
    put("what_if_known", LOOK_AHEAD_KNOWN)
    put("respond_to_opponent", 0.0)
    put("pass_with_opponent_stack", 0.0)
    card_play = brain.get("cards", {}).get("play", {})
    for label in ANSWER_LABELS:
        if card_play.get(label, 0.0) < 0:
            put(label, 0.0, card_play)
    return changes


def main() -> None:
    path = Path(sys.argv[1])
    apply = "--apply" in sys.argv[2:]
    brain = json.loads(path.read_text())
    changes = fair_start(brain)
    for name, before, after in changes:
        print(f"{name:28} {before:7.3f} -> {after:7.3f}")
    if not changes:
        print("Nothing to change (already done?).")
    elif apply:
        backup = path.with_name(path.stem + "-before-fair-start-answers.json")
        shutil.copy2(path, backup)
        path.write_text(json.dumps(brain, indent=2))
        print(f"Written. Backup: {backup}")
    else:
        print("Dry run. Add --apply to write.")


if __name__ == "__main__":
    main()
