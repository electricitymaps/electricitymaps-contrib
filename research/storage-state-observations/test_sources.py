# SPDX-License-Identifier: AGPL-3.0-or-later
"""Boundary, schema and accounting checks with small constructed inputs."""

from __future__ import annotations

import copy
import json
import unittest
from datetime import date, timedelta
from decimal import Decimal as D
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import australia
import batteries
import dashboard
import hydro
import integrate
import sources
import verify

HERE = Path(__file__).resolve().parent
DATE = date(2026, 12, 13)


def chart():
    slots = json.dumps([10] * 286 + ["NA", "NA"])
    return f"""
<title>Daily Energy Storage Report - Dec 13, 2026</title>
<h2>Battery Resources - System Level</h2><h3>Total State of Charge</h3>
var index_rtd = {{ plotOptions: {{series: {{pointInterval:5 * 60 * 1000}}}} }};
var dates = {{pointStart: Date.UTC(2026, 11, 13)}};
var tot_charge_rtd = {slots};
var tot_energy_rtd = {slots};
var options_tot_energy = {{text: "MW", data: tot_energy_rtd, name: "RTD"}};
var options_tot_charge = {{text: "MWh", data: tot_charge_rtd, name: "RTD"}};
"""


def day(civil=DATE):
    p = [D(12), D(-12)] + [D(0)] * 286
    return batteries.Day(civil, [D(20)] * 288, p, p, p, p)


def fixture():
    src = zip(
        hydro.FIELDS,
        ["N ", "NORTE", "2011-05-29", "12779.301", "14376.317", "112.4969"],
        strict=True,
    )
    return dict(src)


def unit_rows(tag="20261227"):
    data = [
        [
            "C",
            "NEMP.WORLD",
            "NEXT_DAY_DISPATCH",
            "AEMO",
            "PUBLIC",
            "date",
            "time",
            australia.BATCHES[tag],
        ],
        ["I", "DISPATCH", "UNIT_SOLUTION", "6", *australia.FIELDS],
    ]
    for interval, stamp in australia.date_labels(tag).items():
        for name, a, b in (("one", "0", "5"), ("two", "", "")):
            data.append(
                [
                    "D",
                    "DISPATCH",
                    "UNIT_SOLUTION",
                    "6",
                    stamp,
                    interval,
                    name,
                    "0",
                    "1",
                    a,
                    b,
                ]
            )
    data.append(["I", "DISPATCH", "LOCAL_PRICE", "1"])
    return data


class ReportTests(unittest.TestCase):
    def test_parse_explicit_missing(self):
        state, awards = batteries.report(chart(), DATE)
        self.assertEqual(state, awards)
        self.assertEqual(state[-3:], [D(10), None, None])

    def test_reject_changed_date(self):
        with self.assertRaises(ValueError):
            batteries.report(chart(), DATE + timedelta(days=1))

    def test_reject_mislabelled_chart(self):
        for a, b in [
            ("MWh", "MW"),
            ("5 * 60", "15 * 60"),
            ('name: "RTD"', 'name: "IFM"'),
        ]:
            with self.assertRaises(ValueError):
                batteries.report(chart().replace(a, b), DATE)

    def test_reject_unexpected_markers(self):
        for token in ("NaN", "null", "true", '"0"', "undefined", "Infinity"):
            with self.subTest(token=token), self.assertRaises(ValueError):
                batteries.report(chart().replace('"NA"', token), DATE)

    def test_reject_ambiguous_fields(self):
        with self.assertRaises(ValueError):
            batteries.report(chart() + "var tot_charge_rtd = [];", DATE)

    def test_reject_invalid_intervals(self):
        for values in [[1] * 287, [1] * 289, [-1] * 288]:
            page = chart().replace(
                json.dumps([10] * 286 + ["NA", "NA"]), json.dumps(values)
            )
            with self.assertRaises(ValueError):
                batteries.report(page, DATE)

    def test_csv_zero_missing_and_duplicates(self):
        rows = [",".join(batteries.HEADERS)] + [
            f"{batteries.label(i)},-3,,0" for i in range(288)
        ]
        a, b, c = batteries.csv_flows("\n".join(rows))
        self.assertEqual((a[0], b[0], c[0]), (D(-3), None, D(0)))
        rows[2] = rows[1]
        with self.assertRaises(ValueError):
            batteries.csv_flows("\n".join(rows))

    def test_transitions_are_not_ordinary_days(self):
        for value, minutes in [(date(2026, 3, 8), 1380), (date(2026, 11, 1), 1500)]:
            self.assertEqual(batteries.local_day_minutes(value), minutes)
            with self.assertRaises(ValueError):
                integrate.run(day(value), "total", "left", D(1))
        self.assertEqual(batteries.local_day_minutes(DATE), 1440)


class AccountingTests(unittest.TestCase):
    def test_mw_to_mwh(self):
        series = integrate.run(day(), "award", "left", D(1))
        self.assertEqual(len(series), 287)
        self.assertEqual([x for x, _ in series[:2]], [D(19), D(20)])

    def test_sign_and_losses(self):
        self.assertEqual(integrate.energy_rate(D(9), D("0.9")), -10)
        self.assertEqual(integrate.energy_rate(D(-10), D("0.9")), 9)
        self.assertLess(integrate.increment(D(12), D(-12), "trapezoid", D("0.95")), 0)

    def test_no_clipping(self):
        d = day()
        d.state[0] = D(0)
        self.assertEqual(integrate.run(d, "award", "left", D(1))[0][0], -1)

    def test_do_not_bridge_gaps(self):
        d = day()
        d.standalone[2] = None
        for mode, length in [("left", 2), ("right", 1), ("trapezoid", 1)]:
            self.assertEqual(len(integrate.run(d, "standalone", mode, D(1))), length)
        d.state[1] = None
        self.assertEqual(integrate.run(d, "award", "left", D(1)), [])

    def test_reject_missing_anchor(self):
        d = day()
        d.state[0] = None
        with self.assertRaises(ValueError):
            integrate.run(d, "standalone", "left", D(1))

    def test_efficiency_domain(self):
        for n in ("0", "1.1", "-0.01"):
            with self.assertRaises(ValueError):
                integrate.energy_rate(D(2), D(n))

    def test_no_hidden_inference_about_scope(self):
        with self.assertRaises(ValueError):
            integrate.run(day(), "hybrid", "left", D(1))


class HydroTests(unittest.TestCase):
    def test_preserve_published_percent_above_one_hundred(self):
        raw = hydro.parse([fixture()], 2011)
        reading = raw["N", date(2011, 5, 29)]
        self.assertEqual(reading.percent, D("112.4969"))
        self.assertLess(reading.discrepancy, D("0.00005"))

    def test_padding_collisions(self):
        with self.assertRaises(ValueError):
            hydro.parse([fixture(), {**fixture(), "id_subsistema": "N"}], 2011)

    def test_unknown_subsystem(self):
        with self.assertRaises(ValueError):
            hydro.parse([{**fixture(), "nom_subsistema": "SUL"}], 2011)

    def test_invalid_energy(self):
        for value in ["0", "-1", "NaN", "Infinity", None, False]:
            with self.assertRaises(ValueError):
                hydro.parse([{**fixture(), "ear_max_subsistema": value}], 2011)

    def test_calendar(self):
        self.assertEqual(len(hydro.calendar(2000)), 366)
        self.assertEqual(len(hydro.calendar(2026)), 363)


class SourceTests(unittest.TestCase):
    def test_reject_unexpected_content_before_caching(self):
        for suffix, blob in (
            ("pdf", b"Missing source"),
            ("parquet", b"PAR2"),
            ("csv", b"  <HTML><title>Unavailable</title>"),
        ):
            name = "sample." + suffix
            uri = "https://example.org/" + name
            with (
                self.subTest(suffix=suffix),
                TemporaryDirectory() as tmp,
                patch.object(sources, "resource_map", return_value={name: uri}),
                patch.object(sources, "read_url", return_value=blob),
            ):
                with self.assertRaises(ValueError):
                    sources.manifest(Path(tmp), fetch=True)
                self.assertFalse((Path(tmp) / name).exists())


class NEMTests(unittest.TestCase):
    def test_zero_and_missing(self):
        count, records = australia.parse(iter(unit_rows()), "20261227")
        self.assertEqual(count, 576)
        self.assertEqual(records[0], {"one": (D(0), D(5))})
        self.assertEqual(len(records), 288)

    def test_fewer_than_two_intervals(self):
        for records in ([], [{"unit": (0, 5)}]):
            with self.subTest(records=records):
                self.assertEqual(list(australia.adjacent(records)), [])

    def test_consecutive_pairs_from_an_iterator(self):
        rows = [{"a": (2, 7)}, {"a": (3, 1)}, {"a": (4, 8)}]
        self.assertEqual(list(australia.adjacent(iter(rows))), [4, 3])

    def test_no_link_over_missing_unit(self):
        rows = [{"a": (0, 1)}, {"b": (2, 3)}, {"a": (4, 5), "b": (6, 7)}]
        self.assertEqual(list(australia.adjacent(rows)), [3])

    def test_duplicate_unit(self):
        rows = unit_rows()
        rows.insert(2, rows[2])
        with self.assertRaises(ValueError):
            australia.parse(iter(rows), "20261227")

    def test_disallow_ambiguous_dispatch(self):
        for index, value in [(4, "unknown"), (7, "1"), (8, "2"), (9, ""), (10, "nan")]:
            rows = unit_rows()
            rows[2][index] = value
            with self.assertRaises(ValueError):
                australia.parse(iter(rows), "20261227")

    def test_truncation(self):
        with self.assertRaises(ValueError):
            australia.parse(iter(unit_rows()[:-1]), "20261227")


class ArchiveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = verify.check(HERE / "data")

    def test_embedded_tables(self):
        data = json.loads(dashboard.payload(self.data))
        for name, (keys, *rows) in data["tables"].items():
            restored = [dict(zip(keys, row, strict=True)) for row in rows]
            self.assertEqual(restored, self.data[name])
        self.assertEqual(set(self.data), set(data["tables"]))

    def test_safe_text(self):
        text = "</script><p>"
        raw = dashboard.payload({"a": [{"b": text}]})
        self.assertNotIn("<", raw)
        self.assertEqual(json.loads(raw)["tables"]["a"][1][0], text)

    def test_report_matches_tables(self):
        self.assertEqual(
            (HERE / "report.html").read_text(encoding="utf-8"), dashboard.render()
        )

    def test_reject_clipped_peak(self):
        data = copy.deepcopy(self.data)
        data["hydro-annual"][0]["max_pct"] = "100"
        with self.assertRaises(AssertionError):
            verify.reservoir(data)

    def test_source_counts(self):
        self.assertEqual(len(sources.resource_map()), 129)
        self.assertEqual(len(sources.CA_DAYS), 35)

    def test_reject_missing_day(self):
        data = copy.deepcopy(self.data)
        data["battery-coverage"].pop()
        with self.assertRaises(AssertionError):
            verify.battery(data)

    def test_reject_inconsistent_delta(self):
        data = copy.deepcopy(self.data)
        data["battery-comparisons"][0]["integrated_end_MWh"] = "0"
        with self.assertRaises(AssertionError):
            verify.battery(data)

    def test_reject_miscounted_panel(self):
        data = copy.deepcopy(self.data)
        data["dispatch-intervals"][-1]["complete_units"] = "75"
        with self.assertRaises(AssertionError):
            verify.dispatch(data)


if __name__ == "__main__":
    unittest.main()
