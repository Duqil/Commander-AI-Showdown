"""Sacrifice costs: the price on the play choice, and which creature goes (showdown/boys/sacrifice.py)."""

from showdown.boys import brain, features, sacrifice
from showdown.bots.boy_bot import BoyBot

IDOL_TEXT = ("At the beginning of your upkeep, Jinxed Idol deals 2 damage to you.\n"
             "Sacrifice a creature: Target opponent gains control of Jinxed Idol.")


def creature(cid, name, power=2, toughness=2, cmc=3, **extra):
    return {"id": cid, "name": name, "type": "Creature", "power": power, "toughness": toughness, "cmc": cmc, **extra}


def state(me_cards, active="A", phase="MAIN1", stack=None, other_cards=()):
    return {
        "you": "A", "active_player": active, "phase": phase, "turn": 5,
        "stack_size": len(stack or []), "stack": stack or [],
        "players": [
            {"name": "A", "life": 30, "battlefield": list(me_cards), "hand": [], "graveyard": []},
            {"name": "B", "life": 30, "battlefield": list(other_cards), "hand": [], "graveyard": []},
            {"name": "C", "life": 30, "battlefield": [], "hand": [], "graveyard": []},
            {"name": "D", "life": 30, "battlefield": [], "hand": [], "graveyard": []},
        ],
    }


def idol_option(cands):
    return {"index": 0, "card": {"id": 9, "name": "Jinxed Idol", "type": "Artifact", "oracle": IDOL_TEXT},
            "is_ability": True, "is_spell": False, "is_land": False,
            "effects": [{"api": "GainControl", "targets": True, "params": {"ValidTgts": "Opponent"}}],
            "sacrifice_cost": {"amount": 1, "candidates": cands, "forge_pick": cands[0]["id"]}}


def test_price_only_commander():
    kuja = creature(1, "Kuja", power=3, toughness=4, cmc=4, commander=True)
    f = sacrifice.play_features(idol_option([kuja]), state([kuja]))
    assert f["sac_cost"] == 1.0 and f["sac_cost_commander"] == 1.0
    assert f["sac_cost_card"] == 0.0
    # My own turn, right after my upkeep: the next hit is a full round away.
    assert f["dump_drawback"] == 1.0 and f["dump_drawback_early"] == 1.0


def test_price_picks_the_token_over_the_commander():
    kuja = creature(1, "Kuja", cmc=4, commander=True)
    wizard = creature(2, "Wizard Token", power=0, toughness=1, cmc=0, token=True)
    f = sacrifice.play_features(idol_option([kuja, wizard]), state([kuja, wizard]))
    assert f["sac_cost_token"] == 1.0 and f["sac_cost_commander"] == 0.0


def test_upkeep_distance_on_the_turn_before_mine():
    kuja = creature(1, "Kuja", commander=True)
    f = sacrifice.play_features(idol_option([kuja]), state([kuja], active="D"))
    assert f["dump_drawback_early"] == 0.25


def test_blocker_about_to_die_is_doomed():
    trader = creature(1, "Bazaar Trader", power=1, toughness=1, blocking=True, blocks=[50])
    attacker = creature(50, "Big", power=8, toughness=8, attacking="A")
    s = state([trader], active="B", phase="COMBAT_DECLARE_BLOCKERS", other_cards=[attacker])
    assert sacrifice.doomed(trader, s)
    f = sacrifice.play_features(idol_option([trader]), s)
    assert f["sac_cost_doomed"] == 1.0 and f["sac_cost_card"] == 0.0


def test_blocker_that_survives_is_not_doomed():
    wall = creature(1, "Wall", power=0, toughness=8, blocking=True, blocks=[50])
    attacker = creature(50, "Bear", power=2, toughness=2, attacking="A")
    s = state([wall], active="B", phase="COMBAT_DECLARE_BLOCKERS", other_cards=[attacker])
    assert not sacrifice.doomed(wall, s)


def test_same_ability_on_stack():
    kuja = creature(1, "Kuja", commander=True)
    stack = [{"id": 1, "kind": "ability", "controller": "A", "card": {"id": 9}}]
    f = sacrifice.play_features(idol_option([kuja]), state([kuja], stack=stack))
    assert f["same_ability_on_stack"] == 1.0
    # Someone else's use, or no use yet: no flag.
    other = [{"id": 1, "kind": "ability", "controller": "B", "card": {"id": 9}}]
    assert "same_ability_on_stack" not in sacrifice.play_features(idol_option([kuja]), state([kuja], stack=other))


def test_play_options_include_the_price():
    kuja = creature(1, "Kuja", commander=True)
    decision = {"state": state([kuja]), "options": [idol_option([kuja])]}
    feats = features.play_options(decision)
    assert feats[0]["sac_cost_commander"] == 1.0


def test_new_boy_prefers_using_idol_less_when_it_costs_the_commander():
    """Starting weights: the commander price makes the idol much less liked."""
    w = brain.DEFAULT_WEIGHTS
    kuja = creature(1, "Kuja", commander=True)
    wizard = creature(2, "Wizard Token", power=0, toughness=1, cmc=0, token=True)
    cost_cmdr = sacrifice.play_features(idol_option([kuja]), state([kuja]))
    cost_token = sacrifice.play_features(idol_option([kuja, wizard]), state([kuja, wizard]))
    score = lambda f: sum(w.get(k, 0.0) * v for k, v in f.items())  # noqa: E731
    assert score(cost_cmdr) < score(cost_token) - 3


def pick_decision(cands, suggested=0, phase="MAIN1", others=()):
    for i, c in enumerate(cands):
        c["index"] = i
    return {"kind": "choose_sacrifice", "player": "A", "state": state(cands, phase=phase, other_cards=others),
            "candidates": cands, "suggested": suggested, "spell": {"name": "Jinxed Idol"}}


def test_pick_options_describe_each_creature():
    kuja = creature(1, "Kuja", commander=True)
    wizard = creature(2, "Wizard Token", power=0, toughness=1, cmc=0, token=True)
    opts = sacrifice.pick_options(pick_decision([kuja, wizard], suggested=0))
    assert opts[0]["sac_pick_commander"] == 1.0 and opts[0]["forge_suggested"] == 1.0
    assert opts[1]["sac_pick_token"] == 1.0 and opts[1]["forge_suggested"] == 0.0


def test_old_boys_keep_forge_pick():
    bot = BoyBot("sacrifice-test-old", learn=False)
    kuja = creature(1, "Kuja", commander=True)
    wizard = creature(2, "Wizard Token", power=0, toughness=1, cmc=0, token=True)
    assert bot.choose_sacrifice(pick_decision([kuja, wizard])) is None


def test_prime_saves_the_commander():
    bot = BoyBot("sacrifice-test-prime", learn=False, seed=3)
    bot.brain.forge_hint_dropout["sacrifice"] = 0.33
    kuja = creature(1, "Kuja", power=3, toughness=4, cmc=4, commander=True)
    wizard = creature(2, "Wizard Token", power=0, toughness=1, cmc=0, token=True)
    picks = [bot.choose_sacrifice(pick_decision([kuja, wizard], suggested=0)) for _ in range(30)]
    # Forge would give up the commander; the starting weights favour the token clearly.
    assert picks.count(1) > 20


def test_stolen_commander_is_not_my_commander():
    riku = creature(1, "Riku", commander=True, owner="B")
    bear = creature(2, "Bear", cmc=2, owner="A")
    opts = sacrifice.pick_options(pick_decision([riku, bear]))
    assert opts[0]["sac_pick_commander"] == 0.0 and opts[0]["sac_pick_stolen"] == 1.0


def test_drawback_artifact_counts_as_cheap():
    idol = {"id": 9, "name": "Jinxed Idol", "type": "Artifact", "cmc": 2, "oracle": IDOL_TEXT, "owner": "A"}
    purse = {"id": 8, "name": "Purse", "type": "Artifact", "cmc": 1, "oracle": "At the beginning of your upkeep, you may pay {1}.", "owner": "A"}
    opts = sacrifice.pick_options(pick_decision([purse, idol]))
    assert opts[1]["sac_pick_hurts_me"] == 1.0 and opts[0]["sac_pick_hurts_me"] == 0.0
