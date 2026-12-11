import unittest

import numpy as np

from bot.core.vision import DigitReader


class DigitReaderTests(unittest.TestCase):
    def test_yellow_background_does_not_merge_white_digits(self):
        frame = np.zeros((50, 150, 3), dtype=np.uint8)
        frame[12:36, 48:116] = (0, 200, 255)
        for x in (10, 30, 50, 80, 100):
            frame[15:33, x:x + 9] = (255, 255, 255)

        glyphs = DigitReader().glyphs(frame, (0, 0, 150, 50))

        self.assertEqual(len(glyphs), 5)


if __name__ == "__main__":
    unittest.main()
