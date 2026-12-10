"""Deck profile (showdown/boys/profile.py): read from card text, no Forge needed here."""

from showdown.boys.profile import profile_of


def card(name, type_, oracle):
    return {"name": name, "type": type_, "oracle": oracle}


INSTANT = card("Shock", "Instant", "Shock deals 2 damage to any target.")
LAND = card("Island", "Basic Land - Island", "({T}: Add {U}.)")


def test_graveyard_commander_counts_extra_and_wants_instants():
    cmdr = card("Blade Master", "Legendary Creature - Human",
                "When Blade Master enters, exile up to X target instant cards from your graveyard.")
    deck = [cmdr] + [INSTANT] * 30 + [LAND] * 69
    p = profile_of(deck, {"Blade Master"})
    assert p["graveyard_use"] == 0.5          # commander = 8 cards, 16 = full
    assert p["wants_in_graveyard"] == {"instant": 8.0}
    assert abs(p["graveyard_fuel"] - 0.30) < 1e-9
    assert p["self_mill_value"] > 0.1


def test_deck_without_graveyard_cards_scores_zero():
    deck = [INSTANT] * 30 + [LAND] * 70
    p = profile_of(deck, set())
    assert p["graveyard_use"] == p["self_mill_value"] == p["exile_use"] == 0


def test_flashback_only_wants_itself():
    fb = card("Think Twice", "Instant", "Draw a card.\nFlashback {2}{U}")
    p = profile_of([fb] + [LAND] * 99, set())
    assert p["wants_in_graveyard"] == {"self": 1.0}
    assert p["graveyard_fuel"] == 0.01


def test_self_mill_and_exile_cards():
    scour = card("Thought Scour", "Instant", "Target player mills two cards.\nDraw a card.")
    plot = card("Outlaw", "Creature - Human", "Plot {2}{R}")
    p = profile_of([scour, plot] + [LAND] * 98, set())
    assert p["why"]["self_mill"] == ["Thought Scour"]
    assert p["why"]["exile_use"] == ["Outlaw"]
