"""Tests for the common suitability scale."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from normalization import suitability


class NormalizationTests(unittest.TestCase):
    def test_endpoints_and_middle(self):
        self.assertEqual(suitability(10, 10, 30), 1)
        self.assertEqual(suitability(20, 10, 30), .5)
        self.assertEqual(suitability(30, 10, 30), 0)

    def test_constant_and_invalid_ranges(self):
        self.assertEqual(suitability(3, 3, 3), 1)
        for values in [(0, 1, 2), (1, 2, 1), (float('nan'), 0, 1)]:
            with self.subTest(values=values), self.assertRaises(ValueError):
                suitability(*values)
