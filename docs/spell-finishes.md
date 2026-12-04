# Spell finishes (watcher only)

The viewer and the replay site now add three kinds of orange lines to the game log:

- **Spell finish possible** (start of a player's main phase): the spells in hand plus the mana on
  the table could finish someone this turn. Only shown when spells are part of the plan.
- **didn't take the spell finish** (end of that turn): the chance wasn't used. Often the estimate
  was too hopeful (blockers, counterspells, colours), sometimes it was a real miss.
- **X finished Y!** (with a banner): the story of the turn: spells cast, what dealt the damage,
  damage doublers, life before and after, and how many players went out that turn.

Each moment gets a **wild** score: 2 per spell, 1 per extra damage source, 4 per extra player
finished at once, 2 for a damage doubler, 1 per 10 damage, +1 if no combat was needed.

List the wildest moments of your saved games (careful: "finish" lines tell who went out):

    python -m showdown.finishes                 # every game in games/
    python -m showdown.finishes games/X.json.gz --top 5

No bot sees these lines and no reward uses them, so training is unchanged. The estimate reads card
text with a few general patterns (no card names): "deals N damage to any target / each opponent",
"loses N life", "+N/+0" pumps, haste creatures, "whenever you cast a ... spell, deals N damage to
each opponent" engines and "deals double that damage" doublers. It ignores mana colours and
counterspells, and assumes blockers chump the biggest attackers.

Code: `showdown/finishes.py`. Older replays get the lines the next time the replay workflow runs
(`python -m pages.prepare_replays`); saved games get them when opened in the viewer.
