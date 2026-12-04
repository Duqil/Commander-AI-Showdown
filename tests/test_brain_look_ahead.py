import unittest

from showdown.boys.brain import Brain
from showdown.bots.simple_bot import SimpleBot
from showdown.bridge.game_runner import controller


class LookAheadSwitchTest(unittest.TestCase):
    """The look-ahead runs only for Boys that use it (old yardstick Boys have it off)."""

    def test_brain_flag_round_trips_and_defaults_on(self):
        self.assertTrue(Brain("fresh").look_ahead)
        old = Brain("old", look_ahead=False)
        self.assertFalse(Brain.from_dict(old.to_dict()).look_ahead)
        data = Brain("x").to_dict()
        del data["look_ahead"]                 # a brain saved before the switch existed
        self.assertTrue(Brain.from_dict(data).look_ahead)

    def test_controller_per_seat(self):
        class Boy:
            look_ahead = True
        class OldBoy:
            look_ahead = False
        self.assertEqual(controller(None), "forge")
        self.assertEqual(controller(Boy()), "python")
        self.assertEqual(controller(OldBoy()), "python-nolook")
        self.assertEqual(controller(SimpleBot()), "python-nolook")


if __name__ == "__main__":
    unittest.main()
