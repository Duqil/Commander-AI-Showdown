"""One-off "fair start" for card TYPE labels (Adam 2026-12-28).

Why: from c50 to c63, Prime slowly learned "creatures are bad": the input
"this spell is a creature" went from -1.9 to -4.6, and the card-text fact
"creature" from +0.8 to -1.8. Together a creature started about 6 points
behind any other spell, so good creatures (Sinister Concierge, Weaver of
Harmony) lost even to passing. The other type labels (enchantment +1.4,
equipment -0.5...) had drifted the same way, only less.

This puts every type label back at its start (0) ONCE. Nothing is banned or
forced: what a card does (its other card-text facts, its own card number,
the look-ahead) keeps its learned value, and the labels stay learnable. The
lasting part is in brain.py (TYPE_PULL): from now on these labels drift back
towards 0 a little after every game, so "it's a creature" can't grow into a
general dislike again.

Usage (from the repo folder; makes a backup next to the brain first):
    python scripts/fair_start_types.py "boys/Kaiba Prime.json"            # dry run: shows the changes
    python scripts/fair_start_types.py "boys/Kaiba Prime.json" --apply    # writes them
Only between rounds, never while a round is training that brain.
"""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from showdown.boys import cards  # noqa: E402
from showdown.boys.brain import DEFAULT_WEIGHTS  # noqa: E402


def fair_start(brain: dict) -> list[tuple[str, float, float]]:
    """Change ``brain`` in place; return (name, before, after) for each change."""
    changes = []
    general = brain.get("weights", {}).get("play", {})
    card_play = brain.get("cards", {}).get("play", {})   # saved without the "card:" prefix
    for where, prefix in ((general, ""), (card_play, cards.PREFIX)):
        for short in list(where):
            name = prefix + short
            if not cards.is_type_label(name):
                continue
            start = DEFAULT_WEIGHTS.get(name, 0.0)
            if round(where[short], 4) != round(start, 4):
                changes.append((name, where[short], start))
                where[short] = start
    return changes


def main() -> None:
    path = Path(sys.argv[1])
    apply = "--apply" in sys.argv[2:]
    brain = json.loads(path.read_text())
    changes = fair_start(brain)
    for name, before, after in sorted(changes, key=lambda c: -abs(c[1] - c[2])):
        print(f"{name:40} {before:7.3f} -> {after:7.3f}")
    if not changes:
        print("Nothing to change (already done?).")
    elif apply:
        backup = path.with_name(path.stem + "-before-fair-start-types.json")
        shutil.copy2(path, backup)
        path.write_text(json.dumps(brain, indent=2))
        print(f"Written. Backup: {backup}")
    else:
        print("Dry run. Add --apply to write.")


if __name__ == "__main__":
    main()
