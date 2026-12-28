"""Fixes from Adam's replay notes (2026-12-28, Terra/Anhelo/Swarmlord/Riku):
X spells don't count as castable at X=0 when judging a tapped land, unless
the cast sets off a "whenever you cast" card of mine (Kuja's Wizards), and
cracking a fetch land for a missing color is an input. No Forge needed."""

from __future__ import annotations

import unittest

from showdown.boys import features, mana

FOREST = {"id": 1, "name": "Forest", "type": "Basic Land - Forest", "cmc": 0, "produces": "G", "oracle": ""}
FALLS = {"id": 2, "name": "Thornwood Falls", "type": "Land", "cmc": 0, "produces": "GU",
         "oracle": "Thornwood Falls enters tapped.\nWhen Thornwood Falls enters, you gain 1 life."}
SWARM = {"id": 3, "name": "Termagant Swarm", "type": "Sorcery", "cmc": 1, "cost": "{X}{G}", "oracle": ""}
BIG = {"id": 4, "name": "Big", "type": "Creature", "cmc": 5, "cost": "{4}{G}", "oracle": ""}


class XSpells(unittest.TestCase):
    def test_least_useful_cost(self):
        me = {"name": "S", "battlefield": [], "hand": [], "command": []}
        self.assertEqual(mana.least_useful_cost(SWARM, me), 2)
        self.assertEqual(mana.least_useful_cost(BIG, me), 5)

    def test_x_zero_counts_when_the_cast_triggers_something(self):
        # Kuja's Wizards: "whenever you cast a noncreature spell" burns everyone (Adam, 2026-12-28).
        wizard = {"id": 7, "name": "Wizard", "type": "Token Creature - Wizard", "cmc": 0,
                  "oracle": "Whenever you cast a noncreature spell, this creature deals 1 damage to each opponent."}
        me = {"name": "S", "battlefield": [wizard], "hand": [FALLS, FOREST, SWARM], "command": []}
        self.assertEqual(mana.least_useful_cost(SWARM, me), 1)
        self.assertEqual(mana.land_fit(FALLS, me), {"tapland_costs_a_play": 1.0})
        # A creature spell doesn't set off a noncreature trigger.
        x_creature = dict(SWARM, type="Creature")
        self.assertEqual(mana.least_useful_cost(x_creature, me), 2)

    def test_x_spell_at_zero_is_not_a_play(self):
        me = {"name": "S", "battlefield": [], "hand": [FALLS, FOREST, SWARM, BIG], "command": []}
        self.assertEqual(mana.land_fit(FALLS, me), {"tapland_on_quiet_turn": 1.0})
        self.assertEqual(mana.land_unlocks(FOREST, me), {})

    def test_x_spell_at_one_still_counts(self):
        me = {"name": "S", "battlefield": [dict(FOREST, id=9)], "hand": [FALLS, FOREST, SWARM], "command": []}
        self.assertEqual(mana.land_fit(FALLS, me), {"tapland_costs_a_play": 1.0})


BOUNTIFUL = {"id": 10, "name": "Bountiful Landscape", "type": "Land", "cmc": 0, "produces": "C",
             "oracle": "{T}: Add {C}.\n{T}, Sacrifice Bountiful Landscape: Search your library for a basic "
                       "Forest, Island, or Mountain card, put it onto the battlefield tapped, then shuffle."}
RIKU = {"id": 11, "name": "Riku", "type": "Legendary Creature", "cmc": 5, "cost": "{2}{U}{R}{G}",
        "commander": True, "color_identity": "URG", "oracle": ""}


def riku(battlefield):
    me = {"name": "R", "battlefield": battlefield, "hand": [], "command": [RIKU]}
    return {"turn": 5, "active_player": "R", "you": "R", "phase": "MAIN1", "stack_size": 0, "players": [me]}


def fetch_option():
    return {"index": 0, "card": BOUNTIFUL, "is_land": False, "is_spell": False, "is_ability": True,
            "zone": "Battlefield", "api": "ChangeZone", "forge_would_play": False,
            "description": "Bountiful Landscape - {T}, Sacrifice Bountiful Landscape: Search your library "
                           "for a basic Forest, Island, or Mountain card, put it onto the battlefield tapped."}


class FetchNewColor(unittest.TestCase):
    def test_fetch_brings_missing_color(self):
        state = riku([BOUNTIFUL, dict(FOREST, id=20), {"id": 21, "name": "Island", "type": "Basic Land - Island",
                                                      "cmc": 0, "produces": "U", "oracle": ""}])
        feats = features.play_options({"state": state, "options": [fetch_option()], "deals": {}})[0]
        self.assertEqual(feats.get("fetch_new_color"), 1.0)
        self.assertEqual(feats.get("fetch_unlocks_commander"), 1.0)

    def test_nothing_missing_no_flag(self):
        lands = [BOUNTIFUL] + [{"id": 30 + i, "name": n, "type": f"Basic Land - {n}", "cmc": 0, "produces": c,
                                "oracle": ""} for i, (n, c) in enumerate([("Forest", "G"), ("Island", "U"), ("Mountain", "R")])]
        feats = features.play_options({"state": riku(lands), "options": [fetch_option()], "deals": {}})[0]
        self.assertNotIn("fetch_new_color", feats)

    def test_basic_land_card_means_any_deck_color(self):
        wilds = dict(BOUNTIFUL, name="Evolving Wilds",
                     oracle="{T}, Sacrifice Evolving Wilds: Search your library for a basic land card, "
                            "put it onto the battlefield tapped, then shuffle.")
        option = dict(fetch_option(), card=wilds, description="Evolving Wilds - ability")
        self.assertEqual(mana.fetch_colors(option, riku([])["players"][0]), set("URG"))

    def test_not_a_land_ability(self):
        option = dict(fetch_option(), is_ability=False, is_spell=True)
        self.assertEqual(mana.fetch_features(option, riku([])["players"][0]), {})


if __name__ == "__main__":
    unittest.main()


class HandLandsCount(unittest.TestCase):
    """Riku fetched Islands while holding one; red was the missing color (2026-12-28)."""

    def test_pick_prefers_the_color_my_hand_lands_dont_cover(self):
        island_in_hand = {"id": 40, "name": "Island", "type": "Basic Land - Island", "cmc": 0,
                          "produces": "U", "oracle": ""}
        blue = {"id": 41, "name": "Blue", "type": "Creature", "cmc": 5, "cost": "{4}{U}{U}{U}", "oracle": ""}
        state = riku([dict(FOREST, id=20)])
        state["players"][0]["hand"] = [island_in_hand, blue]
        cands = [{"id": 50, "index": 0, "name": "Island", "type": "Basic Land - Island", "cmc": 0, "produces": "U", "oracle": ""},
                 {"id": 51, "index": 1, "name": "Mountain", "type": "Basic Land - Mountain", "cmc": 0, "produces": "R", "oracle": ""}]
        feats = features.pick_options({"state": state, "candidates": cands, "suggested": -1, "source": {"id": 99}})
        self.assertEqual(feats[0].get("pick_land_new_color"), 0.0)
        self.assertEqual(feats[1].get("pick_land_new_color"), 1.0)
