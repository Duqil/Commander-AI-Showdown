"""The interface every bot implements.

Forge asks a question (a "decision"), the game runner calls the matching
method on the bot, and whatever the method returns goes back to Forge.

Returning ``None`` from any method means "I don't care, let Forge's AI
decide". That makes it easy to write a bot that only handles one kind of
decision and leaves the rest to Forge.

Each decision is a plain dict straight from the Java side. The most useful keys:

    decision["state"]      the game as this player sees it (see StateSnapshot.java)
    decision["player"]     your player name, e.g. "1-Zidane"

Python concept: a *base class*. Other bots write ``class MyBot(Bot):`` and
override only the methods they care about.
"""

from __future__ import annotations

from typing import Any

Decision = dict[str, Any]


class Bot:
    name = "base"
    # Ask Forge for a "what happens if" look-ahead on this seat's plays (slower games).
    # Only Boys use it (BoyBot reads it from the brain); SimpleBot ignores it.
    look_ahead = False

    def keep_hand(self, decision: Decision) -> bool | None:
        """Mulligan. Return True to keep, False to mulligan.

        decision["state"]["players"][...]["hand"] has your cards.
        decision["cards_to_bottom_if_kept"] says how many you'd put back.
        """
        return None

    def choose_play(self, decision: Decision) -> int | None:
        """You have priority. Return the "index" of an option, or None to pass.

        decision["options"] is a list like:
            {"index": 0, "card": {...}, "description": "...", "is_land": true, "is_spell": false,
             "is_ability": false, "api": "ChangeZone", "forge_would_play": true}
        is_ability marks activated abilities (Evolving Wilds, Treasure, ...).
        forge_would_play is a hint: would Forge's own AI make this play now?
        X spells also have "max_x", the biggest X you could pay (the bridge then pays that X).
        Only legal options are listed; the bridge already checked timing and mana.
        """
        return None

    def choose_targets(self, decision: Decision) -> list[int] | None:
        """Targets for the play you just chose. Return candidate indexes, or None to
        keep what Forge's AI suggested.

        decision["candidates"]: legal targets, each a card dict or a player
            ({"name", "life", "is_player": true}), with an "index".
        decision["suggested"]: the indexes Forge's AI would pick.
        decision["min"], decision["max"]: how many targets to pick.
        decision["description"]: the ability's text, e.g. "deals 3 damage to any target".
        """
        return None

    def pay_keyword_cost(self, decision: Decision) -> int | None:
        """An optional extra cost while casting a spell: casualty (sacrifice a
        creature to copy the spell), offspring, ... How many times to pay
        (0 = don't), or None to let Forge's AI decide (it pays when it can).

        decision["keyword"]: e.g. "Casualty:2". decision["max"]: the most you can pay.
        decision["spell"]: the spell being cast.
        decision["sacrifice_candidates"]: creatures the cost could sacrifice
            (Forge sacrifices its least valuable one).
        """
        return None

    def choose_scry(self, decision: Decision) -> list[int] | None:
        """Scry: which of the looked-at cards stay on top? Return their
        "index"es in the order to draw them (the rest go to the bottom), or
        None for Forge's pick.

        decision["candidates"]: the cards, top card first, each with an "index".
        decision["suggested"]: the indexes Forge's AI would keep on top.
        """
        return None

    def choose_discard(self, decision: Decision) -> list[int] | None:
        """Discard from your own hand ("discard a card", a looter, the hand-size
        limit): which cards go? Return their "index"es, or None for Forge's pick.

        decision["candidates"]: the cards you may discard, each with an "index".
        decision["suggested"]: the indexes Forge's AI would discard.
        decision["min"], decision["max"]: how many must / may go.
        """
        return None

    def order_triggers(self, decision: Decision) -> list[int] | None:
        """Several of my abilities trigger at once: in which order do they go
        on the stack? Return every candidate "index", the one to put on the
        stack first (it resolves LAST) first, or None for Forge's order.

        decision["candidates"]: the source cards in Forge's order, each with
        an "index" and the ability's "description".
        """
        return None

    def declare_blockers(self, decision: Decision) -> dict[str, int] | None:
        """Creatures attack me: which of mine block which? Return
        {"<blocker id>": attacker id}, or None to keep Forge's blocks.

        decision["attackers"]: creatures attacking me, each with "can_block"
        (ids of my creatures that may block it) and "forge_blockers" (ids
        Forge's AI blocks it with).
        decision["blockers"]: my creatures that can block.
        """
        return None

    def assign_damage(self, decision: Decision) -> list[int] | None:
        """My attacker is blocked by several creatures: return the ids of the
        blockers to kill, in order, or None for Forge's split.

        decision["candidates"]: the blockers, each with "lethal" (damage it
        takes to kill it) and "forge_damage" (what Forge would give it).
        decision["damage"], decision["trample"]: the attacker's damage.
        """
        return None

    def choose_sacrifice(self, decision: Decision) -> int | None:
        """A play you chose costs a sacrifice ("Sacrifice a creature: ..."):
        which one goes? Return a candidate "index", or None for Forge's pick.

        decision["candidates"]: the cards that could pay, each with an "index".
        decision["suggested"]: the index Forge's AI would sacrifice (its least valuable one).
        decision["spell"]: the card whose cost this is.
        """
        return None

    def choose_card(self, decision: Decision) -> int | None:
        """Pick a card for yourself. Return a candidate index, or None to take
        what Forge's AI suggested. Two situations ask this:

        decision["how"] == "library_search": searching your library for a land,
            with any card that does it (Evolving Wilds, Terramorphic Expanse...).
        decision["how"] == "look_at_top": "look at the top N cards, put some
            into your hand" (Drawn from Dreams, Impulse, ...).

        decision["candidates"]: the cards, each with "index", "cost" and
            "produces" (the colors it makes, e.g. "UB").
        decision["suggested"]: the index Forge's AI would pick (-1 for none).
        decision["source"]: the card doing it. Picking two cards asks twice.
        """
        return None

    def declare_attackers(self, decision: Decision) -> dict[str, int] | None:
        """Combat. Return {card id (as text): defender index}. {} means no attack.

        decision["attackers"]: creatures that can attack, each with "can_attack"
            (the defender indexes it is allowed to attack).
        decision["defenders"]: players/planeswalkers you can attack.
        """
        return None

    def choose_mode(self, decision: Decision) -> list[int] | None:
        """A "choose one or more" spell or trigger: the mode indexes to choose,
        or None for Forge's AI pick (decision["suggested"]).

        decision["modes"]: each with "index", "description" and "effects".
        decision["min"], decision["max"]: how many modes may be chosen.
        decision["land_drop_left"]: can I still play a land this turn?
        """
        return None

    def confirm_trigger(self, decision: Decision) -> bool | None:
        """An optional ("you may") triggered ability: use it (True), don't (False),
        or None to let Forge's AI decide.

        decision["source"]: the card it comes from (with its "oracle" text).
        decision["description"]: what the ability does.
        """
        return wants_to_give(decision)

    # --- deals (only when the game is played with deals on) -------------------

    def offer_deal(self, view: Decision) -> dict | None:
        """Start of your turn: offer one deal, or None.

        Return {"type": "peace", "to": "<player>"} or
               {"type": "gang_up", "to": "<player>", "against": "<player>"}.
        view["state"] is the table (no hidden cards), view["deals"] your deals and
        trust (see showdown/deals.py). Every decision also carries "deals" then.
        """
        return None

    def answer_deal(self, view: Decision) -> bool:
        """Someone offers you view["offer"]. Return True to accept."""
        return False

    def leave_deal(self, view: Decision) -> bool:
        """Start of your turn: your gang-up partner view["partner"] has run far
        ahead of everyone. Leave the gang-up openly (True)? No grudge, no
        revenge, only a little of their trust. (Or stay, and maybe betray them
        later, with the usual consequences.) view["deal"] is the deal."""
        return False

    def offer_answered(self, deal: dict, accepted: bool) -> None:
        """The deal this bot just offered was accepted (True) or declined.

        Learning bots use this for the offer fees (showdown/boys/reward.py,
        "Politics"); others can ignore it.
        """

    def deal_broken(self, deal: dict, breaker: str, player: str) -> None:
        """A deal this bot was part of was just broken by an attack.

        ``deal`` is the deal (see Deal.to_dict in showdown/deals.py, it has an
        "id"), ``breaker`` who attacked, ``player`` this bot's own name. So
        ``breaker == player`` means we broke it. Learning bots use this for the
        politics rewards (showdown/boys/reward.py); others can ignore it.
        """

    def game_over(self, result: dict, player: str) -> None:
        """Called once when the game ends. ``player`` is this bot's player name.

        result["winner"] is the winning player's name (None for a draw), and
        result["players"] lists everyone with "life" and "lost". Bots that
        learn (The Boys) use this to see how they did. Others can ignore it.
        """

    # --- helpers that many bots need -------------------------------------

    @staticmethod
    def me(decision: Decision) -> dict[str, Any]:
        """The player dict for whoever is deciding."""
        you = decision["state"]["you"]
        return next(p for p in decision["state"]["players"] if p["name"] == you)


def wants_to_give(decision: Decision) -> bool | None:
    """Say yes to an optional gift trigger we owe someone or planned to share
    ("you may create a Treasure. When you do, target opponent creates one").
    Forge's AI would say no: it never gives an opponent anything. Everything
    else: None (Forge's AI decides)."""
    from showdown.deals import GIFT_TEXT  # deals imports bots' helpers, so import late
    text = decision.get("source", {}).get("oracle", "") + " " + decision.get("description", "")
    deals = decision.get("deals", {})
    owes_gift = any(o.get("kind") == "gift" for o in deals.get("owed", []))
    if GIFT_TEXT.search(text) and (owes_gift or deals.get("share_next")):
        return True
    return None
