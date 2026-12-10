import unittest
from unittest.mock import patch

import numpy as np

from bot import states


class EventRewardTests(unittest.TestCase):
    def setUp(self):
        self.bot = _Bot()
        self.frame = np.zeros((1080, 1920, 3), dtype=np.uint8)

    def _choose(self, count_text):
        with patch.object(states.vision.text_reader, "read", side_effect=[
                [("Pick a Reward!", 0.95, (0, 0, 0, 0))],
                [(count_text, 0.99, (0, 0, 0, 0))]]):
            self.assertTrue(states.handle_event_reward(self.bot, self.frame))

    def test_selects_left_option_below_currency_cap(self):
        self._choose("You have: 119/1000")
        self.assertEqual(self.bot.taps, [(584, 580)])

    def test_selects_middle_option_at_currency_cap(self):
        self._choose("You have: 1000/1000")
        self.assertEqual(self.bot.taps, [(976, 580)])

    def test_does_not_repeat_tap_while_reward_screen_persists(self):
        with patch.object(states.vision.text_reader, "read", side_effect=[
                [("Pick a Reward!", 0.95, (0, 0, 0, 0))],
                [("You have: 119/1000", 0.99, (0, 0, 0, 0))],
                [("Pick a Reward!", 0.95, (0, 0, 0, 0))]]):
            self.assertTrue(states.handle_event_reward(self.bot, self.frame))
            self.assertTrue(states.handle_event_reward(self.bot, self.frame))
        self.assertEqual(self.bot.taps, [(584, 580)])


class _Bot:
    def __init__(self):
        self.taps = []

    def tap(self, x, y, jitter=0):
        self.taps.append((x, y))


if __name__ == "__main__":
    unittest.main()
