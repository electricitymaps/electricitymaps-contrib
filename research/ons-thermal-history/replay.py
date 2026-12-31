# SPDX-License-Identifier: AGPL-3.0-or-later
"""Recompute checked tables from local hourly results. No downloads or overwrites."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

os.environ.setdefault("POLARS_MAX_THREADS", "1")
import polars as pl
from polars.testing import assert_frame_equal

import verify
from aggregate import KEY, ZONES
from boundary_summary import SITES
from collect import REGION, TIME
from summarize import NET

HERE = Path(__file__).resolve().parent
c = pl.col


def check_pairs(d, probe):
    verify.require(
        d.height == d.select(pl.struct(KEY).n_unique()).item(),
        "Duplicate regional hour",
    )
    verify.require(
        not any(d.null_count().row(0)), "Unexpected null in regional observations"
    )
    timelist = d[TIME].unique().sort()
    expected = pl.datetime_range(
        timelist.min(), timelist.max(), interval="1h", time_unit="us", eager=True
    )
    verify.require(
        timelist.equals(expected) and len(d) == 4 * len(expected), "Missing hours"
    )
    verify.require(
        d[REGION].replace_strict(ZONES).equals(d["zone"]), "Subsystem mapping changed"
    )
    verify.require(
        d[TIME].dt.strftime("%Y-%m").equals(d["period"]), "Wrong native month"
    )
    verify.require(
        probe[TIME].equals(timelist),
        "Inconsistent clock labels in regional diagnostics",
    )
    for zone in SITES:
        region = d.filter(c(REGION) == zone).sort(TIME)
        verify.require(region[TIME].equals(timelist), "Missing regional clock label")
        verify.require(
            region["thermal_balance"].equals(probe["ref_" + zone]), "Balance differs"
        )
        gap = region.select(NET.alias("gap")).to_series()
        verify.require(
            (gap - probe["gap_" + zone]).abs().max() < 1e-7, "Residual differs"
        )
    for field, parts in [
        ("thermal", ["named", "industrial", "mixed", "other_fuel"]),
        ("named", ["gas", "coal", "oil", "biomass"]),
    ]:
        error = d.select((c(field) - pl.sum_horizontal(parts)).abs().max()).item()
        verify.require(error < 1e-6, "Bad fuel decomposition")


def replay(data):
    if not __debug__:
        raise RuntimeError("Run without -O")
    verify.run(data)
    series = ["hourly.parquet", "boundary-series.parquet"]
    if not all((data / f).is_file() for f in series):
        raise FileNotFoundError(
            "First build both hourly tables as described in README.md"
        )
    d, probe = (pl.read_parquet(data / f) for f in series)
    check_pairs(d, probe)
    with TemporaryDirectory(prefix="ons-offline-") as tmp:
        folder = Path(tmp)
        for f in series:
            (folder / f).symlink_to((data / f).resolve())
        for stage in ["summarize", "boundary_summary", "residuals"]:
            subprocess.run(
                [sys.executable, "-B", str(HERE / f"{stage}.py"), str(folder)],
                check=True,
                stdout=subprocess.DEVNULL,
            )
        files = sorted(folder.glob("*.csv"))
        verify.require(len(files) == 9, "Incomplete reconstruction")
        for path in files:
            original = pl.read_csv(data / path.name, infer_schema_length=None)
            reproduced = pl.read_csv(path, infer_schema_length=None)
            assert_frame_equal(
                original, reproduced, check_exact=False, rel_tol=0, abs_tol=1.1e-6
            )
            print("OK ", path.name, original.height, "rows")
        a, b = (json.loads((f / "summary.json").read_bytes()) for f in (folder, data))
        for x, y in zip(
            a["largest_monthly_wape"], b["largest_monthly_wape"], strict=True
        ):
            verify.close(
                str(x.pop("with_nuclear_wape_pct")), str(y.pop("with_nuclear_wape_pct"))
            )
        verify.require(a == b, "Summary mismatch")
        print("OK  hour labels, fuel decomposition, summary and regional diagnostics")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("folder", type=Path, nargs="?", default=HERE / "data")
    replay(p.parse_args().folder.resolve())
