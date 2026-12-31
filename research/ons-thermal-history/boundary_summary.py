# SPDX-License-Identifier: AGPL-3.0-or-later
"""Describe two time-varying residuals without altering official ONS observations."""

from __future__ import annotations

import argparse
import os
from pathlib import Path

os.environ.setdefault("POLARS_MAX_THREADS", "1")
import polars as pl

from aggregate import ZONES
from collect import TIME
from summarize import pct

CUTOFF = 0.01  # Diagnostic tolerance in MW. It is not an ONS quality threshold.
SITES = {"N": ("rr", -1), "S": ("iv_se", 1), "SE": ("iv_se", -1)}
c = pl.col


def describe(probe, zone, window):
    site, sign = SITES[zone]
    reading = c(site + "_mw")
    records = c(site + "_records")
    missing = c(site + "_missing")
    reference = c("ref_" + zone)
    before = c("gap_" + zone)
    after = before + reading * sign
    # Exclude missing records or negligible production when assessing agreement.
    observed = (records > 0) & (missing == 0)
    relevant = observed & (reading > CUTOFF)
    # Round to 0.001 W before a strict comparison.
    # This keeps binary floating point noise from deciding equality at 0.01 MW.
    close = after.abs().round(9) < CUTOFF
    base = before.abs().filter(relevant)
    residual = after.abs().filter(relevant)
    ref = reference.filter(relevant)
    return (
        probe.group_by(window)
        .agg(
            pl.lit(ZONES[zone]).alias("zone"),
            pl.lit(site).alias("series"),
            pl.lit(sign).alias("direction"),
            pl.len().alias("hours"),
            (records == 0).sum().alias("absent_hours"),
            (missing > 0).sum().alias("incomplete_hours"),
            (observed & ~relevant).sum().alias("low_output_hours"),
            relevant.sum().alias("informative_hours"),
            (relevant & close).sum().alias("matched_hours"),
            pct((relevant & close).sum(), relevant.sum()).alias("match_pct"),
            reading.filter(relevant).sum().alias("probe_MWh"),
            ref.sum().alias("reference_MWh"),
            pct(base.sum(), ref.sum()).alias("base_wape_pct"),
            pct(residual.sum(), ref.sum()).alias("residual_wape_pct"),
            base.mean().alias("base_mae_MW"),
            residual.mean().alias("residual_mae_MW"),
            residual.max().alias("residual_max_abs_MW"),
            # Additional all-hour diagnostics let the Decimal audit verify that
            # the same subtotal (no contribution for gaps) was subtracted.
            pct(before.abs().sum(), reference.sum()).alias("all_base_wape_pct"),
            pct(after.abs().sum(), reference.sum()).alias("all_residual_wape_pct"),
            after.abs().max().alias("all_residual_max_abs_MW"),
            close.sum().alias("all_residual_under_10kW"),
        )
        .sort(window)
    )


def for_window(probe, name):
    return pl.concat([describe(probe, zone, name) for zone in SITES]).sort(
        [name, "zone"]
    )


def calculate(probe):
    if probe.is_empty() or probe[TIME].n_unique() != len(probe):
        raise ValueError("Missing or duplicate timestamps")
    for zone, (prefix, _) in SITES.items():
        for key in ["ref_" + zone, "gap_" + zone, prefix + "_mw"]:
            if probe[key].null_count() or not probe[key].is_finite().all():
                raise ValueError("Invalid values in " + key)
        n_rows = probe[prefix + "_records"]
        misses = probe[prefix + "_missing"]
        if n_rows.null_count() or misses.null_count() or (n_rows < misses).any():
            raise ValueError("Inconsistent record counts for " + prefix)
    monthly = probe.with_columns(c(TIME).dt.strftime("%Y-%m").alias("period"))
    months = for_window(monthly, "period")
    groups = {
        "all": pl.lit(True),
        "through-2025-06": c("period") <= "2025-06",
        "2025-07": c("period") == "2025-07",
        "from-2025-08": c("period") >= "2025-08",
        "2023-06--2024-12": c("period").is_between(
            pl.lit("2023-06"), pl.lit("2024-12")
        ),
    }
    result = []
    for name, mask in groups.items():
        subset = monthly.filter(mask)
        if len(subset):
            result.append(
                for_window(subset.with_columns(pl.lit(name).alias("window")), "window")
            )
    windows = pl.concat(result)
    for table in (months, windows):
        if table.filter(
            c("hours")
            != pl.sum_horizontal(
                "absent_hours",
                "incomplete_hours",
                "low_output_hours",
                "informative_hours",
            )
        ).height:
            raise ValueError("Inconsistent hour counts")
        if table.filter(c("matched_hours") > c("informative_hours")).height:
            raise ValueError("Inconsistent agreement counts")
    return months, windows


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("folder", type=Path)
    d = p.parse_args().folder
    months, windows = calculate(pl.read_parquet(d / "boundary-series.parquet"))
    months.write_csv(d / "boundary-months.csv", float_precision=9)
    windows.write_csv(d / "boundary-windows.csv", float_precision=9)
    cols = [
        "zone",
        "matched_hours",
        "informative_hours",
        "base_wape_pct",
        "residual_wape_pct",
    ]
    for row in windows.select("window", *cols).rows():
        print(*[round(x, 6) if isinstance(x, float) else x for x in row])


if __name__ == "__main__":
    main()
