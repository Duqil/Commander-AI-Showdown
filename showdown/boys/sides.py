"""Whose side wins? Effects that give or take abilities from many creatures at once.

Some cards change a whole group of creatures, with no target to choose:

    "All creatures lose all abilities until end of turn."      (both sides)
    "Creatures you control have flying."                        (my side)
    "Creatures your opponents control lose flying."             (their side)

Whether that is good depends on the board right now. Wiping all abilities
when my creatures are plain and theirs are full of tricks is great; when my
board is the one with the abilities, it hurts me. Giving my creatures flying
while nobody else can fly or has reach makes my whole board nearly
unblockable.

This file reads the card's rules text (no card names), works out which side
each sentence touches and what it gives or takes, and compares that with the
creatures on the table, using the keywords each creature has right now (the
bridge's "keywords", see facts.current_keywords). The result is a handful of
inputs for the play decision and the mode decision. Each one is learned like
any other input; brain.py gives them a mild starting guess.

    side_loses_mine      my creatures lose abilities      (count, /5)
    side_loses_theirs    their creatures lose abilities   (count, /5)
    side_gains_mine      my creatures gain keywords       (count, /5)
    side_gains_theirs    their creatures gain keywords    (count, /5)
    evasion_gain_mine    more of my power that nobody can block (flying with
                         no flyer or reach on the other side), /10
    evasion_gain_theirs  more of their power that I can't block, /10

Targeted effects ("target creature loses flying", equipment, auras) are not
handled here: the target decision has its own inputs for those
(features.target_options, facts.keywords_taken).
"""

from __future__ import annotations

import re

from showdown.boys import facts, threat

Features = dict[str, float]

KEYWORDS = facts._KW            # "flying|trample|haste|..."
COUNT_SCALE = 5.0               # 5 abilities lost or gained = 1.0
POWER_SCALE = 10.0              # 10 power that can't be blocked = 1.0

# Who a sentence is about. Checked in this order; the first match wins.
_THEIRS = re.compile(r"\bcreatures? (your opponents control|you don'?t control|(target|each) opponent controls)")
_MINE = re.compile(r"\b(other )?(?:(\w+?)s? )?(creatures )?you control\b")
_BOTH = re.compile(r"\b(all|each) (other )?(nontoken )?creatures?\b")
_TARGETED = re.compile(r"\b(target|enchanted|equipped|that|this) creature\b")
_LOSE_ALL = re.compile(r"\blose (all abilities)|\bloses all abilities")
_LOSE = re.compile(rf"\blos(?:e|es) ((?:(?:{KEYWORDS})(?:,| and|, and)? ?)+)")
_GAIN = re.compile(rf"\b(?:have|gain|has|gains) ((?:(?:{KEYWORDS})(?:,| and|, and)? ?)+)")
_MODE_LINE = re.compile(r"^\s*(\+|•|[\-–—]\s*\{)")   # a mode of a modal spell ("+ {1} — ...", "• ...")


def _keywords_in(words: str) -> set[str]:
    return {facts.KEYWORDS[k] for k in re.findall(KEYWORDS, words)}


# Words that can stand before "you control" without being a creature type.
_NOT_A_TYPE = {"creature", "permanent", "then", "and", "or", "that", "the", "all", "each", "nontoken",
               "token", "untapped", "tapped", "attacking", "blocking", "other", "card", "spell"}


def _kind(word: str | None) -> str | None:
    """"knight" in "other Knights you control"; None for all creatures."""
    return None if not word or word in _NOT_A_TYPE else word


def _fits(card: dict, kind: str | None) -> bool:
    if kind is None:
        return True
    if kind == "commander":
        return bool(card.get("commander"))
    return kind in (card.get("type") or "").lower()


_ONE_OF = re.compile(r"\b(target|the|that|this|equipped|enchanted|modified)(\s+\w+)?\s*$")


def _single(sentence: str, m: re.Match) -> bool:
    """"target creature you control", "equipped creatures you control": one
    creature (or a few picked ones), not the whole group."""
    return bool(_ONE_OF.search(sentence[:m.start()]) or _TARGETED.search(sentence[:m.start()])
                or (m.group(2) or "") in ("target", "equipped", "enchanted", "modified"))


def effects(text: str) -> list[tuple[str, str | None, set[str] | None, set[str]]]:
    """(side, creature type or None, keywords lost (None = all abilities), keywords gained)
    for every sentence of ``text`` that changes a group of creatures. side is mine/theirs/both."""
    out = []
    for sentence in re.split(r"[.\n]", text):
        if not sentence.strip():
            continue
        loses_all = bool(_LOSE_ALL.search(sentence))
        lost = None if loses_all else (set().union(*(_keywords_in(m.group(1)) for m in _LOSE.finditer(sentence)))
                                        if _LOSE.search(sentence) else set())
        # "can't have or gain flying" is not a gain.
        gained_part = re.sub(r"can'?t have or gain .*", "", sentence)
        gained = set().union(*(_keywords_in(m.group(1)) for m in _GAIN.finditer(gained_part))) \
            if _GAIN.search(gained_part) else set()
        if lost is not None and not lost and not gained:
            continue
        if _THEIRS.search(sentence):
            side, kind = "theirs", None
        elif (ms := [m for m in _MINE.finditer(sentence) if not _single(sentence, m)]):
            side = "mine"
            kinds = [_kind(m.group(2)) for m in ms]
            kind = None if None in kinds else kinds[0]   # "planeswalkers and creatures you control": all creatures
        elif _BOTH.search(sentence) and not _TARGETED.search(sentence):
            side, kind = "both", None
        else:
            continue   # a single creature (targeted, equipped...): the target decision handles it
        out.append((side, kind, lost, gained))
    return out


def has_other_abilities(card: dict) -> bool:
    """Rules text beyond keywords (a trigger, an ability, a static effect)."""
    for line in (card.get("oracle") or "").replace("\\n", "\n").split("\n"):
        line = re.sub(r"\([^)]*\)", "", line).strip()
        if line and not facts.keyword_line(line.lower()):
            return True
    return False


def live_keywords(card: dict) -> set[str]:
    now = facts.current_keywords(card)
    if now is None:
        now = {f for f in facts.facts(card) if f in facts.KEYWORD_LABELS}
    return set(now)


def _evasive_power(attackers: list[dict], kws: dict[int, set[str]], blockers: list[dict]) -> int:
    """Power of attackers with flying when none of the blockers has flying or reach."""
    if any(kws[id(b)] & {"flying", "reach"} for b in blockers):
        return 0
    return sum(max(0, a.get("power", 0)) for a in attackers if "flying" in kws[id(a)])


def side_features(text: str, state: dict) -> Features:
    """The inputs above for an effect with this rules text, on this board."""
    found = effects(text)
    if not found:
        return {}
    you = state.get("you")
    mine = [c for c in threat.creatures(threat.me(state))]
    theirs = [c for p in state.get("players", []) if p.get("name") != you and not p.get("lost")
              for c in threat.creatures(p)]
    before = {id(c): live_keywords(c) for c in mine + theirs}
    after = {k: set(v) for k, v in before.items()}
    lost_count = {"mine": 0.0, "theirs": 0.0}
    gain_count = {"mine": 0.0, "theirs": 0.0}
    for side, kind, lost, gained in found:
        groups = {"mine": mine, "theirs": theirs}
        for who in (("mine", "theirs") if side == "both" else (side,)):
            for c in groups[who]:
                if not _fits(c, kind):
                    continue
                kw = after[id(c)]
                if lost is None:   # loses all abilities: every keyword, plus its other text
                    lost_count[who] += len(kw) + (1 if has_other_abilities(c) else 0)
                    kw.clear()
                else:
                    lost_count[who] += len(kw & lost)
                    kw -= lost
                new = gained - kw
                gain_count[who] += len(new)
                kw |= new
    f: Features = {}
    for who in ("mine", "theirs"):
        if lost_count[who]:
            f[f"side_loses_{who}"] = min(lost_count[who] / COUNT_SCALE, 3.0)
        if gain_count[who]:
            f[f"side_gains_{who}"] = min(gain_count[who] / COUNT_SCALE, 3.0)
    ev_mine = _evasive_power(mine, after, theirs) - _evasive_power(mine, before, theirs)
    ev_theirs = _evasive_power(theirs, after, mine) - _evasive_power(theirs, before, mine)
    if ev_mine:
        f["evasion_gain_mine"] = max(-3.0, min(ev_mine / POWER_SCALE, 3.0))
    if ev_theirs:
        f["evasion_gain_theirs"] = max(-3.0, min(ev_theirs / POWER_SCALE, 3.0))
    return f


def play_text(option: dict) -> str:
    """The text a play option would bring into play: a spell's rules text
    (modes left out: they are judged when the mode is picked), or an
    ability's own text."""
    card = option.get("card", {})
    if option.get("is_spell"):
        lines = (card.get("oracle") or "").replace("\\n", "\n").split("\n")
        text = "\n".join(l for l in lines if not _MODE_LINE.match(l))
    else:
        text = option.get("description", "") or ""
    return facts._QUOTED.sub("", facts.clean_text(card.get("name", ""), text))


def play_features(option: dict, state: dict) -> Features:
    if option.get("is_land"):
        return {}
    return side_features(play_text(option), state)


def mode_features(mode: dict, decision: dict) -> Features:
    state = decision.get("state")
    if not state:
        return {}
    name = decision.get("source", {}).get("name", "") if isinstance(decision.get("source"), dict) else ""
    text = facts.clean_text(name, mode.get("description", "") or "")
    return side_features(text, state)
