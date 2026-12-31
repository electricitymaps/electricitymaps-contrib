# SPDX-License-Identifier: AGPL-3.0-or-later
"""Decompose observed fuel subtotals and compare native hourly ONS balances."""

from __future__ import annotations

import argparse
import json
import os
from datetime import datetime
from pathlib import Path

os.environ.setdefault("POLARS_MAX_THREADS", "1")
import polars as pl

from aggregate import SIMPLE, TECH, UNRESOLVED
from collect import REGION, TIME

c = pl.col
T = c("thermal")
N = c("nuclear")
B = c("thermal_balance")
NET = T + N - B


def pct(num, den):
    return pl.when(den > 0).then(100 * num / den).otherwise(None)


def measures():
    names = [
        "thermal",
        "nuclear",
        "thermal_balance",
        "named",
        "forecast_group",
        "forecast_named",
        *SIMPLE,
        *UNRESOLVED,
        "other_fuel",
    ]
    fields = [
        pl.len().alias("hours"),
        c(TIME).min().alias("first"),
        c(TIME).max().alias("last"),
        *[c(f).sum().alias(f + "_MWh") for f in names],
        c(
            "records",
            "missing_records",
            "negative_records",
            "thermal_records",
            "thermal_missing",
            "required_missing",
            "required_negative",
        )
        .cast(pl.Int64)
        .sum(),
        (c("required_missing") > 0).sum().alias("hours_with_input_missing"),
        (B.is_null()).sum().alias("missing_balance_hours"),
        (B - T - N).sum().alias("balance_minus_observed_MWh"),
        NET.abs().sum().alias("absolute_gap_MWh"),
        pct((T - B).abs().sum(), B.sum()).alias("thermal_only_wape_pct"),
        pct(NET.abs().sum(), B.sum()).alias("with_nuclear_wape_pct"),
        pct(NET.sum(), B.sum()).alias("with_nuclear_bias_pct"),
        NET.abs().quantile(0.95, interpolation="nearest").alias("p95_abs_gap_MW"),
        NET.abs().max().alias("max_abs_gap_MW"),
        (NET.abs() > 1).sum().alias("hours_gap_over_1MW"),
        (NET.abs() > 10).sum().alias("hours_gap_over_10MW"),
        ((NET.abs() <= 0.005 * B) & (B > 0)).sum().alias("hours_within_half_pct"),
        (B > 0).sum().alias("hours_positive_balance"),
        (c("named") + N - B > 0.001)
        .sum()
        .alias("hours_named_plus_nuclear_over_balance"),
        (c("named") + N - B)
        .clip(lower_bound=0)
        .sum()
        .alias("named_plus_nuclear_excess_MWh"),
        pct(c("named").sum(), T.sum()).alias("named_pct_observed"),
        pct(c("forecast_group").sum(), T.sum()).alias("small_group_pct_observed"),
        *[
            pct(c(f).sum(), T.sum()).alias(f + "_pct_observed")
            for f in [*SIMPLE, *UNRESOLVED]
        ],
    ]
    for key in TECH:
        ref = c(key + "_balance")
        fields += [
            c(key).sum().alias(key + "_MWh"),
            ref.sum().alias(key + "_balance_MWh"),
            pct((c(key) - ref).abs().sum(), ref.sum()).alias(key + "_wape_pct"),
            (c(key) - ref).abs().sum().alias(key + "_absolute_gap_MWh"),
        ]
    return fields


def aggregate(df, keys):
    assert df["thermal_balance"].null_count() == 0
    assert df["thermal_balance"].min() >= 0
    assert df["thermal_records"].min() > 0
    assert df["required_negative"].sum() == 0
    return df.group_by(keys).agg(measures()).sort(keys)


def periods(d):
    for label, lo, hi in [
        ("all", datetime(2022, 1, 1), datetime(2027, 1, 1)),
        ("complete-years", datetime(2022, 1, 1), datetime(2026, 1, 1)),
        ("2026-12-days-01-20", datetime(2026, 12, 1), datetime(2026, 12, 21)),
        ("2026-12-days-01-21", datetime(2026, 12, 1), datetime(2026, 12, 22)),
    ]:
        chunk = d.filter((c(TIME) >= lo) & (c(TIME) < hi))
        if chunk.is_empty():
            continue
        yield aggregate(
            chunk.with_columns(pl.lit(label).alias("window")), ["window", "zone"]
        )
        yield aggregate(
            chunk.with_columns(
                pl.lit(label).alias("window"), pl.lit("BR").alias("zone")
            ),
            ["window", "zone"],
        )


def write_table(df, target):
    df.write_csv(target, datetime_format="%Y-%m-%d %H:%M", float_precision=6)


def summary(d, out):
    monthly = aggregate(d, ["period", "zone"])
    yearly = aggregate(
        d.with_columns(c(TIME).dt.year().alias("year")), ["year", "zone"]
    )
    windows = pl.concat(list(periods(d)))
    for name, table in [("months", monthly), ("years", yearly), ("windows", windows)]:
        write_table(table, out / (name + ".csv"))
    by_abs = d.with_columns(
        NET.alias("observed_minus_balance_MW"), NET.abs().alias("abs_gap_MW")
    )
    largest = (
        by_abs.sort(["abs_gap_MW", TIME, "zone"], descending=[True, False, False])
        .group_by("zone", maintain_order=True)
        .head(10)
    )
    cols = [
        TIME,
        "zone",
        "thermal_balance",
        "thermal",
        "nuclear",
        "observed_minus_balance_MW",
        "required_missing",
        "forecast_group",
        "named",
    ]
    write_table(
        largest.select(cols).sort(["zone", "observed_minus_balance_MW", TIME]),
        out / "large-gaps.csv",
    )
    assert monthly["hours"].sum() == yearly["hours"].sum() == len(d)
    assert abs(monthly["thermal_MWh"].sum() - yearly["thermal_MWh"].sum()) < 1e-5
    assert d["unmapped_plant"].abs().sum() == d["other_fuel"].abs().sum() == 0
    assert d.filter(c(REGION) != "SE")["nuclear"].abs().sum() == 0
    assert d["forecast_named"].abs().sum() == 0
    output = {
        "from": str(d[TIME].min()),
        "through": str(d[TIME].max()),
        "subsystem_hours": len(d),
        "clock_labels": d[TIME].n_unique(),
        "raw_plant_rows": int(d["records"].sum()),
        "missing_plant_values": int(d["missing_records"].sum()),
        "negative_plant_values": int(d["negative_records"].sum()),
        "months": d["period"].n_unique(),
        "months_by_subsystem": len(monthly),
        "months_over_half_pct_wape": len(
            monthly.filter(c("with_nuclear_wape_pct") > 0.5)
        ),
        "months_over_five_pct_wape": len(
            monthly.filter(c("with_nuclear_wape_pct") > 5)
        ),
        "largest_monthly_wape": monthly.sort("with_nuclear_wape_pct", descending=True)
        .select("period", "zone", "with_nuclear_wape_pct")
        .head(4)
        .to_dicts(),
    }
    (out / "summary.json").write_text(json.dumps(output, indent=2) + "\n")
    small = windows.filter(
        c("window").is_in(["all", "2026-12-days-01-20", "2026-12-days-01-21"])
    )
    for row in small.select(
        "window",
        "zone",
        "thermal_only_wape_pct",
        "with_nuclear_wape_pct",
        "with_nuclear_bias_pct",
        "named_pct_observed",
        "small_group_pct_observed",
    ).rows():
        print(*[round(v, 3) if isinstance(v, float) else v for v in row])


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("folder", type=Path)
    args = p.parse_args()
    if not __debug__:
        raise RuntimeError("Run without -O")
    summary(pl.read_parquet(args.folder / "hourly.parquet"), args.folder)
