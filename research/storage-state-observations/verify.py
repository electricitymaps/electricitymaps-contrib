# SPDX-License-Identifier: AGPL-3.0-or-later
"""Reconcile tables and checksums using the Python standard library."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
from datetime import date
from decimal import Decimal as D
from pathlib import Path

import australia
import batteries
import compile_data
import hydro
import integrate
import sources

HERE = Path(__file__).resolve().parent
TABLES = {
    "hydro-annual",
    "hydro-latest",
    "battery-coverage",
    "battery-comparisons",
    "battery-sensitivity",
    "dispatch-intervals",
}


def tables(folder):
    manifest = json.loads((folder / "digests.json").read_bytes())
    names = {"source-files.json"} | {name + ".csv" for name in TABLES}
    if set(manifest) != names:
        raise ValueError("Unexpected table set")
    for name in names:
        if hashlib.sha256((folder / name).read_bytes()).hexdigest() != manifest[name]:
            raise ValueError(f"Table content has changed: {name}")
    files = json.loads((folder / "source-files.json").read_bytes())
    expected = sources.resource_map()
    assert len(files) == 129 and set(files) == set(expected)
    for name, source in expected.items():
        record = files[name]
        assert record["bytes"] > 0 and record["url"] == source
        assert re.fullmatch("[a-f0-9]{64}", record["sha256"])
    result = {}
    for key in TABLES:
        with (folder / (key + ".csv")).open(encoding="utf-8", newline="") as f:
            result[key] = list(csv.DictReader(f))
    return result


def reservoir(data):
    rows = data["hydro-annual"]
    expected = [(y, c) for y in sources.YEARS for c in hydro.NAMES]
    assert [(int(r["year"]), r["subsystem"]) for r in rows] == expected
    assert len(rows) == 108 and sum(int(r["days"]) for r in rows) == 39_440
    assert sum(int(r["changes_in_maximum"]) for r in rows) == 51
    assert sum(int(r["out_of_bounds"]) for r in rows) == 2_390
    assert max(D(r["max_pct"]) for r in rows) == D("112.4969")
    for row in rows:
        dates = hydro.calendar(int(row["year"]))
        assert int(row["days"]) == len(dates)
        assert (row["start"], row["through"]) == (str(dates[0]), str(dates[-1]))
        assert date.fromisoformat(row["min_on"]) in dates
        assert date.fromisoformat(row["max_on"]) in dates
        assert 0 <= D(row["min_pct"]) < 100
        assert D(row["min_pct"]) <= D(row["max_pct"]) < 120
        assert 0 <= int(row["out_of_bounds"]) <= int(row["days"])
        assert bool(int(row["out_of_bounds"])) == (D(row["max_pct"]) > 100)
        assert D(row["max_abs_difference_pp"]) <= D("0.00005")
        assert int(row["outside_rounding"]) == 0
    last = data["hydro-latest"]
    assert [r["subsystem"] for r in last] == list(hydro.NAMES)
    for r in last:
        assert r["date"] == str(hydro.THROUGH)
        scaled = 100 * D(r["reported_MW_month"]) / D(r["maximum_MW_month"])
        assert abs(scaled - D(r["reported_percent"])) <= D("0.00005")


def battery(data):
    coverage = data["battery-coverage"]
    assert [r["day"] for r in coverage] == [str(day) for day in sources.CA_DAYS]
    assert sum(int(r["state_numeric"]) for r in coverage) == 10_066
    assert sum(int(r["csv_sum_diff_over_1_MW"]) for r in coverage) == 9_263
    valid = {}
    for row in coverage:
        expected = batteries.local_day_minutes(date.fromisoformat(row["day"]))
        assert int(row["civil_minutes"]) == expected
        assert int(row["display_positions"]) == 288
        assert row["compare"] == str(expected == 1440)
        assert int(row["state_numeric"]) == 288 - len(row["missing_labels"].split())
        assert D(row["min_MWh"]) <= D(row["start_MWh"]) <= D(row["max_MWh"])
        if expected == 1440:
            valid[row["day"]] = row
    assert len(valid) == 33
    values = data["battery-comparisons"]
    target = [(day, k, m, str(e)) for day in valid for k, m, e in integrate.models()]
    found = []
    for r in values:
        found.append((r["day"], r["power"], r["method"], r["one_way_efficiency"]))
        expected = valid[r["day"]]
        assert int(r["steps"]) == int(expected["state_numeric"]) - 1
        assert r["last_label"] == batteries.label(int(r["steps"]))
        if r["day"] == "2026-12-15":
            assert r["last_label"] == "23:45"
        else:
            assert r["reported_end_MWh"] == expected["last_displayed_MWh"]
        delta = D(r["integrated_end_MWh"]) - D(r["reported_end_MWh"])
        assert delta == D(r["signed_end_difference_MWh"])
        assert abs(delta) == D(r["abs_end_difference_MWh"])
        assert D(r["largest_abs_difference_MWh"]) >= abs(delta)
        assert D(r["integrated_end_MWh"]) > 0 and D(r["reported_end_MWh"]) > 0
    assert found == target and len(values) == 594
    summary = integrate.summaries(values)
    assert all(r["steps"] == 9469 and r["days"] == 33 for r in summary)
    assert compile_data.table(summary) == compile_data.table(
        data["battery-sensitivity"]
    )


def dispatch(data):
    rows = data["dispatch-intervals"]
    assert [s["first_batch"] for s in rows[:-1]] == list(australia.BATCHES)
    assert len(rows) == 4
    for r in rows:
        assert int(r["unit_rows"]) == int(r["both_energy_fields"]) + int(
            r["neither_energy_field"]
        )
        assert (
            int(r["complete_units"])
            <= int(r["min_units_per_interval"])
            <= int(r["max_units_per_interval"])
            <= int(r["units_with_any_pair"])
        )
        assert (
            int(r["consecutive_unit_pairs"])
            >= int(r["different"])
            >= int(r["over_1_MWh"])
        )
        assert D(r["median_abs_gap_MWh"]) <= D(r["max_abs_gap_MWh"])
    overall = rows[-1]
    for key, value in (
        ("intervals", 864),
        ("unit_rows", 507360),
        ("both_energy_fields", 64527),
    ):
        assert sum(int(r[key]) for r in rows[:-1]) == int(overall[key]) == value
    for key, value in (
        ("complete_units", 60),
        ("units_with_any_pair", 75),
        ("consecutive_unit_pairs", 64433),
        ("over_1_MWh", 5656),
    ):
        assert int(overall[key]) == value
    assert D(overall["median_abs_gap_MWh"]) == D("0.07493")
    cross = int(overall["consecutive_unit_pairs"]) - sum(
        int(r["consecutive_unit_pairs"]) for r in rows[:-1]
    )
    assert cross == 150


def check(folder):
    if not __debug__:
        raise RuntimeError("Run without -O")
    data = tables(folder)
    reservoir(data)
    battery(data)
    dispatch(data)
    return data


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path, nargs="?", default=HERE / "data")
    verified = check(parser.parse_args().folder)
    print("Checked", len(verified), "tables referring to 129 source files.")
