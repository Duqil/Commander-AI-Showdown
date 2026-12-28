"""One-off nudge so Prime will sometimes betray a partner who ran away (Adam 2026-12-28).

Why: PR #130 lets a Boy turn on a gang-up partner who has run far ahead of
the table, through two new inputs: attack_runaway_partner and
hurt_runaway_partner (start +1.0). They sit next to the general dislike of
breaking a deal. A fresh Boy starts at attack_breaks_deal -1.0 and
hurt_partner -3.0, so +1.0 makes up for it. Prime has learned those down to
about -14 and -9.5 (Prime-c63), so +1.0 alone would leave betrayal a runaway
partner almost never tried.

This sets the two new inputs ONCE so that, for a runaway partner only,
Prime starts where a fresh Boy starts:
    attack_breaks_deal + attack_runaway_partner = -1.0 + 1.0 =  0.0
    hurt_partner       + hurt_runaway_partner   = -3.0 + 1.0 = -2.0
His general dislike of breaking deals stays exactly as learned. Nothing is
banned or forced: both new numbers stay learnable from here.

Usage (from the repo folder; makes a backup next to the brain first):
    python scripts/fair_start_runaway_betrayal.py "boys/Kaiba Prime.json"            # dry run: shows the changes
    python scripts/fair_start_runaway_betrayal.py "boys/Kaiba Prime.json" --apply    # writes them
Only between rounds, never while a round is training that brain. Run it once.
"""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from showdown.boys.brain import DEFAULT_WEIGHTS  # noqa: E402

# (decision kind, general dislike, runaway-partner input)
PAIRS = (("attack", "attack_breaks_deal", "attack_runaway_partner"),
         ("target", "hurt_partner", "hurt_runaway_partner"))


def nudge(brain: dict) -> list[tuple[str, float, float]]:
    """Change ``brain`` in place; return (name, before, after) for each change."""
    changes = []
    for kind, general, runaway in PAIRS:
        w = brain["weights"].setdefault(kind, {})
        fresh_total = DEFAULT_WEIGHTS[general] + DEFAULT_WEIGHTS[runaway]   # what a fresh Boy starts with
        learned = w.get(general, DEFAULT_WEIGHTS[general])
        before = w.get(runaway, DEFAULT_WEIGHTS[runaway])
        after = round(fresh_total - learned, 4)
        if after > before + 1e-4:   # only ever a nudge up (never undo Prime's own learning after this)
            w[runaway] = after
            changes.append((runaway, before, after))
    return changes


def main() -> None:
    path = Path(sys.argv[1])
    apply = "--apply" in sys.argv[2:]
    brain = json.loads(path.read_text())
    changes = nudge(brain)
    for name, before, after in changes:
        print(f"{name:26} {before:7.3f} -> {after:7.3f}")
    if not changes:
        print("Nothing to change (already done?).")
    elif apply:
        backup = path.with_name(path.stem + "-before-runaway-betrayal.json")
        shutil.copy2(path, backup)
        path.write_text(json.dumps(brain, indent=2))
        print(f"Written. Backup: {backup}")
    else:
        print("Dry run. Add --apply to write.")


if __name__ == "__main__":
    main()
