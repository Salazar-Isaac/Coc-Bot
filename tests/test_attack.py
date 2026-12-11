import unittest
from unittest.mock import patch

import numpy as np

from bot.actions import attack


class CountedSpellDeploymentTests(unittest.TestCase):
    def test_deploys_exactly_the_readable_stack_count(self):
        bot = _FakeBot(count=4)
        with patch.object(attack, "slot_empty", side_effect=lambda frame, _: frame <= 0), \
                patch.object(attack, "read_count", side_effect=lambda frame, _: frame if frame > 0 else None):
            deployed, remaining = attack._deploy_counted_spells(
                bot, 500, [(100 + i, 200) for i in range(7)], 4)

        self.assertEqual((deployed, remaining), (4, 0))
        self.assertEqual(len(bot.taps), 4)

    def test_skips_spells_when_the_stack_count_cannot_be_read(self):
        bot = _FakeBot(count=3)
        with patch.object(attack, "slot_empty", return_value=False), \
                patch.object(attack, "read_count", return_value=None):
            deployed, remaining = attack._deploy_counted_spells(
                bot, 500, [(100, 200), (110, 200)], 3)

        self.assertEqual((deployed, remaining), (0, 3))
        self.assertEqual(bot.taps, [])


class DropSpotReuseTests(unittest.TestCase):
    def test_reuses_previously_successful_spot_when_ring_points_are_rejected(self):
        bot = _FakeDropBot()
        fixes = {"__good__": [(100, 200)]}
        with patch.object(attack.deployzone, "valid_spot", return_value=False), \
                patch.object(attack, "_card",
                             side_effect=lambda frame, _: np.array([frame], dtype=np.int16)), \
                patch.object(attack, "_label",
                             side_effect=lambda frame, _: np.array([frame], dtype=np.int16)), \
                patch.object(attack, "slot_empty", return_value=False), \
                patch.object(attack, "read_count", return_value=None):
            deployed = attack._drop(
                bot, 500, [(400, 500)], (960, 540), single=True, fixes=fixes)

        self.assertTrue(deployed)
        self.assertEqual(bot.taps, [(100, 200)])


class CardMappingTests(unittest.TestCase):
    def test_missing_key_does_not_fall_back_to_another_card_slot(self):
        self.assertIsNone(attack._card_for_step(
            {"key": "t", "slot": 8, "type": "hero"},
            [100, 200, 300, 400, 500, 600, 700, 800],
            {"a": 800},
        ))

    def test_key_hint_maps_to_its_detected_card_position(self):
        self.assertEqual(attack._card_for_step(
            {"key": "a", "slot": 10, "type": "spell"},
            [100, 200, 300],
            {"a": 300},
        ), 300)


class _FakeBot:
    def __init__(self, count):
        self.count = count
        self.taps = []

    def shot(self):
        return self.count

    def tap(self, x, y, jitter=0):
        self.taps.append((x, y))
        self.count = max(0, self.count - 1)


class _FakeDropBot:
    def __init__(self):
        self.frame = 0
        self.taps = []

    def shot(self):
        return self.frame

    def tap(self, x, y, jitter=0):
        self.taps.append((x, y))
        self.frame = 255


if __name__ == "__main__":
    unittest.main()
