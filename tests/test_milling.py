"""Mill targets, decking and "opponents choose" spells (showdown/boys/milling.py)."""

from showdown.boys import features, milling
from showdown.boys.brain import DEFAULT_WEIGHTS

SEIZE = {"name": "Seize the Spotlight", "type": "Sorcery", "cmc": 3,
         "oracle": "Each opponent chooses fame or fortune. For each player who chose fame, gain control "
                   "of a creature that player controls until end of turn. Untap those creatures and they "
                   "gain haste until end of turn. For each player who chose fortune, you draw a card and "
                   "create a Treasure token."}


def player(name, library=80, creatures=(), battlefield=(), command=()):
    bf = [{"name": f"Bear {p}", "type": "Creature - Bear", "power": p, "toughness": p} for p in creatures]
    return {"name": name, "life": 40, "library_size": library, "hand_size": 4,
            "battlefield": bf + list(battlefield), "graveyard": [], "command": list(command)}


def state(*players, you="Me"):
    return {"you": you, "active_player": you, "phase": "MAIN1", "players": list(players)}


def test_mill_amount():
    assert milling.mill_amount("Target player mills four cards.") == 4
    assert milling.mill_amount("Target player mills 3 cards.") == 3


def test_seize_is_weak_when_opponents_have_no_creatures():
    s = state(player("Me"), player("A"), player("B"), player("C", creatures=[1]))
    f = milling.opponents_choose_features(SEIZE, s)
    assert f["opp_choice"] == 1.0
    assert f["opp_choice_dodges"] == 2 / 3      # two opponents give nothing
    assert f["opp_choice_worst"] < 0.1


def test_seize_is_good_when_every_option_pays():
    s = state(player("Me"), *(player(n, creatures=[6]) for n in "ABC"))
    f = milling.opponents_choose_features(SEIZE, s)
    assert f["opp_choice_dodges"] == 0
    assert abs(f["opp_choice_worst"] - 0.4) < 1e-9       # the worse option is a card + Treasure


def mill_decision(me_library=80, profile=None):
    s = state(player("Me", library=me_library), player("Opp"))
    return {"state": s, "api": "Mill", "description": "Target player mills four cards.", "params": {},
            "sub_apis": [], "suggested": [1], "deck_profile": profile,
            "candidates": [{"name": "Me", "is_player": True, "index": 0, "life": 40},
                           {"name": "Opp", "is_player": True, "index": 1, "life": 40}]}


def score(f):
    return sum(DEFAULT_WEIGHTS.get(k, 0.0) * v for k, v in f.items() if k.startswith("mill_"))


def test_mill_is_not_plain_harm_any_more():
    me, opp = features.target_options(mill_decision(profile={"self_mill_value": 0.25}))
    assert "hurt_mine" not in me and "hurt_opponent" not in opp
    assert me["mill_me"] == 1.0 and me["mill_me_fuel"] == 0.75
    assert score(me) > score(opp)               # a graveyard deck starts out liking self-mill


def test_no_graveyard_deck_mills_the_opponent():
    me, opp = features.target_options(mill_decision(profile={"self_mill_value": 0.0}))
    assert score(me) < score(opp)


def test_decking_danger_on_a_small_library():
    me, _ = features.target_options(mill_decision(me_library=4, profile={"self_mill_value": 0.25}))
    assert me["mill_me_decking"] == 1.0
    me, _ = features.target_options(mill_decision(me_library=60, profile={"self_mill_value": 0.25}))
    assert me["mill_me_decking"] == 0.0


def test_attack_burns_library_when_hits_make_them_draw():
    vilis = {"name": "Vilis", "type": "Creature", "oracle": "Whenever you lose life, draw that many cards."}
    target = player("Neg", library=10, battlefield=[vilis])
    assert milling.attack_burns_library(5, target) == 1.0
    assert milling.attack_burns_library(5, player("Other")) == 0.0
