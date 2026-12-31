# SPDX-License-Identifier: AGPL-3.0-or-later
"""Test whether a nonnegative unknown remainder can preserve an ONS hourly total."""

from __future__ import annotations

import argparse
import os
from pathlib import Path

os.environ.setdefault("POLARS_MAX_THREADS", "1")
import polars as pl

from collect import TIME
from summarize import B, N, T, pct

c = pl.col
THRESHOLDS = {"10kW": 0.01, "1MW": 1.0, "10MW": 10.0}
SCENARIOS = {
    "four": ["gas", "oil", "coal", "biomass"],
    "without_biomass": ["gas", "oil", "coal"],
}


def evaluate(hourly, label):
    known = pl.sum_horizontal(SCENARIOS[label])
    # A negative remainder would require changing the reference total, one or
    # more assigned modes, or both. Expose this sign before any rounding/clamp.
    remainder = B - N - known
    return hourly.with_columns(
        pl.lit(label).alias("scenario"),
        known.alias("classified_MW"),
        (T - known).alias("unclassified_plant_MW"),
        remainder.alias("remainder_MW"),
        (-remainder).clip(lower_bound=0).alias("excess_MW"),
    )


def reduce(frame, keys):
    excess = c("excess_MW")
    ref = B.sum()
    fields = [
        pl.len().alias("hours"),
        (c("required_missing") > 0).sum().alias("incomplete_input_hours"),
        c("classified_MW").sum().alias("classified_MWh"),
        pct(c("classified_MW").sum(), T.sum()).alias("classified_pct_observed"),
        ref.alias("thermal_balance_MWh"),
        N.sum().alias("nuclear_MWh"),
        c("unclassified_plant_MW").sum().alias("unclassified_plant_MWh"),
        c("remainder_MW").sum().alias("reference_remainder_MWh"),
        excess.sum().alias("excess_MWh"),
        excess.max().alias("peak_excess_MW"),
        pct(excess.sum(), ref).alias("excess_pct_reference"),
        *[
            (excess.round(9) > threshold).sum().alias("hours_over_" + key)
            for key, threshold in THRESHOLDS.items()
        ],
        ((excess.round(9) > 1.0) & (c("required_missing") == 0))
        .sum()
        .alias("hours_over_1MW_without_missing"),
    ]
    return frame.group_by(keys).agg(fields).sort(keys)


def calculate(hourly):
    if hourly.is_empty():
        raise ValueError("No hourly observations")
    for key in ["thermal", "thermal_balance", "nuclear", *SCENARIOS["four"]]:
        v = hourly[key]
        if v.null_count() or not v.is_finite().all() or v.min() < 0:
            raise ValueError("Invalid hourly subtotal for " + key)
    frames = []
    for name in SCENARIOS:
        frame = evaluate(hourly, name)
        if frame["unclassified_plant_MW"].min() < -1e-6:
            raise ValueError("Named fuels exceed the observed plant subtotal")
        frames.append(frame)
    full = pl.concat(frames)
    months = reduce(full, ["scenario", "period", "zone"])
    windows = []
    for name, test in [
        ("all", pl.lit(True)),
        ("through-2025-06", c("period") <= "2025-06"),
        ("2025-07", c("period") == "2025-07"),
        ("from-2025-08", c("period") >= "2025-08"),
        ("2026-12", c("period") == "2026-12"),
    ]:
        part = full.filter(test)
        if len(part) == 0:
            continue
        windows.append(
            reduce(
                part.with_columns(pl.lit(name).alias("window")),
                ["scenario", "window", "zone"],
            )
        )
        windows.append(
            reduce(
                part.with_columns(
                    pl.lit(name).alias("window"), pl.lit("BR").alias("zone")
                ),
                ["scenario", "window", "zone"],
            )
        )
    details = (
        full.filter((c("scenario") == "four") & (c("excess_MW").round(9) > 1))
        .sort(["zone", "excess_MW", TIME], descending=[False, True, False])
        .group_by("zone", maintain_order=True)
        .head(10)
        .select(
            TIME,
            "zone",
            "thermal_balance",
            "nuclear",
            *SCENARIOS["four"],
            "classified_MW",
            "remainder_MW",
            "excess_MW",
            "required_missing",
        )
    )
    return months, pl.concat(windows), details


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("folder", type=Path)
    folder = p.parse_args().folder
    monthly, windows, peaks = calculate(pl.read_parquet(folder / "hourly.parquet"))
    for title, df in [("months", monthly), ("windows", windows), ("examples", peaks)]:
        df.write_csv(
            folder / f"residual-{title}.csv",
            float_precision=8,
            datetime_format="%Y-%m-%d %H:%M",
        )
    for row in (
        windows.filter(c("zone") == "BR")
        .select(
            "window",
            "scenario",
            "hours",
            "hours_over_10kW",
            "hours_over_1MW",
            "hours_over_1MW_without_missing",
            "hours_over_10MW",
            "peak_excess_MW",
        )
        .rows()
    ):
        print(*row)


if __name__ == "__main__":
    main()
