# SPDX-License-Identifier: AGPL-3.0-or-later
"""Compare consecutive dispatch records for the same AEMO unit."""

from __future__ import annotations

import csv
import io
import zipfile
from collections import defaultdict
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from itertools import pairwise
from statistics import median

NEMWEB = "https://www.nemweb.com.au/Reports/CURRENT/Next_Day_Dispatch/"
BATCHES = {
    "20261227": "0000000556460628",
    "20261228": "0000000556642883",
    "20261229": "0000000556830232",
}
FIELDS = (
    "SETTLEMENTDATE",
    "DISPATCHINTERVAL",
    "DUID",
    "INTERVENTION",
    "RUNNO",
    "INITIAL_ENERGY_STORAGE",
    "ENERGY_STORAGE",
)


def filename(tag):
    return f"PUBLIC_NEXT_DAY_DISPATCH_{tag}_{BATCHES[tag]}.zip"


def inputs():
    return {filename(tag): NEMWEB + filename(tag) for tag in BATCHES}


def date_labels(tag):
    """Preserve market labels. Each selected batch runs from 04:05 through 04:00."""
    base = datetime.combine(date.fromisoformat(tag), time(4))
    return {
        tag + f"{pos:03d}": (base + timedelta(minutes=5 * pos)).strftime(
            "%Y/%m/%d %H:%M:%S"
        )
        for pos in range(1, 289)
    }


def parse(reader, tag):
    header = next(reader)
    if header[:5] != ["C", "NEMP.WORLD", "NEXT_DAY_DISPATCH", "AEMO", "PUBLIC"]:
        raise ValueError("Unexpected AEMO report")
    if header[7] != BATCHES[tag]:
        raise ValueError("Unexpected AEMO release")
    labels = date_labels(tag)
    columns = next(reader)
    if columns[:4] != ["I", "DISPATCH", "UNIT_SOLUTION", "6"]:
        raise ValueError("Unexpected unit table or version")
    if any(columns.count(k) != 1 for k in FIELDS):
        raise ValueError("Missing or repeated field")
    indices = [columns.index(k) for k in FIELDS]
    data = {key: {} for key in labels}
    seen = {key: set() for key in labels}
    total = 0
    for row in reader:
        if row[:4] != ["D", "DISPATCH", "UNIT_SOLUTION", "6"]:
            if row[:3] == ["I", "DISPATCH", "LOCAL_PRICE"]:
                break
            raise ValueError("Bad unit row or unidentified end of table")
        if len(row) != len(columns):
            raise ValueError("Bad record length")
        label, interval, unit, iv, run, initial, estimate = (row[i] for i in indices)
        if (iv, run) != ("0", "1"):
            raise ValueError(
                "Intervention or alternative run requires separate handling"
            )
        if label != labels.get(interval):
            raise ValueError(f"Unexpected dispatch interval {interval} at {label}")
        if not unit or unit in seen[interval]:
            raise ValueError("Missing unit ID or duplicate unit in one interval")
        seen[interval].add(unit)
        total += 1
        if not initial and not estimate:
            continue
        if not initial or not estimate:
            raise ValueError("Only one of the two energy fields is present")
        pair = (Decimal(initial), Decimal(estimate))
        if any(not x.is_finite() for x in pair):
            raise ValueError("Non-finite reading")
        data[interval][unit] = pair
    else:
        raise ValueError("Truncated unit table")
    if not all(data.values()):
        raise ValueError("A whole interval has no paired storage readings")
    return total, list(data.values())


def read(folder, tag):
    source = folder / filename(tag)
    with zipfile.ZipFile(source) as z:
        members = z.infolist()
        if (
            len(members) != 1
            or members[0].filename != source.stem + ".CSV"
            or not 0 < members[0].file_size < 200_000_000
        ):
            raise ValueError("Unexpected NEM file layout")
        with (
            z.open(members[0]) as raw,
            io.TextIOWrapper(raw, encoding="utf-8-sig") as f,
        ):
            result = parse(csv.reader(f), tag)
            # Finish the stream so the zip reader checks its CRC.
            while f.read(1024 * 1024):
                pass
            return result


def adjacent(intervals):
    """Take absolute differences before aggregating, and never bridge a missing record."""
    for left, right in pairwise(intervals):
        for unit in left.keys() & right.keys():
            yield abs(left[unit][1] - right[unit][0])


def stats(first, last, total, records):
    seen = defaultdict(int)
    ever_nonzero = set()
    for row in records:
        for unit, (initial, _) in row.items():
            seen[unit] += 1
            if initial:
                ever_nonzero.add(unit)
    fixed = {k for k, v in seen.items() if v == len(records)}
    initial_totals = [sum(row[k][0] for k in fixed) for row in records]
    gaps = list(adjacent(records))
    paired = sum(seen.values())
    return {
        "first_batch": first,
        "last_batch": last,
        "intervals": len(records),
        "unit_rows": total,
        "both_energy_fields": paired,
        "neither_energy_field": total - paired,
        "units_with_any_pair": len(seen),
        "units_with_nonzero_start": len(ever_nonzero),
        "min_units_per_interval": min(map(len, records)),
        "max_units_per_interval": max(map(len, records)),
        "complete_units": len(fixed),
        "complete_panel_min_start_MWh": min(initial_totals) if fixed else None,
        "complete_panel_max_start_MWh": max(initial_totals) if fixed else None,
        "consecutive_unit_pairs": len(gaps),
        "different": sum(x > 0 for x in gaps),
        "over_1_MWh": sum(x > 1 for x in gaps),
        "median_abs_gap_MWh": median(gaps),
        "max_abs_gap_MWh": max(gaps),
    }


def summarize(folder):
    sequence = []
    overall = 0
    rows = []
    previous = None
    for tag in sorted(BATCHES):
        day = date.fromisoformat(tag)
        if previous and day != previous + timedelta(days=1):
            raise ValueError("Do not link non-consecutive batches")
        total, records = read(folder, tag)
        rows.append(stats(tag, tag, total, records))
        sequence.extend(records)
        overall += total
        previous = day
    rows.append(stats(min(BATCHES), max(BATCHES), overall, sequence))
    return rows
