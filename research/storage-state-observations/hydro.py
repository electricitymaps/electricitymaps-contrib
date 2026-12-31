# SPDX-License-Identifier: AGPL-3.0-or-later
"""Check ONS reservoir energy in its published MW-month and percent units."""

from __future__ import annotations

import csv
import itertools
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal as D

import sources

FIELDS = [
    "id_subsistema",
    "nom_subsistema",
    "ear_data",
    "ear_max_subsistema",
    "ear_verif_subsistema_mwmes",
    "ear_verif_subsistema_percentual",
]
NAMES = {"N": "NORTE", "NE": "NORDESTE", "SE": "SUDESTE", "S": "SUL"}
THROUGH = date(2026, 12, 29)


@dataclass(frozen=True)
class Reservoir:
    capacity: D
    energy: D
    percent: D

    @property
    def discrepancy(self):
        return abs(100 * self.energy / self.capacity - self.percent)


def decimal(value):
    if isinstance(value, bool) or value is None:
        raise ValueError("Missing or non-numeric reading")
    number = D(str(value))
    if not number.is_finite():
        raise ValueError("Non-finite reading")
    return number


def parse(items, year):
    result = {}
    for item in items:
        if set(item) != set(FIELDS):
            raise ValueError("Unexpected EAR fields")
        code = item[FIELDS[0]].strip()
        if code not in NAMES or item[FIELDS[1]].strip() != NAMES[code]:
            raise ValueError(f"Unknown subsystem {item[FIELDS[0]]!r}")
        day = date.fromisoformat(item[FIELDS[2]])
        if day.year != year:
            raise ValueError("Unexpected reference year")
        if day > THROUGH:
            continue
        key = code, day
        if key in result:
            raise ValueError(f"Duplicate EAR day {key}")
        r = Reservoir(*(decimal(item[k]) for k in FIELDS[3:]))
        if r.capacity <= 0 or r.energy < 0:
            raise ValueError(f"Invalid reservoir quantity {key}")
        result[key] = r
    return result


def annual(folder, year):
    import pyarrow.parquet as pq

    stem = folder / f"EAR_DIARIO_SUBSISTEMA_{year}"
    with stem.with_suffix(".csv").open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f, delimiter=";")
        if reader.fieldnames != FIELDS:
            raise ValueError(f"Unexpected EAR column order in {year}")
        csv_rows = parse(reader, year)
    table = pq.read_table(stem.with_suffix(".parquet"), use_threads=False)
    if table.column_names != FIELDS:
        raise ValueError(f"Unexpected parquet columns in {year}")
    other = parse(table.to_pylist(), year)
    if csv_rows != other:
        mismatch = next(
            key
            for key in set(csv_rows) | set(other)
            if csv_rows.get(key) != other.get(key)
        )
        raise ValueError(f"CSV / Parquet difference at {mismatch}")
    return csv_rows


def calendar(year):
    start = date(year, 1, 1)
    stop = min(THROUGH, date(year, 12, 31))
    return [start + timedelta(days=i) for i in range((stop - start).days + 1)]


def summarize(folder):
    """Make one summary per subsystem and year. Track denominator changes across years."""
    previous = {}
    output = []
    latest = []
    for year in sources.YEARS:
        raw = annual(folder, year)
        dates = calendar(year)
        wanted = set(itertools.product(NAMES, dates))
        if set(raw) != wanted:
            raise ValueError(f"Incorrect number of subsystem-days in {year}")
        for code, name in NAMES.items():
            series = [raw[code, day] for day in dates]
            increments = []
            for day, r in zip(dates, series, strict=True):
                if r.capacity != previous.get(code, r.capacity):
                    increments.append(day)
                previous[code] = r.capacity
            low = min(dates, key=lambda d: raw[code, d].percent)
            high = max(dates, key=lambda d: raw[code, d].percent)
            worst = max(r.discrepancy for r in series)
            output.append(
                {
                    "year": year,
                    "subsystem": code,
                    "days": len(dates),
                    "start": str(dates[0]),
                    "through": str(dates[-1]),
                    "min_pct": str(raw[code, low].percent),
                    "min_on": str(low),
                    "max_pct": str(raw[code, high].percent),
                    "max_on": str(high),
                    "max_abs_difference_pp": str(worst.quantize(D("0.000000000001"))),
                    "outside_rounding": sum(
                        r.discrepancy > D("0.00005") for r in series
                    ),
                    "out_of_bounds": sum(
                        r.energy > r.capacity or not 0 <= r.percent <= 100
                        for r in series
                    ),
                    "changes_in_maximum": len(increments),
                    "first_capacity_MW_month": str(series[0].capacity),
                    "last_capacity_MW_month": str(series[-1].capacity),
                }
            )
            if dates[-1] == THROUGH:
                latest.append(
                    {
                        "date": str(THROUGH),
                        "subsystem": code,
                        "name": name,
                        "reported_MW_month": str(series[-1].energy),
                        "maximum_MW_month": str(series[-1].capacity),
                        "reported_percent": str(series[-1].percent),
                    }
                )
    return output, latest
