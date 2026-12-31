# SPDX-License-Identifier: AGPL-3.0-or-later
"""Join ONS hourly plant records to the balance for the same subsystem and hour."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

os.environ.setdefault("POLARS_MAX_THREADS", "1")

import polars as pl

from catalog import url_for
from collect import CLASS, FUEL, PLANT, REGION, SUBSYSTEM, TIME, VALUE, digest

ZONES = {"N": "BR-N", "NE": "BR-NE", "S": "BR-S", "SE": "BR-CS"}
THERMAL = "TÉRMICA"
NUCLEAR = "NUCLEAR"
GROUP = "Pequenas Usinas (Tipo III)"
SIMPLE = {
    "gas": ["Gás"],
    "coal": ["Carvão"],
    "biomass": ["Biomassa"],
    "oil": ["Óleo Diesel", "Óleo Combustível", "Multi-Combustível Diesel/Óleo"],
}
UNRESOLVED = {
    "industrial": ["Resíduos Industriais"],
    "mixed": ["Outras Multi-Combustível"],
}
TECH = {"hydro": "HIDROELÉTRICA", "wind": "EOLIELÉTRICA", "solar": "FOTOVOLTAICA"}
KEY = [TIME, REGION]
THERMAL_KIND = pl.col(PLANT) == THERMAL
KNOWN = THERMAL_KIND & pl.col(FUEL).is_in(sum(SIMPLE.values(), []))
FORECAST = (pl.col(CLASS) == GROUP).fill_null(False)


def load(folder, kind, key):
    record = json.loads((folder / f"{kind}-{key}.json").read_bytes())
    path = folder / f"{kind}-{key}.parquet"
    if record["table_sha256"] != digest(path.read_bytes()) or record["url"] != url_for(
        kind, key
    ):
        raise ValueError(f"Unexpected inputs for {kind} {key}")
    frame = pl.read_parquet(path)
    if record["aggregated_rows"] != len(frame):
        raise ValueError("Unexpected record count")
    return record, frame


def measured(label, selector, column=VALUE):
    return pl.col(column).filter(selector).sum().alias(label)


def to_hourly(plants):
    names = {**SIMPLE, **UNRESOLVED}
    eligible = THERMAL_KIND | (pl.col(PLANT) == NUCLEAR)
    all_fuels = pl.col(FUEL).is_in(sum(names.values(), [])).fill_null(False)
    table = (
        plants.group_by(KEY)
        .agg(
            pl.col("records").sum().alias("records"),
            pl.col("missing").sum().alias("missing_records"),
            pl.col("negative").sum().alias("negative_records"),
            measured("thermal_records", THERMAL_KIND, "records"),
            measured("thermal_missing", THERMAL_KIND, "missing"),
            measured("required_missing", eligible, "missing"),
            measured("required_negative", eligible, "negative"),
            measured("thermal", THERMAL_KIND),
            measured("nuclear", pl.col(PLANT) == NUCLEAR),
            measured("forecast_group", THERMAL_KIND & FORECAST),
            measured("forecast_named", KNOWN & FORECAST),
            measured("named", KNOWN),
            *[
                measured(name, THERMAL_KIND & pl.col(FUEL).is_in(fuels))
                for name, fuels in names.items()
            ],
            measured("other_fuel", THERMAL_KIND & ~all_fuels),
            *[measured(name, pl.col(PLANT) == kind) for name, kind in TECH.items()],
            measured(
                "mmgd_solar",
                (pl.col(PLANT) == TECH["solar"])
                & (pl.col(CLASS) == "Pequenas Usinas (MMGD)"),
            ),
            measured(
                "unmapped_plant",
                ~pl.col(PLANT)
                .is_in([THERMAL, NUCLEAR, *TECH.values()])
                .fill_null(False),
            ),
        )
        .sort(KEY)
    )
    for expected, columns in [
        ("thermal", [*names, "other_fuel"]),
        ("named", list(SIMPLE)),
    ]:
        gap = table.select(
            (pl.col(expected) - pl.sum_horizontal(columns)).abs().max()
        ).item()
        if gap > 1e-6:
            raise ValueError(f"Fuel subtotal does not match {expected}")
    return table


def balance_frame(balance):
    real = balance.filter(pl.col(REGION).is_in(sorted(SUBSYSTEM)))
    assert "SIN" not in set(real[REGION])
    return real.select(
        *KEY,
        pl.col("val_gertermica").alias("thermal_balance"),
        pl.col("val_gerhidraulica").alias("hydro_balance"),
        pl.col("val_gereolica").alias("wind_balance"),
        pl.col("val_gersolar").alias("solar_balance"),
    )


def pair(plants, balance):
    hourly = to_hourly(plants)
    ref = balance_frame(balance)
    lo, hi = hourly[TIME].min(), hourly[TIME].max()
    same_month = ref.filter(pl.col(TIME).dt.strftime("%Y-%m") == lo.strftime("%Y-%m"))
    only_plants = hourly.join(same_month, on=KEY, how="anti")
    only_balance = same_month.join(hourly, on=KEY, how="anti")
    result = hourly.join(same_month, on=KEY, how="inner", validate="1:1").sort(KEY)
    assert len(result) + len(only_balance) == len(same_month)
    assert len(result) + len(only_plants) == len(hourly)
    count_hours = int((hi - lo).total_seconds() / 3600) + 1
    quality = {
        "plant_hours_available": len(hourly),
        "balance_hours_available": len(same_month),
        "hours_joined": len(result),
        "hours_plants_only": len(only_plants),
        "hours_balance_only": len(only_balance),
        "holes_in_plant_span": 4 * count_hours - len(hourly),
        "first": str(lo),
        "last": str(hi),
    }
    return result, quality


def by_fuel(plants, key):
    return (
        plants.group_by(REGION, PLANT, FUEL, CLASS)
        .agg(
            pl.col("records", "missing", "negative").sum(),
            pl.col(VALUE).sum().round(6).alias("observed_MWh"),
        )
        .with_columns(pl.lit(key).alias("period"))
        .sort([REGION, PLANT, FUEL, CLASS])
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--periods", nargs="+")
    args = parser.parse_args()
    if not __debug__:
        raise RuntimeError("Run without -O")
    periods = args.periods or [
        f"{y}-{m:02}" for y in range(2022, 2027) for m in range(1, 13)
    ]
    if periods != sorted(set(periods)):
        raise ValueError("Pass distinct months in ascending order")
    out = args.output
    out.mkdir(exist_ok=True, parents=True)
    year = None
    hourly = []
    groups = []
    inventory = []
    quality = []
    for month in periods:
        if month[:4] != year:
            year = month[:4]
            bmeta, b = load(args.folder, "balance", year)
            inventory.append(bmeta)
        meta, a = load(args.folder, "plants", month)
        inventory.append(meta)
        assert meta["records"] == int(a["records"].sum())
        table, coverage = pair(a, b)
        quality.append({"period": month, **coverage})
        groups.append(by_fuel(a, month))
        hourly.append(table)
    all_hours = pl.concat(hourly).with_columns(
        pl.col(REGION).replace_strict(ZONES).alias("zone"),
        pl.col(TIME).dt.strftime("%Y-%m").alias("period"),
    )
    assert all_hours.select(pl.struct(KEY).n_unique()).item() == len(all_hours)
    pl.concat(groups).write_csv(out / "by-fuel.csv")
    pl.DataFrame(quality).write_csv(out / "coverage.csv")
    # Avoid publishing absolute paths or processing-machine details.
    (out / "inputs.json").write_text(
        json.dumps(inventory, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    all_hours.write_parquet(out / "hourly.parquet", compression="zstd")
    print(len(periods), "months,", len(all_hours), "paired subsystem-hours")
    print(
        "sum of absolute nonclassified plant generation",
        all_hours["unmapped_plant"].abs().sum(),
    )
    print("unseen thermal labels", all_hours["other_fuel"].abs().sum())
    print(
        "missing",
        all_hours["missing_records"].sum(),
        "negative",
        all_hours["negative_records"].sum(),
    )
    print("named in forecast groups", all_hours["forecast_named"].sum())
    print(
        "positive nuclear observations outside SE",
        len(all_hours.filter((pl.col("nuclear") > 0) & (pl.col(REGION) != "SE"))),
    )


if __name__ == "__main__":
    main()
