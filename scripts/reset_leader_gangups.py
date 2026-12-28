"""One-off reset of the "gang-up with/against the leader" weights (Adam 2026-12-27).

Why: Prime learned to team up WITH the table's leader, twice. In Prime-c61
"offer a gang-up to the leader" had grown to +2.35 (it was -0.34 in c50),
"gang up against the leader" had dropped from +1.23 to -1.23, and the
dislike of teaming up with a far-ahead leader had worn down from -4 to -2.
The pull to offer a deal at all when the leader is in a gang-up without me
(to answer with a 2v2) had gone from +1 to -3.5 by Prime-c63.

The new reward cost (reward.py, "Teaming up with the leader") keeps pushing
back in every game from now on. This reset puts the leader-related gang-up
weights back at their starting values ONCE, so Prime doesn't have to
unlearn the old habit first. Nothing is banned: every number stays learnable.

Usage (from the repo folder; makes a backup next to the brain first):
    python scripts/reset_leader_gangups.py "boys/Kaiba Prime.json"            # dry run: shows the changes
    python scripts/reset_leader_gangups.py "boys/Kaiba Prime.json" --apply    # writes them
Only between rounds, never while a round is training that brain.
"""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from showdown.boys.brain import DEFAULT_WEIGHTS  # noqa: E402

# Decision kind -> the weights to put back at their start (DEFAULT_WEIGHTS, else 0).
LEADER_WEIGHTS = {
    "offer": ("gang_to_is_leader", "gang_against_is_leader", "gang_with_leader_lead", "gang_vs_leader_lead"),
    "answer": ("accept_from_leader", "accept_against_leader", "accept_with_leader_lead", "accept_vs_leader_lead"),
    # "The leader teamed up with someone: offer something" (start the answering 2v2).
    # Worn down from +1.0 to -3.5 by Prime-c63, so Prime seldom started that 2v2.
    "offer_whether": ("offer_vs_kingmaker",),
    "offer_type": ("type_gang_vs_kingmaker",),
}


def reset(brain: dict) -> list[tuple[str, float, float]]:
    """Change ``brain`` in place; return (name, before, after) for each change."""
    changes = []
    for kind, names in LEADER_WEIGHTS.items():
        w = brain["weights"].setdefault(kind, {})
        for name in names:
            start = DEFAULT_WEIGHTS.get(name, 0.0)
            before = w.get(name, start)
            if round(before, 4) != round(start, 4):
                w[name] = start
                changes.append((name, before, start))
    return changes


def main() -> None:
    path = Path(sys.argv[1])
    apply = "--apply" in sys.argv[2:]
    brain = json.loads(path.read_text())
    changes = reset(brain)
    for name, before, after in changes:
        print(f"{name:26} {before:7.3f} -> {after:7.3f}")
    if not changes:
        print("Nothing to change (already done?).")
    elif apply:
        backup = path.with_name(path.stem + "-before-leader-reset.json")
        shutil.copy2(path, backup)
        path.write_text(json.dumps(brain, indent=2))
        print(f"Written. Backup: {backup}")
    else:
        print("Dry run. Add --apply to write.")


if __name__ == "__main__":
    main()
