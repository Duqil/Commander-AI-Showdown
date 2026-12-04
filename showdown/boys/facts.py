"""Card-text facts: what a card's rules text says, as short shared labels.

Card memory (cards.py) learns one number per card *name*. That is slow: a card
shows up in only some games, and a brand-new deck starts with nothing known
about any of its cards. Card-text facts fix that. They read each card's rules
text (the "oracle" text the bridge already sends, the same words as on
Scryfall) and turn it into a few plain labels:

    "Flying"                                    -> flying
    "When this creature enters, draw a card."   -> enters_trigger, draws
    "Destroy all creatures."                    -> destroys, hits_all
    A 6-mana 6/6                                -> big_spell, big_body

Every card with the same label shares one learned number per decision:

    "card:fact:cast:draws"       casting a card that draws
    "card:fact:attack:flying"    attacking with a flier
    "card:fact:hurt:engine"      removal aimed at a card with a "whenever" engine
    "card:fact:pick:ramp"        picking a ramp card from a search

So whatever Prime learns about "cards that draw" with one deck is already his
starting guess for every card that draws in a deck he has never played. The
card's own number (card memory) still learns on top, for the things the text
can't tell: "this card is better (or worse) than it reads". His opinion of a
card is the two added together.

Nothing here is written for one specific card, and no label says whether
something is good: each starts at 0 and Prime learns its weight himself.

The rules here are rough on purpose. A wrong label now and then is fine: it is
just one more input with a learned weight, and the card's own number can
correct it.
"""

from __future__ import annotations

import re
from functools import lru_cache

Features = dict[str, float]

PREFIX = "card:fact:"   # a card memory feature (cards.PREFIX), but shared by every card with the fact

# Keywords that can stand on a line of their own: "Flying, vigilance".
KEYWORDS = {
    "flying": "flying", "trample": "trample", "deathtouch": "deathtouch", "lifelink": "lifelink",
    "haste": "haste", "vigilance": "vigilance", "menace": "menace", "reach": "reach",
    "first strike": "first_strike", "double strike": "double_strike", "hexproof": "hexproof",
    "indestructible": "indestructible", "ward": "ward", "flash": "flash", "defender": "defender",
    "shroud": "hexproof", "protection": "protection", "infect": "infect", "toxic": "infect",
    "cascade": "cascade", "equip": "equip", "flashback": "second_use", "escape": "second_use",
    "unearth": "second_use", "embalm": "second_use", "encore": "second_use", "retrace": "second_use",
    "jump-start": "second_use", "disturb": "second_use", "blitz": "second_use", "dash": "second_use",
    "kicker": "kicker", "multikicker": "kicker", "cycling": "cycling", "convoke": "cheaper",
    "affinity": "cheaper", "improvise": "cheaper", "delve": "cheaper", "undying": "comes_back",
    "persist": "comes_back", "storm": "storm", "prowess": "prowess", "casualty": "casualty",
}

# (label, pattern) over the cleaned-up text, in lower case, with this card's own
# name written as "~". Kept to things that work for any deck.
PATTERNS = [
    # When things happen
    ("enters_trigger", r"\bwhen(ever)? (~|this \w+) enters"),
    ("leaves_trigger", r"\bwhen(ever)? (~|this \w+) (dies|leaves)"),
    ("attack_trigger", r"\bwhen(ever)? (~|this \w+) attacks"),
    ("hit_trigger", r"deals combat damage to (a player|an opponent)"),
    ("cast_trigger", r"\bwhenever you cast"),
    ("each_turn", r"\bat the beginning of"),
    ("watches_creatures", r"\bwhenever (a|an|another) (nontoken )?(creature|permanent)"),
    ("landfall", r"\bwhenever a land( you control)? enters"),
    # What it does
    ("draws", r"\bdraws? (a|an|two|three|four|x|that many|cards?)\b|\binto (your|its owner's) hand\b"
              r"|\bexile the top .{0,90}?\byou may (play|cast)"),
    ("counters_spell", r"\bcounter target"),
    ("destroys", r"\bdestroy (up to )?(\w+ )?(target|all|each)"),
    ("exiles", r"\bexile (up to )?(\w+ )?(target|all|each)"),
    ("bounces", r"return (target|all|each|up to)[^.]*to (its|their) owner'?s'? hands?"),
    ("deals_damage", r"\bdeals? (\d+|x|that much) damage(?! to you\b)|\bdeals? damage(?! to you\b)"),
    ("costs_me_life", r"damage to you\b|\byou lose (\d+|x|that much) life|\bpay (\d+|x) life"),
    ("hits_all", r"(?<!for )\b(all|each) (other )?(creatures?|nonland permanents?|permanents?|artifacts?|enchantments?)\b"),
    ("each_opponent", r"\beach (opponent|player)\b"),
    ("tokens", r"\bcreate[s]? (a|an|one|two|three|four|five|x|that many|\d+)\b"),
    ("plus_counters", r"\+1/\+1 counters?"),
    ("shrinks", r"-1/-1 counters?|\bgets? -\d+/-\d+|\bget -x/-x"),
    ("pumps", r"\bgets? \+\d+/\+\d+|\bget \+x/\+x"),
    ("anthem", r"\b(other )?creatures you control (get|have)\b"),
    ("gives_keyword", r"(?<!~ )\b(gains?|have|has) (flying|trample|haste|lifelink|deathtouch|indestructible|hexproof|vigilance|menace)"),
    ("tutor", r"\bsearch(es)? (your|their) library"),
    ("ramp", r"\badd \{|search(es)? your library for [^.]*\bland"),
    ("gains_life", r"\bgains? (\d+|x|that much) life"),
    ("drains", r"(?<!you )\b(loses?|lose) (\d+|x|that much) life"),
    ("discard", r"\bdiscards?\b"),
    ("from_graveyard", r"from (your|a|their) graveyard"),
    ("reanimates", r"from (your|a) graveyard (on)?to the battlefield"),
    ("copies", r"\bcopy (target|that|it)\b|\bcopies of\b"),
    ("steals", r"\bgain control of"),
    ("sacrifices", r"\bsacrifices? (a|an|another|two|x|\d+)\b"),
    ("taps_things", r"\btap (target|all|up to)"),
    ("untaps", r"\buntap (target|all|up to|~|this|each)"),
    ("restricts", r"\bcan'?t (attack|block|cast|be blocked|untap|activate|gain)"),
    ("unblockable", r"can'?t be blocked"),
    ("cost_cut", r"\bcosts? \{?\d?\}? ?less\b|\bcost \{\d+\} less|\bcosts? less to cast"),
    ("extra_turn", r"\bextra (turn|combat)"),
    ("protects", r"\b(protection from|hexproof|indestructible|prevent all)|(?<!be )regenerate"),
    ("mills", r"\bmills?\b"),
    ("scry", r"\b(scry|surveil)\b"),
    ("x_cost", r"\{x\}"),
    ("modal", r"\bchoose (one|two|three|any number)\b"),
]
_COMPILED = [(name, re.compile(rx)) for name, rx in PATTERNS]
_KW = "flying|trample|haste|lifelink|deathtouch|indestructible|hexproof|vigilance|menace|first strike|reach"
_LOSES = re.compile(rf"\blos(e|es) (all abilities|(?:(?:{_KW})(?:,| and|, and)? ?)+)")
_SELF_KEYWORD = re.compile(rf"~ (?:has|gains) ({_KW})")

TYPES = {"creature": "creature", "artifact": "artifact", "enchantment": "enchantment",
         "planeswalker": "planeswalker", "instant": "instant", "sorcery": "sorcery",
         "equipment": "equipment", "aura": "aura", "vehicle": "vehicle", "legendary": "legendary",
         "saga": "saga", "battle": "battle"}

_REMINDER = re.compile(r"\([^)]*\)")     # "(This creature can't be blocked...)" reminder text
_QUOTED = re.compile(r"\"[^\"]*\"")      # abilities this card *gives* something else (a token's text)
_ABILITY = re.compile(r"^[^:\"]*\{[^}]*\}[^:\"]*:")   # "{2}, {T}: ..." an activated ability


def clean_text(name: str, oracle: str) -> str:
    """The rules text in lower case, without reminder text, and with the card's
    own name (or its short name before the comma: "Kuja") replaced by "~"."""
    text = (oracle or "").replace("\\n", "\n")
    text = _REMINDER.sub("", text)
    for n in sorted({name, name.split(",")[0], name.split(" // ")[0]} - {""}, key=len, reverse=True):
        text = text.replace(n, "~")
    return text.lower()


def keyword_line(line: str) -> list[str] | None:
    """The labels of a line made only of keywords ("Flying, ward {2}"), else None."""
    out = []
    for part in line.split(","):
        part = part.strip()
        if not part:
            continue
        word = re.sub(r"[\s—–-]*(\{.*|\d+.*|x\b.*|from .*|for .*|—.*)$", "", part).strip()
        if word not in KEYWORDS:
            return None
        out.append(KEYWORDS[word])
    return out or None


@lru_cache(maxsize=4096)
def _facts(name: str, oracle: str, type_line: str, cmc: float, power: int | None, toughness: int | None) -> tuple[str, ...]:
    facts: list[str] = []

    def add(f: str) -> None:
        if f not in facts:
            facts.append(f)

    words = type_line.lower()
    for word, label in TYPES.items():
        if re.search(rf"\b{word}\b", words):
            add(label)
    if "land" in words.split():
        return tuple(facts)   # lands: mana.py already covers them
    if words:   # no type line: nothing known about the card, not even its cost
        add("cheap_spell" if cmc <= 2 else "mid_spell" if cmc <= 4 else "big_spell")
    if power is not None:
        if power >= 4 or (toughness or 0) >= 5:
            add("big_body")
        elif power <= 1:
            add("small_body")
    text = clean_text(name, oracle)
    for line in text.split("\n"):
        line = line.strip()
        kws = keyword_line(line)
        if kws:
            for k in kws:
                add(k)
            continue
        if _ABILITY.match(line):
            add("mana_ability" if re.search(r":\s*add\b", line) else "has_ability")
    plain = _QUOTED.sub("", text)
    # "loses flying", "loses all abilities": taking abilities away, the
    # opposite of having them. Label it, then drop those words so they don't
    # read as "flying" or "indestructible" (Colossus Hammer, Kenrith's Transformation).
    if _LOSES.search(plain):
        add("removes_abilities")
        plain = _LOSES.sub(" ", plain)
    # "~ has haste as long as...": a keyword of this card, not one it gives away.
    for kw in _SELF_KEYWORD.findall(plain):
        add(KEYWORDS[kw])
    for label, rx in _COMPILED:
        if rx.search(plain):
            add(label)
    # "Engine": something on the table that keeps doing things (a "whenever"
    # or "at the beginning of" trigger, or an ability to activate). Removal
    # aimed at an engine is often worth more than its size says.
    if any(f in facts for f in ("cast_trigger", "each_turn", "watches_creatures", "landfall",
                                "attack_trigger", "hit_trigger", "has_ability")):
        add("engine")
    return tuple(facts)


def facts(card: dict) -> tuple[str, ...]:
    """Every fact label of a card, from its name, type line, mana value, rules text and size."""
    if not card or not card.get("name") or card.get("face_down"):
        return ()
    power = card.get("power")
    toughness = card.get("toughness")
    return _facts(card.get("name", ""), card.get("oracle", "") or "", card.get("type", "") or "",
                  float(card.get("cmc", 0) or 0),
                  int(power) if isinstance(power, (int, float)) else None,
                  int(toughness) if isinstance(toughness, (int, float)) else None)


# Labels that are real keywords (what a creature *has*), as opposed to effects.
KEYWORD_LABELS = set(KEYWORDS.values())


def lost_keywords(source: dict | None) -> set[str] | None:
    """What a source's effect takes away: {"flying"} for Colossus Hammer,
    None (= every keyword) for "loses all abilities", empty if nothing."""
    if not source or not source.get("oracle"):
        return set()
    text = _QUOTED.sub("", clean_text(source.get("name", ""), source.get("oracle", "")))
    out: set[str] = set()
    for m in _LOSES.finditer(text):
        if m.group(2) == "all abilities":
            return None
        out.update(KEYWORDS[k] for k in re.findall(_KW, m.group(2)))
    return out


def keywords_taken(source: dict | None, target: dict) -> int:
    """How many of the target's own keywords the source's effect would take away.
    Colossus Hammer on a flyer: 1. On a creature without flying: 0."""
    lost = lost_keywords(source)
    if lost is not None and not lost:
        return 0
    has = current_keywords(target)   # what it has right now, if the bridge sent it
    if has is None:
        has = {f for f in facts(target) if f in KEYWORD_LABELS}
    return len(has) if lost is None else len(has & lost)


def current_keywords(card: dict) -> set[str] | None:
    """The card's keywords right now, as labels (bridge "keywords"), or None if not sent."""
    if "keywords" not in card:
        return None
    return {KEYWORDS[k] for k in card["keywords"] if k in KEYWORDS}


# Verbs about a card already on the battlefield: its keywords right now matter
# (an attacker that lost flying doesn't fly), not the printed ones.
ON_BOARD = ("attack", "hurt", "help")


def features(verb: str, card: dict) -> Features:
    """The shared fact features for doing ``verb`` (cast, use, attack, hurt, help, pick) with ``card``."""
    fs = list(facts(card))
    now = current_keywords(card) if verb in ON_BOARD else None
    if now is not None:
        fs = [f for f in fs if f not in KEYWORD_LABELS] + sorted(now)
    return {f"{PREFIX}{verb}:{f}": 1.0 for f in fs}


def is_fact_feature(name: str) -> bool:
    return name.startswith(PREFIX)
