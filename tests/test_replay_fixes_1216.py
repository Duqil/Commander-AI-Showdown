"""Fixes from Adam's replay notes (2026-12-16, Nelly/Riku/Zidane/Terra):
commander color identity, two picks in one search, cards with a land on the
back face, abilities that change nothing, and targets that already have what
the effect gives. No Forge needed."""

from __future__ import annotations

import unittest

from showdown.boys import colors, features, redundant


def basic(cid, name, color):
    return {"id": cid, "name": name, "type": f"Basic Land - {name}", "cmc": 0, "produces": color,
            "oracle": "", "index": cid}


TERRA = {"id": 1, "name": "Terra", "type": "Legendary Creature", "cmc": 3, "cost": "{1}{R}{G}",
         "commander": True, "oracle": ""}


def terra_state(identity=True):
    commander = dict(TERRA, color_identity="WUBRG") if identity else dict(TERRA)
    me = {"name": "4-T", "life": 40,
          "battlefield": [basic(10, "Island", "U"), basic(11, "Forest", "G")],
          "hand": [{"id": 20, "name": "Blue", "type": "Creature", "cost": "{4}{U}", "cmc": 5},
                   {"id": 21, "name": "Black", "type": "Creature", "cost": "{4}{B}{B}", "cmc": 6}],
          "command": [commander]}
    return {"turn": 11, "active_player": "4-T", "you": "4-T", "phase": "MAIN1", "players": [me]}


def search(state, names):
    cands = [basic(i, n, c) for i, (n, c) in enumerate(names)]
    return {"state": state, "candidates": cands, "suggested": -1, "source": {"id": 99}}


class ColorIdentity(unittest.TestCase):
    def test_bridge_identity_wins_over_cost(self):
        me = terra_state()["players"][0]
        self.assertEqual(colors.identity(me), set("WUBRG"))
        self.assertEqual(colors.available(me), {"U", "G"})  # the Island counts again

    def test_old_bridge_falls_back_to_cost(self):
        me = terra_state(identity=False)["players"][0]
        self.assertEqual(colors.identity(me), {"R", "G"})

    def test_island_is_not_a_new_color_for_terra(self):
        opts = features.pick_options(search(terra_state(), [("Island", "U"), ("Swamp", "B")]))
        self.assertEqual(opts[0].get("pick_land_new_color", 0), 0)
        self.assertEqual(opts[1]["pick_land_new_color"], 1.0)


class SecondPick(unittest.TestCase):
    def test_first_pick_counts_as_mine(self):
        dec = search(terra_state(), [("Swamp", "B"), ("Mountain", "R")])
        before = [basic(50, "Swamp", "B")]  # picked first, still on its way
        opts = features.pick_options(dec, before)
        self.assertEqual(opts[0].get("pick_land_new_color", 0), 0)          # black is covered now
        self.assertEqual(opts[1].get("pick_land_new_color"), 1.0)  # red still missing (Terra's cost)

    def test_boy_remembers_only_the_same_search(self):
        from showdown.bots.boy_bot import BoyBot
        bot = BoyBot.__new__(BoyBot)
        bot.search_picks = {}
        dec = search(terra_state(), [("Swamp", "B"), ("Mountain", "R")])
        bot.search_picks = {"key": BoyBot._search_key(dec), "cards": [basic(50, "Swamp", "B")]}
        self.assertEqual([c["id"] for c in bot._picked_before(dec)], [50])
        other = dict(dec, source={"id": 7})
        self.assertEqual(bot._picked_before(other), [])
        # Once it is on my battlefield it is counted there, not twice.
        dec["state"]["players"][0]["battlefield"].append(basic(50, "Swamp", "B"))
        self.assertEqual(bot._picked_before(dec), [])


MDFC = {"id": 30, "name": "Vastwood Fortification", "type": "Instant", "cmc": 2, "cost": "{1}{G}",
        "back": {"name": "Vastwood Thicket", "type": "Land"}}


class BackFaceLand(unittest.TestCase):
    def test_land_on_back(self):
        self.assertTrue(colors.land_on_back(MDFC))
        self.assertTrue(colors.land_either_face(MDFC))
        self.assertFalse(colors.land_on_back({"type": "Instant"}))

    def test_pick_sees_back_land(self):
        state = terra_state()
        state["players"][0]["battlefield"] = []
        dec = {"state": state, "candidates": [dict(MDFC, index=0)], "suggested": -1}
        f = features.pick_options(dec)[0]
        self.assertEqual(f["pick_land_back"], 1.0)
        self.assertEqual(f["pick_land_back_when_short"], 1.0)

    def test_mulligan_counts_back_lands(self):
        hand = [basic(1, "Forest", "G"), dict(MDFC, id=2), dict(MDFC, id=3)] + [
            {"id": 9 + i, "name": "x", "type": "Creature", "cost": "{G}"} for i in range(4)]
        state = {"turn": 0, "you": "A", "active_player": "A", "phase": "MULLIGAN",
                 "players": [{"name": "A", "life": 40, "hand": hand, "battlefield": []}]}
        keep = features.mulligan_options({"state": state})[0]
        self.assertEqual(keep.get("keep_good_lands_with_back"), 1.0)


class AbilityImpact(unittest.TestCase):
    def test_no_change_is_flagged(self):
        self.assertEqual(features.ability_impact_features({"ability_what_if": 0}), {"ability_no_impact": 1.0})
        self.assertEqual(features.ability_impact_features({"ability_what_if": 40}), {"ability_no_impact": 0.0})
        self.assertEqual(features.ability_impact_features({"what_if": 0}), {})
        # Cycling from my hand and loyalty abilities: the simulator can't judge them.
        self.assertEqual(features.ability_impact_features({"ability_what_if": 0, "zone": "Hand"}), {})
        walker = {"ability_what_if": 0, "card": {"type": "Legendary Planeswalker - Domri"}}
        self.assertEqual(features.ability_impact_features(walker), {})


class AlreadyHas(unittest.TestCase):
    STATE = {"you": "1-N"}

    def test_already_suspected(self):
        dec = {"state": self.STATE, "api": "AlterAttribute", "params": {"Attributes": "Suspected"}}
        self.assertTrue(redundant.already_has(dec, {"statuses": ["Suspected"]}))
        self.assertFalse(redundant.already_has(dec, {"statuses": []}))

    def test_keyword_already_there(self):
        dec = {"state": self.STATE, "api": "Pump", "params": {"KW": "Flying"}}
        self.assertTrue(redundant.already_has(dec, {"keywords": ["flying"]}))
        self.assertFalse(redundant.already_has(dec, {"keywords": ["trample"]}))
        pump = {"state": self.STATE, "api": "Pump", "params": {"KW": "Flying", "NumAtt": "+2"}}
        self.assertFalse(redundant.already_has(pump, {"keywords": ["flying"]}))  # still +2/+0

    def test_goad_tap_untap_players(self):
        goad = {"state": self.STATE, "api": "Goad", "params": {}}
        self.assertTrue(redundant.already_has(goad, {"statuses": ["Goaded by 1-N"]}))
        self.assertFalse(redundant.already_has(goad, {"statuses": ["Goaded by 2-R"]}))
        self.assertTrue(redundant.already_has({"api": "Tap"}, {"tapped": True}))
        self.assertTrue(redundant.already_has({"api": "Untap"}, {"tapped": False}))
        self.assertFalse(redundant.already_has({"api": "Tap"}, {"is_player": True}))


if __name__ == "__main__":
    unittest.main()
