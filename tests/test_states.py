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


class BonusRewardOverlayTests(unittest.TestCase):
    def setUp(self):
        self.bot = _Bot()
        self.frame = np.zeros((1080, 1920, 3), dtype=np.uint8)

    def test_claims_star_bonus_by_ocr_button_location(self):
        with patch.object(states.vision.text_reader, "read", side_effect=[
                [("Star Bonus Received!", 0.95, (622, 200, 685, 55))],
                [("Claim", 0.95, (949, 830, 104, 45))]]):
            self.assertTrue(states.handle_bonus_reward(self.bot, self.frame))

        self.assertEqual(self.bot.taps, [(1001, 852)])

    def test_continues_power_pancakes_by_ocr_button_location(self):
        with patch.object(states.vision.text_reader, "read", side_effect=[
                [("Power Pancakes", 0.95, (733, 178, 429, 45))],
                [("Continue", 0.95, (840, 905, 213, 50))]]):
            self.assertTrue(states.handle_bonus_reward(self.bot, self.frame))

        self.assertEqual(self.bot.taps, [(946, 930)])

    def test_does_not_repeat_a_tap_while_overlay_persists(self):
        with patch.object(states.vision.text_reader, "read", side_effect=[
                [("Star Bonus Received!", 0.95, (622, 200, 685, 55))],
                [("Claim", 0.95, (949, 830, 104, 45))],
                [("Star Bonus Received!", 0.95, (622, 200, 685, 55))]]):
            self.assertTrue(states.handle_bonus_reward(self.bot, self.frame))
            self.assertTrue(states.handle_bonus_reward(self.bot, self.frame))

        self.assertEqual(self.bot.taps, [(1001, 852)])

    def test_does_not_blind_tap_when_reward_button_is_unreadable(self):
        with patch.object(states.vision.text_reader, "read", side_effect=[
                [("Power Pancakes", 0.95, (733, 178, 429, 45))],
                []]):
            self.assertTrue(states.handle_bonus_reward(self.bot, self.frame))

        self.assertEqual(self.bot.taps, [])


class _Bot:
    def __init__(self):
        self.taps = []

    def tap(self, x, y, jitter=0):
        self.taps.append((x, y))


if __name__ == "__main__":
    unittest.main()
