"""Small counterexamples for weighting, coverage and revision comparisons."""

from __future__ import annotations

import unittest
from datetime import datetime, time
from itertools import permutations

import report
from analysis import collapse, compare, compare_slot, digest, overview
from build import availability, bus_counts
from reader import LIMA, STEP, cost
from sources import DAY

T = datetime.combine(DAY, time(), LIMA)


def row(name, value):
    return cost(name, value, value, 0)


class WeightingTests(unittest.TestCase):
    def test_equal_names(self):
        rows = [row("A", 0), row("A", 2), row("B", 10)]
        slot = collapse(rows)
        self.assertEqual(slot.rows, 3)
        self.assertEqual(slot.row_mean, 4)
        self.assertEqual(slot.by_name, {"A": 1, "B": 10})
        self.assertEqual(slot.mean, 5.5)
        self.assertEqual(slot.conflicting_names, 1)

    def test_identical_repeats_count_as_surplus(self):
        rows = [row("A", -1), row("A", -1), row("B", 0)]
        info = overview({T: collapse(rows)}, [T])
        self.assertEqual(info["extra_rows"], 1)
        self.assertEqual(info["conflicting_name_slots"], 0)
        self.assertEqual(info["negative_rows"], 2)
        self.assertEqual(info["min_cost"], -1)

    def test_micro_precision_boundary(self):
        # A literal micro-unit difference can be greater than 1e-6 in binary.
        a, b = row("A", 2.704994), row("A", 2.704993)
        self.assertEqual(collapse([a, b]).conflicting_names, 0)
        self.assertEqual(
            compare_slot(T, collapse([a]), collapse([b]))["changed_names"], 0
        )
        self.assertEqual(collapse([a, row("A", 2.704992)]).conflicting_names, 1)

    def test_order_invariance(self):
        rows = [row("B", -1), row("A", 1), row("A", 8)]
        for alternative in permutations(rows):
            self.assertEqual(collapse(list(alternative)), collapse(rows))
            self.assertEqual(digest({T: list(alternative)}), digest({T: rows}))

    def test_observation_changes_fingerprint(self):
        original = digest({T: [row("A", 2)]})
        for sample in [
            {T: [row("A", 3)]},
            {T + STEP: [row("A", 2)]},
            {T: [row("B", 2)]},
            {T: [row("A", 2)] * 2},
            {T: [cost("A", 2, 1, 1)]},
        ]:
            self.assertNotEqual(digest(sample), original)

    def test_empty_input(self):
        with self.assertRaises(ValueError):
            collapse([])

    def test_roster_counts(self):
        rows = {T: [row("A", 2), row("A", 2), row("B", 1)], T + STEP: [row("B", 0)]}
        self.assertEqual(
            bus_counts(rows),
            [
                {"name": "A", "slots": 1, "rows": 2, "extra_rows": 1},
                {"name": "B", "slots": 2, "rows": 2, "extra_rows": 0},
            ],
        )


class CoverageTests(unittest.TestCase):
    def setUp(self):
        self.times = [T, T + STEP, T + 2 * STEP]
        self.panel = {
            T: collapse([row("A", 0)]),
            T + 2 * STEP: collapse([row("A", 2), row("B", 8)]),
        }

    def test_missing_timestamp_vs_bus(self):
        detailed = availability(self.panel, self.times)
        self.assertEqual([r["status"] for r in detailed], ["partial", "absent", "full"])
        self.assertEqual(detailed[0]["weight_shift"], 0)
        self.assertEqual(detailed[1]["weight_shift"], "")
        summary = overview(self.panel, self.times)
        self.assertEqual(summary["missing_slots"], 1)
        self.assertEqual(summary["full_roster_slots"], 1)
        self.assertEqual(summary["missing_cells_in_present_slots"], 1)

    def test_bad_calendars(self):
        for times in [self.times[:2], self.times + [T], []]:
            with self.subTest(times=times), self.assertRaises(ValueError):
                overview(self.panel, times)

    def test_report_intersection(self):
        other = {T: collapse([row("A", 2)]), T + STEP: collapse([row("A", 99)])}
        summary, series = compare(self.panel, other)
        self.assertEqual(summary["paired_slots"], 1)
        self.assertEqual(summary["left_slots"], 2)
        self.assertEqual(summary["right_slots"], 2)
        self.assertEqual(series[0]["mean_change"], 2)

    def test_no_shared_slot_or_name(self):
        for other in [
            {T + STEP: collapse([row("A", 1)])},
            {T: collapse([row("C", 2)])},
        ]:
            with self.assertRaises(ValueError):
                compare(self.panel, other)


class ComparisonTests(unittest.TestCase):
    def test_the_same_cost_can_have_a_different_mean(self):
        left = collapse([row("a", 2), row("b", 8)])
        right = collapse([row("a", 2), row("c", 10)])
        result = compare_slot(T, left, right)
        self.assertEqual(result["shared_names"], 1)
        self.assertEqual(result["changed_names"], 0)
        self.assertEqual(result["shared_mean_change"], 0)
        self.assertEqual(result["mean_change"], 1)

    def test_total_decomposition_including_row_weight(self):
        left = collapse([row("a", 4), row("a", 2), row("b", 9)])
        right = collapse([row("a", 4), row("c", 12)])
        r = compare_slot(T, left, right)
        self.assertEqual(r["left_weight_shift"], 1)
        self.assertEqual(r["left_to_shared"], -3)
        self.assertEqual(r["shared_mean_change"], 1)
        self.assertEqual(r["shared_to_right"], 4)
        self.assertEqual(r["mean_change"], 2)
        self.assertEqual(
            r["mean_change"] + r["left_weight_shift"], right.mean - left.row_mean
        )

    def test_threshold_and_cancellation(self):
        left = collapse([row("a", 0), row("b", 0), row("c", 0)])
        right = collapse([row("a", 8), row("b", -8), row("c", 1e-6)])
        r = compare_slot(T, left, right)
        self.assertEqual(r["changed_names"], 2)
        self.assertAlmostEqual(r["shared_mean_change"], 1e-6 / 3)
        self.assertAlmostEqual(r["sum_abs_cost_change"], 16 + 1e-6)

    def test_cost_changes_weighted_by_cells_vs_slots(self):
        left = {
            T: collapse([row("a", 0)]),
            T + STEP: collapse([row("a", 0), row("b", 0)]),
        }
        right = {T: collapse([row("a", 9)]), T + STEP: left[T + STEP]}
        summary, _ = compare(left, right)
        self.assertEqual(summary["mean_abs_cost_change"], 3)
        self.assertEqual(summary["mean_abs_shared_mean_change"], 4.5)
        self.assertEqual(summary["changed_slots"], 1)
        self.assertEqual(summary["peak_start"], T.isoformat())


class ReportTests(unittest.TestCase):
    def test_published_report_matches_the_checked_tables(self):
        expected = (report.HERE / "report.html").read_text(encoding="utf-8")
        self.assertEqual(report.render(), expected)


if __name__ == "__main__":
    unittest.main()
