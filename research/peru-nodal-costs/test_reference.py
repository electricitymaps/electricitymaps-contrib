"""The experiment must never emit a number from a different set of names."""

from __future__ import annotations

import unittest
from datetime import datetime, time

from analysis import collapse
from reader import LIMA, STEP, cost
from reference import indicators
from sources import DAY

T = datetime.combine(DAY, time(23, 30), LIMA)
NAMES = frozenset({"X", "Y"})


def scenario(rows):
    panel = (
        {T: collapse([cost(name, value, value, 0) for name, value in rows])}
        if rows
        else {}
    )
    return indicators("test", panel, [T], NAMES)[0]


class ReferenceTests(unittest.TestCase):
    def test_negative_and_midnight(self):
        row = scenario([("X", -7), ("Y", 3)])
        self.assertEqual(row["status"], "complete")
        self.assertEqual(row["experimental_mean_pen_per_mwh"], "-2.000000000")
        self.assertEqual(row["end_exclusive"], "2026-12-30T00:00:00-05:00")

    def test_reject_replacement_with_same_count(self):
        row = scenario([("X", 4), ("Z", 6)])
        self.assertEqual(row["missing_names"], 1)
        self.assertEqual(row["extra_names"], 1)
        self.assertEqual(row["status"], "different_roster")
        self.assertEqual(row["experimental_mean_pen_per_mwh"], "")

    def test_no_means_from_subset_or_superset(self):
        for rows in [[("Y", 2)], [("X", 2), ("Y", 7), ("Z", 2)]]:
            row = scenario(rows)
            self.assertEqual(row["status"], "different_roster")
            self.assertEqual(row["experimental_mean_pen_per_mwh"], "")

    def test_no_mean_for_repeats(self):
        row = scenario([("X", 2), ("Y", 2), ("Y", 4)])
        self.assertEqual(row["status"], "repeated_name")
        self.assertEqual(row["experimental_mean_pen_per_mwh"], "")

    def test_no_fill(self):
        row = scenario([])
        self.assertEqual(row["status"], "missing_interval")
        self.assertEqual(row["experimental_mean_pen_per_mwh"], "")

    def test_invalid_panel(self):
        with self.assertRaises(ValueError):
            indicators("test", {T: collapse([cost("X", 0, 0, 0)])}, [T + STEP], NAMES)


if __name__ == "__main__":
    unittest.main()
