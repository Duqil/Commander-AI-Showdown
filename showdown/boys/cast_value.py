"""Is a spell worth casting right now, beyond its own effect? (Adam, 2026-12-12)

Two inputs for the play choice, which Prime weighs against each other:

* ``spell_hits_nothing``: the bridge found that the spell's own effect has
  nothing to aim at right now. Example: "return up to one target artifact
  card ... from your graveyard" with no such card in my graveyard. With
  "up to" targets the cast is legal, but it does nothing.

* ``cast_triggers_mine``: how many of my other cards on the battlefield do
  something when I cast this spell ("whenever you cast an instant or sorcery
  spell, ...", magecraft, prowess). A spell that hits nothing can still be
  worth casting for those triggers, e.g. Wizards that burn every opponent.

Both are read from what the bridge sends and the cards' rules text, so they
work for any deck. They start with a guess (brain.py) and Prime learns how
much they matter.
"""

from __future__ import annotations

import re

from showdown.boys import threat

# "Whenever you cast an instant or sorcery spell", "whenever you cast or copy
# an instant or sorcery spell" (magecraft), "whenever you cast a noncreature
# spell", "whenever you cast an Aura, Equipment, or Vehicle spell", "whenever
# you cast your second spell each turn". Group 1 says which spells, group 2
# what comes after "spell" up to the comma ("from exile", "during an
# opponent's turn", "with mana value 4 or greater").
CAST_TRIGGER = re.compile(r"whenever you cast (?:or copy )?(.*?)\bspells?\b([^,.\n]*)", re.IGNORECASE)
REMINDER = re.compile(r"\([^)]*\)")  # "(Whenever you cast a noncreature spell, ...)" after Prowess
MODAL = re.compile(r"choose (?:one|two|three|up to|any number)|\bspree\b|\bescalate\b", re.IGNORECASE)

FILLER = {"a", "an", "your", "or", "and", "each", "turn", "that", "this"}
ORDER = {"first": 0, "second": 1, "third": 2}
COLORS = {"white": "W", "blue": "U", "black": "B", "red": "R", "green": "G"}

# Most triggers counted at full value: past this, more is still more but the
# number is capped so one huge board doesn't swamp everything else.
MAX_TRIGGERS = 6


def triggers(card: dict) -> list[tuple[str, str]]:
    """This card's "whenever you cast ..." triggers, as (which spells, condition after).

    Prowess counts as ("noncreature", ""), extort as ("", ""). Reminder text in brackets is left
    out, so "Prowess (Whenever you cast a noncreature spell, ...)" counts once.
    """
    text = REMINDER.sub("", card.get("oracle") or "")
    out = [(m.group(1).lower(), m.group(2).lower()) for m in CAST_TRIGGER.finditer(text)]
    # Keyword triggers: prowess (noncreature spells) and extort (any spell).
    # The bridge sends the card's current keywords; without them (old logs),
    # a line of rules text that starts with the keyword.
    if "keywords" in card:
        keywords = {k.lower().split(" ")[0] for k in card["keywords"]}
    else:
        keywords = {w.lower() for w in re.findall(r"^(prowess|extort)\b", text, re.IGNORECASE | re.MULTILINE)}
    if "prowess" in keywords:
        out.append(("noncreature", ""))
    if "extort" in keywords:
        out.append(("", ""))
    return out


def matches(spell: dict, which: str, after: str, state: dict, zone: str = "Hand") -> bool | None:
    """Would casting ``spell`` set off a trigger for ``which`` spells (+ condition ``after``)?

    None when it can't be told from here ("a spell that targets ..."): then
    the trigger isn't counted, rather than guessed.
    """
    ctype = spell.get("type", "").lower()
    if "land" in ctype:
        return False
    me = threat.me(state)
    cast_before = me.get("spells_cast_this_turn", 0)
    words = [w for w in re.findall(r"[a-z]+", which) if w not in FILLER and w != "copy"]
    types = []
    for w in words:
        if w in ORDER:
            if cast_before != ORDER[w]:
                return False
        elif w == "next":
            continue
        elif w == "noncreature":
            if "creature" in ctype:
                return False
        elif w == "permanent":
            if "instant" in ctype or "sorcery" in ctype:
                return False
        elif w == "multicolored":
            if len(set(re.findall(r"[WUBRG]", spell.get("cost", "")))) < 2:
                return False
        elif w == "colorless":
            if re.search(r"[WUBRG]", spell.get("cost", "")):
                return False
        elif w in COLORS:
            if COLORS[w] not in spell.get("cost", ""):
                return False
        elif w == "modal":
            if not MODAL.search(spell.get("oracle") or ""):
                return False
        elif w == "historic":
            types += ["artifact", "legendary", "saga"]
        else:
            types.append(w)  # card types and subtypes: "instant", "aura", "wizard"...
    if types and not any(t.rstrip("s") in ctype for t in types):
        return False
    my_turn = state.get("active_player") == state.get("you")
    if "other than your first" in after and cast_before < 1:
        return False
    if "during an opponent" in after and my_turn or "during your turn" in after and not my_turn:
        return False
    if "from exile" in after and zone != "Exile":
        return False
    if "other than your hand" in after and zone == "Hand":
        return False
    if "from your hand" in after and zone != "Hand":
        return False
    if "you don't own" in after:
        return False  # my own spells
    m = re.search(r"mana value (\d+) or greater", after)
    if m and spell.get("cmc", 0) < int(m.group(1)):
        return False
    if "target" in after:
        return None  # depends on what it targets: not known before casting
    return True


def cast_triggers(spell_card: dict, state: dict, zone: str = "Hand") -> int:
    """How many cast triggers of my other cards on the battlefield this spell sets off.

    My commander is left out: "feeds_my_commander" (commander.py) already
    covers it, and counting it twice would make it weigh double.
    """
    count = 0
    for card in threat.me(state).get("battlefield", []):
        if card.get("commander") or (card.get("id") is not None and card.get("id") == spell_card.get("id")):
            continue
        count += sum(1 for which, after in triggers(card) if matches(spell_card, which, after, state, zone))
    return count


def play_features(option: dict, state: dict) -> dict[str, float]:
    """The two inputs for a spell option (nothing for lands and abilities)."""
    if not option.get("is_spell"):
        return {}
    feats = {}
    if option.get("hits_nothing"):
        feats["spell_hits_nothing"] = 1.0
    n = cast_triggers(option.get("card", {}), state, option.get("zone", "Hand"))
    if n:
        feats["cast_triggers_mine"] = min(n, MAX_TRIGGERS) / 3  # 3 triggers = 1.0
    return feats
