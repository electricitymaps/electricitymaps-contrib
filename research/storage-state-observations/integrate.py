# SPDX-License-Identifier: AGPL-3.0-or-later
"""Sensitivity of within-day energy integration to alignment and source choice."""

from __future__ import annotations

from decimal import Decimal as D
from itertools import product
from statistics import median

from batteries import SLOTS, label

POWER = ("award", "standalone", "total")
METHODS = ("left", "right", "trapezoid")
EFFICIENCIES = (D(1), D("0.95"))
HOUR = D(1) / 12


def energy_rate(power, eta):
    """Grid MW > 0 discharges the store. The same one-way efficiency applies both ways."""
    if not 0 < eta <= 1 or not power.is_finite():
        raise ValueError("Invalid power or efficiency")
    return -power / eta if power >= 0 else -power * eta


def increment(left, right, method, eta):
    """Apply efficiency before averaging. A missing required endpoint breaks the series."""
    if method == "left":
        return None if left is None else energy_rate(left, eta) * HOUR
    if method == "right":
        return None if right is None else energy_rate(right, eta) * HOUR
    if method != "trapezoid":
        raise ValueError(method)
    if left is None or right is None:
        return None
    return (energy_rate(left, eta) + energy_rate(right, eta)) * HOUR / 2


def run(record, source, method, eta):
    """Anchor once at 00:00. Do not fill gaps, clip charges or reanchor."""
    if not record.comparable:
        raise ValueError(
            "Clock-change day. The repeated or missing slots need separate treatment."
        )
    if source not in POWER:
        raise ValueError(source)
    flows = getattr(record, source)
    observed = record.state
    if len(flows) != SLOTS or len(observed) != SLOTS or observed[0] is None:
        raise ValueError("Missing anchor or incomplete display axis")
    level = observed[0]
    chain = []
    for i in range(SLOTS - 1):
        step = increment(flows[i], flows[i + 1], method, eta)
        if step is None or observed[i + 1] is None:
            break
        level += step
        chain.append((level, observed[i + 1]))
    return chain


def rounded(x):
    return str(x.quantize(D("0.001")))


def metrics(day, source, method, eta):
    chain = run(day, source, method, eta)
    if not chain:
        raise ValueError(f"No complete transition on {day.day}")
    end = len(chain)
    gaps = [predicted - reported for predicted, reported in chain]
    return {
        "day": str(day.day),
        "power": source,
        "method": method,
        "one_way_efficiency": str(eta),
        "steps": end,
        "last_label": label(end),
        "reported_end_MWh": chain[-1][1],
        "integrated_end_MWh": rounded(chain[-1][0]),
        "signed_end_difference_MWh": rounded(gaps[-1]),
        "abs_end_difference_MWh": rounded(abs(gaps[-1])),
        "median_abs_difference_MWh": rounded(median(map(abs, gaps))),
        "largest_abs_difference_MWh": rounded(max(map(abs, gaps))),
        "negative_steps": sum(value < 0 for value, _ in chain),
    }


def models():
    return product(POWER, METHODS, EFFICIENCIES)


def summaries(rows):
    """Give all days the same weight. Summarise published three-decimal daily differences."""
    output = []
    for source, method, eta in models():
        series = [
            row
            for row in rows
            if (row["power"], row["method"], row["one_way_efficiency"])
            == (source, method, str(eta))
        ]
        if not series or len({row["day"] for row in series}) != len(series):
            raise ValueError("Empty scenario or duplicate date")
        by_end = [D(row["abs_end_difference_MWh"]) for row in series]
        worst = max(series, key=lambda row: D(row["abs_end_difference_MWh"]))
        output.append(
            {
                "power": source,
                "method": method,
                "one_way_efficiency": str(eta),
                "days": len(series),
                "steps": sum(int(row["steps"]) for row in series),
                "median_abs_end_difference_MWh": rounded(median(by_end)),
                "max_abs_end_difference_MWh": rounded(max(by_end)),
                "largest_end_gap_day": worst["day"],
                "median_daily_median_abs_difference_MWh": rounded(
                    median(D(row["median_abs_difference_MWh"]) for row in series)
                ),
                "days_with_negative_level": sum(
                    int(row["negative_steps"]) > 0 for row in series
                ),
            }
        )
    return output
