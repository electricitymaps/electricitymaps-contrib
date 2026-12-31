"""Metrics comparing exact display names and co-observed half-hours."""

from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
from math import fsum, isclose
from statistics import fmean, median

from reader import Reading, Sample

# Round differences to nine places before testing a one-micro-unit threshold.
# Otherwise an exact one-micro-unit gap can count as larger in binary.
EPSILON = 1e-6


@dataclass(frozen=True)
class Slot:
    by_name: dict[str, float]
    rows: int
    row_mean: float
    conflicting_names: int
    negative_rows: int
    congested_rows: int
    smallest: float
    largest: float
    balance_error: float

    @property
    def mean(self) -> float:
        return fmean(self.by_name.values())


Panel = dict[datetime, Slot]


def collapse(rows: list[Reading]) -> Slot:
    """Give each display name one vote, averaging its rows within this slot."""
    if not rows:
        raise ValueError("No rows for this interval")
    groups = defaultdict(list)
    for row in rows:
        groups[row.name].append(row.total)
    return Slot(
        {name: fmean(groups[name]) for name in sorted(groups)},
        len(rows),
        fmean(row.total for row in rows),
        sum(round(max(costs) - min(costs), 9) > EPSILON for costs in groups.values()),
        sum(row.total < 0 for row in rows),
        sum(row.congestion != 0 for row in rows),
        min(row.total for row in rows),
        max(row.total for row in rows),
        max(abs(row.total - (row.energy + row.congestion)) for row in rows),
    )


def digest(sample: Sample) -> str:
    """Fingerprint selected 220 kV data independently of workbook metadata."""
    h = hashlib.sha256()
    for t, rows in sorted(sample.items()):
        for row in sorted(rows):
            entry = [
                t.isoformat(),
                row.name,
                row.code,
                *[
                    format(value, ".15g")
                    for value in (row.total, row.energy, row.congestion)
                ],
            ]
            h.update((json.dumps(entry, separators=(",", ":")) + "\n").encode())
    return h.hexdigest()


def overview(panel: Panel, schedule: list[datetime]) -> dict:
    """A source's own union of display names is the reference for coverage."""
    if (
        not panel
        or set(panel).difference(schedule)
        or len(set(schedule)) != len(schedule)
    ):
        raise ValueError("Unexpected time grid")
    names = {name for s in panel.values() for name in s.by_name}
    rows = sum(s.rows for s in panel.values())
    cells = sum(len(s.by_name) for s in panel.values())
    offsets = {t: panel[t].mean - panel[t].row_mean for t in sorted(panel)}
    peak = max(offsets, key=lambda t: abs(offsets[t]))
    return {
        "expected_slots": len(schedule),
        "observed_slots": len(panel),
        "missing_slots": len(schedule) - len(panel),
        "names": len(names),
        "full_roster_slots": sum(len(s.by_name) == len(names) for s in panel.values()),
        "min_names": min(len(s.by_name) for s in panel.values()),
        "rows": rows,
        "name_slots": cells,
        "missing_cells_in_present_slots": len(names) * len(panel) - cells,
        "extra_rows": rows - cells,
        "conflicting_name_slots": sum(s.conflicting_names for s in panel.values()),
        "negative_rows": sum(s.negative_rows for s in panel.values()),
        "nonzero_congestion_rows": sum(s.congested_rows for s in panel.values()),
        "min_cost": min(s.smallest for s in panel.values()),
        "max_cost": max(s.largest for s in panel.values()),
        "max_balance_error": max(s.balance_error for s in panel.values()),
        "max_abs_weight_shift": abs(offsets[peak]),
        "weight_peak_start": peak.isoformat() if abs(offsets[peak]) > EPSILON else "",
    }


def compare_slot(t: datetime, left: Slot, right: Slot) -> dict:
    """Decompose the change between two name-weighted means.

    Moving each source to the intersection holds the set of names fixed.
    No claim is made that text equality proves physical identity.
    """
    common = sorted(left.by_name.keys() & right.by_name.keys())
    if not common:
        raise ValueError(f"No shared bus names at {t}")
    a = fmean(left.by_name[n] for n in common)
    b = fmean(right.by_name[n] for n in common)
    errors = [abs(right.by_name[n] - left.by_name[n]) for n in common]
    left_selection = a - left.mean
    revision = b - a
    right_selection = right.mean - b
    gap = right.mean - left.mean
    if not isclose(left_selection + revision + right_selection, gap, abs_tol=1e-9):
        raise ArithmeticError("Mean changes do not reconcile")
    return {
        "start": t.isoformat(),
        "left_names": len(left.by_name),
        "right_names": len(right.by_name),
        "shared_names": len(common),
        "changed_names": sum(round(value, 9) > EPSILON for value in errors),
        "sum_abs_cost_change": fsum(errors),
        "max_abs_cost_change": max(errors),
        "left_weight_shift": left.mean - left.row_mean,
        "left_to_shared": left_selection,
        "shared_mean_change": revision,
        "shared_to_right": right_selection,
        "mean_change": gap,
    }


def compare(left: Panel, right: Panel) -> tuple[dict, list[dict]]:
    """Pair only observed slots. Return coverage on both sides of the join."""
    common = sorted(left.keys() & right.keys())
    if not common:
        raise ValueError("No common half-hours")
    pairs = [compare_slot(t, left[t], right[t]) for t in common]
    observed = sum(p["shared_names"] for p in pairs)
    gap = [abs(p["mean_change"]) for p in pairs]
    peak = pairs[gap.index(max(gap))]
    summary = {
        "left_slots": len(left),
        "right_slots": len(right),
        "paired_slots": len(pairs),
        "shared_name_slots": observed,
        "changed_name_slots": sum(p["changed_names"] for p in pairs),
        "changed_slots": sum(p["changed_names"] > 0 for p in pairs),
        "mean_abs_cost_change": fsum(p["sum_abs_cost_change"] for p in pairs)
        / observed,
        "max_abs_cost_change": max(p["max_abs_cost_change"] for p in pairs),
        "mean_abs_shared_mean_change": fmean(
            abs(p["shared_mean_change"]) for p in pairs
        ),
        "mean_abs_mean_change": fmean(gap),
        "median_abs_mean_change": median(gap),
        "max_abs_mean_change": max(gap),
        "peak_start": peak["start"] if max(gap) > EPSILON else "",
    }
    return summary, pairs
