# SPDX-License-Identifier: AGPL-3.0-or-later
"""Parse CAISO report positions as displayed, without evaluating web scripts."""

from __future__ import annotations

import csv
import io
import json
import re
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

import sources

HEADERS = ["Time", "Total batteries", "Stand-alone batteries", "Hybrid batteries"]
SLOTS = 288
ZONE = ZoneInfo("America/Los_Angeles")


def label(position):
    hour, twelfth = divmod(position, 12)
    return f"{hour:02d}:{5 * twelfth:02d}"


def local_day_minutes(day):
    """Physical length of this California civil day, for the transition guard."""
    start = datetime.combine(day, time(), ZONE).astimezone(UTC)
    stop = datetime.combine(day + timedelta(days=1), time(), ZONE).astimezone(UTC)
    return int((stop - start).total_seconds()) // 60


def unique(pattern, body):
    matches = re.findall(pattern, body)
    if len(matches) != 1:
        raise ValueError(f"Expected one match for {pattern}, found {len(matches)}")
    return matches[0]


def numbers(data, key):
    """Only the report's literal numeric array and its explicit NA marker are valid."""
    raw = unique(r"\b" + re.escape(key) + r"\s*=\s*(\[[^\]]*\])", data)
    values = json.loads(raw, parse_float=Decimal, parse_int=Decimal)
    if len(values) != SLOTS:
        raise ValueError(f"Expected {SLOTS} display positions for {key}")
    for i, entry in enumerate(values):
        if entry == "NA":
            values[i] = None
        elif not isinstance(entry, Decimal) or not entry.is_finite():
            raise ValueError(f"Non-numeric or unrecognised value in {key}")
    return values


def report(html, day):
    """The chart supplies a date and a regular axis, not per-reading UTC timestamps."""
    stamp = unique(r"pointStart:\s*Date.UTC\((\d+),\s*(\d+),\s*(\d+)\)", html)
    if tuple(map(int, stamp)) != (day.year, day.month - 1, day.day):
        raise ValueError("Report and requested dates disagree")
    month_name = sources.MONTHS[day.month - 1].title()
    heading = unique(r"<title>\s*Daily Energy Storage Report - ([^<]+)</title>", html)
    valid = {f"{month_name} {d}, {day.year}" for d in [str(day.day), f"{day.day:02d}"]}
    if heading.strip() not in valid:
        raise ValueError(f"Unexpected report title date: {heading}")
    if not re.search(
        r"var index_rtd\s*=\s*\{[^;]*pointInterval:\s*5\s*\*\s*60\s*\*\s*1000", html
    ):
        raise ValueError("Unrecognised RTD interval")
    if (
        "Battery Resources - System Level" not in html
        or "Total State of Charge" not in html
    ):
        raise ValueError("Battery section not identified")
    for key, units in [("charge", "MWh"), ("energy", "MW")]:
        block = unique(r"var options_tot_" + key + r"\s*=\s*(\{[^;]+\})\s*;", html)
        if f'text: "{units}"' not in block:
            raise ValueError(f"Unexpected unit on the {key} chart")
        if not re.search(rf'data:\s*tot_{key}_rtd,\s*name:\s*"RTD"', block):
            raise ValueError("Unrecognised RTD chart binding")
    state = numbers(html, "tot_charge_rtd")
    if any(x is not None and x < 0 for x in state):
        raise ValueError("Negative storage reading")
    return state, numbers(html, "tot_energy_rtd")


def csv_flows(text):
    reader = csv.reader(io.StringIO(text, newline=""))
    if next(reader) != HEADERS:
        raise ValueError("Unexpected storage CSV header")
    rows = []
    for i, row in enumerate(reader):
        if len(row) != 4 or row[0] != label(i):
            raise ValueError(f"Unexpected time row {i}")
        values = [Decimal(x) if x else None for x in row[1:]]
        if any(x is not None and not x.is_finite() for x in values):
            raise ValueError("Non-finite CSV entry")
        rows.append(values)
    if len(rows) != SLOTS:
        raise ValueError("Unexpected number of storage CSV rows")
    return tuple(map(list, zip(*rows, strict=True)))


@dataclass
class Day:
    day: date
    state: list
    award: list
    total: list
    standalone: list
    hybrid: list

    @property
    def comparable(self):
        return local_day_minutes(self.day) == 1440

    def coverage(self):
        available = [i for i, x in enumerate(self.state) if x is not None]
        values = [self.state[i] for i in available]
        if not available:
            raise ValueError(f"No state readings on {self.day}")
        gaps = [
            abs(total - single - hybrid)
            for total, single, hybrid in zip(
                self.total, self.standalone, self.hybrid, strict=True
            )
            if None not in (total, single, hybrid)
        ]
        return {
            "day": self.day.isoformat(),
            "civil_minutes": local_day_minutes(self.day),
            "display_positions": len(self.state),
            "state_numeric": len(values),
            "missing_labels": " ".join(
                label(i) for i, x in enumerate(self.state) if x is None
            ),
            "award_numeric": sum(x is not None for x in self.award),
            "standalone_numeric": sum(x is not None for x in self.standalone),
            "start_MWh": self.state[0],
            "last_displayed_MWh": self.state[-1],
            "min_MWh": min(values),
            "max_MWh": max(values),
            "all_power_fields_numeric": len(gaps),
            "csv_sum_diff_over_1_MW": sum(x > 1 for x in gaps),
            "max_csv_sum_diff_MW": max(gaps, default=None),
            "compare": self.comparable,
        }


def read(folder, day):
    page = (folder / f"caiso-{day}.html").read_text(encoding="utf-8-sig")
    csv_text = (folder / f"caiso-{day}.csv").read_text(encoding="utf-8-sig")
    state, award = report(page, day)
    return Day(day, state, award, *csv_flows(csv_text))
