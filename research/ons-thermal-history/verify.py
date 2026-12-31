# SPDX-License-Identifier: AGPL-3.0-or-later
"""Check the historical review with Python 3.11+ and no network requests."""

from __future__ import annotations

import argparse
import csv
import json
import re
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path

import csv_check
import fuel_check
from catalog import url_for

HERE = Path(__file__).resolve().parent
D = Decimal
NATIVE = {"N": "BR-N", "NE": "BR-NE", "SE": "BR-CS", "S": "BR-S"}
ZONES = frozenset(NATIVE.values())
FUELS = {
    **fuel_check.CROSSWALK,
    "Resíduos Industriais": "industrial",
    "Outras Multi-Combustível": "mixed",
}
MODES = ("gas", "coal", "biomass", "oil")
MEASURES = (*MODES, "mixed", "industrial", "nuclear")
TOL = D("0.0001")


def read_csv(folder, stem):
    with (folder / f"{stem}.csv").open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def index(rows, *keys):
    table = {tuple(row[k] for k in keys): row for row in rows}
    if len(table) != len(rows):
        raise ValueError(f"Duplicate key in {keys}")
    return table


def close(actual, expected, tol=TOL):
    if abs(D(actual) - D(expected)) > tol:
        raise ValueError(f"Inconsistent quantities {actual}, {expected}")


def require(test, detail):
    if not test:
        raise ValueError(detail)


def check_inventory(folder):
    catalog = json.loads((HERE / "catalog.json").read_bytes())
    raw = json.loads((folder / "inputs.json").read_bytes())
    receipts = index(raw, "kind", "key")
    keys = {(k, key) for k, r in catalog.items() for key in r["resources"]}
    require(set(receipts) == keys, "Missing or unexpected ONS resources")
    for (kind, key), item in receipts.items():
        stamp = catalog[kind]["resources"][key]
        require(
            item["url"] == url_for(kind, key) == stamp["url"],
            f"Source URL mismatch for {key}",
        )
        for k in ["sha256", "table_sha256"]:
            require(re.fullmatch("[0-9a-f]{64}", item[k]), f"Malformed {k} for {key}")
        require(item["records"] >= item["hours"] > 0, "Invalid source counts")
    qc = index(read_csv(folder, "coverage"), "period")
    require(
        {k[0] for k in qc} == set(catalog["plants"]["resources"]),
        "Inventory and months differ",
    )
    last = None
    for (period,), row in sorted(qc.items()):
        report = receipts["plants", period]
        start = datetime.fromisoformat(row["first"])
        end = datetime.fromisoformat(row["last"])
        require(
            start.strftime("%Y-%m") == period == end.strftime("%Y-%m"), "Month mismatch"
        )
        require(
            start == datetime.fromisoformat(report["start"])
            and end == datetime.fromisoformat(report["end"]),
            "Clock spans differ",
        )
        require(
            last is None or start == last + timedelta(hours=1),
            "Noncontiguous monthly files",
        )
        require(
            end - start == timedelta(hours=report["hours"] - 1), "Incomplete clock span"
        )
        for k in ("plant_hours_available", "balance_hours_available", "hours_joined"):
            require(int(row[k]) == 4 * report["hours"], "Incomplete join")
        for k in ("hours_plants_only", "hours_balance_only", "holes_in_plant_span"):
            require(int(row[k]) == 0, "Unpaired data in " + period)
        last = end
    return receipts


def check_fuels(folder, months, receipts):
    groups = defaultdict(Counter)
    for row in read_csv(folder, "by-fuel"):
        key = (row["period"], NATIVE[row["id_subsistema"]])
        values = groups[key]
        label = row["nom_tipousina"]
        count, missing, negative = (
            int(row[f]) for f in ("records", "missing", "negative")
        )
        require(
            count >= missing + negative and min(missing, negative) >= 0,
            "Invalid plant counts",
        )
        values["records"] += count
        values["missing_records"] += missing
        values["negative_records"] += negative
        if label not in {"TÉRMICA", "NUCLEAR"}:
            require(
                label in {"EOLIELÉTRICA", "FOTOVOLTAICA", "HIDROELÉTRICA"},
                "Unexpected plant label",
            )
            continue
        require(negative == 0, "Negative thermal or nuclear measurement")
        values["required_missing"] += missing
        generation = D(row["observed_MWh"])
        if label == "NUCLEAR":
            values["nuclear_MWh"] += generation
            continue
        fuel = FUELS[row["nom_tipocombustivel"]]
        values[fuel + "_MWh"] += generation
        values["thermal_records"] += count
        values["thermal_missing"] += missing
        if row["cod_modalidadeoperacao"] == "Pequenas Usinas (Tipo III)":
            values["forecast_group_MWh"] += generation
            require(fuel not in MODES, "Review fuels assigned to forecast groups")
    require(groups.keys() == months.keys(), "Differences in plant and balance keys")
    for (period, zone), row in months.items():
        sums = groups[period, zone]
        for name in (
            "records",
            "missing_records",
            "negative_records",
            "required_missing",
            "thermal_records",
            "thermal_missing",
        ):
            require(sums[name] == int(row[name]), f"Invalid {name} for {period} {zone}")
        for key in (*MEASURES, "forecast_group"):
            name = key + "_MWh"
            close(sums[name], row[name])
        subtotal = sum(D(row[m + "_MWh"]) for m in MODES)
        close(row["named_MWh"], subtotal)
        close(
            row["thermal_MWh"],
            subtotal + D(row["mixed_MWh"]) + D(row["industrial_MWh"]),
        )
        close(row["other_fuel_MWh"], 0)
        balance = D(row["thermal_balance_MWh"])
        close(
            row["balance_minus_observed_MWh"],
            balance - D(row["thermal_MWh"]) - D(row["nuclear_MWh"]),
        )
        close(
            row["with_nuclear_wape_pct"],
            100 * D(row["absolute_gap_MWh"]) / balance,
            D("0.000002"),
        )
        close(
            row["with_nuclear_bias_pct"],
            -100 * D(row["balance_minus_observed_MWh"]) / balance,
            D("0.000002"),
        )
        require(
            abs(D(row["with_nuclear_bias_pct"])) <= D(row["with_nuclear_wape_pct"]),
            "Absolute gap smaller than net discrepancy",
        )
        require(
            int(row["hours"]) == receipts["plants", period]["hours"],
            "Hours do not match plant series",
        )
    for (kind, k), source in receipts.items():
        if kind != "plants":
            continue
        total = sum(groups[k, z]["records"] for z in ZONES)
        require(total == source["records"], f"Missing records for {k}")


def check_residuals(folder, months):
    trials = index(read_csv(folder, "residual-months"), "period", "zone", "scenario")
    require(
        set(trials) == {(*k, s) for k in months for s in ("four", "without_biomass")},
        "Missing residuals",
    )
    checks = index(read_csv(folder, "boundary-months"), "period", "zone")
    require(
        set(checks) == {k for k in months if k[1] != "BR-NE"},
        "Missing regional diagnostics",
    )
    for key, ref in months.items():
        four = trials[(*key, "four")]
        no_biomass = trials[(*key, "without_biomass")]
        close(four["classified_MWh"], ref["named_MWh"])
        close(no_biomass["classified_MWh"], D(ref["named_MWh"]) - D(ref["biomass_MWh"]))
        close(four["excess_MWh"], ref["named_plus_nuclear_excess_MWh"])
        for trial in (four, no_biomass):
            close(
                trial["reference_remainder_MWh"],
                D(ref["thermal_balance_MWh"])
                - D(ref["nuclear_MWh"])
                - D(trial["classified_MWh"]),
            )
            require(
                int(ref["hours"])
                >= int(trial["hours_over_10kW"])
                >= int(trial["hours_over_1MW"])
                >= int(trial["hours_over_10MW"]),
                "Threshold counts inconsistent",
            )
            require(
                int(trial["hours_over_1MW_without_missing"])
                <= int(trial["hours_over_1MW"]),
                "Missingness counts inconsistent",
            )
        require(
            D(no_biomass["excess_MWh"]) <= D(four["excess_MWh"]),
            "Inconsistent biomass comparison",
        )
        if key not in checks:
            continue
        row = checks[key]
        counted = sum(
            int(row[k])
            for k in (
                "absent_hours",
                "incomplete_hours",
                "low_output_hours",
                "informative_hours",
            )
        )
        require(
            counted == int(ref["hours"]) == int(row["hours"]),
            "Wrong number of diagnostic hours",
        )
        close(row["all_base_wape_pct"], ref["with_nuclear_wape_pct"], D("0.000002"))
        relevant = int(row["informative_hours"])
        matches = int(row["matched_hours"])
        require(0 <= matches <= relevant, "Invalid match count")
        if relevant:
            close(row["match_pct"], 100 * D(matches) / relevant)
        else:
            require(
                row["match_pct"] == row["residual_wape_pct"] == "",
                "Missing investigation reported as a result",
            )
    for r in read_csv(folder, "residual-examples"):
        surplus = (
            sum(D(r[m]) for m in MODES) + D(r["nuclear"]) - D(r["thermal_balance"])
        )
        close(surplus, r["excess_MW"])
        close(-surplus, r["remainder_MW"])
    return trials


def check_csv_sources(folder):
    files = sorted(folder.glob("csv-*.json"))
    more = sorted(folder.glob("fuel-check-*.json"))
    expected = {"2022-02", "2023-06", "2024-03", "2025-06", "2025-07", "2026-12"}
    require(expected <= {p.stem[4:] for p in files}, "Missing CSV diagnostics")
    require(
        {"2024-02", "2026-11"} <= {p.stem[11:] for p in more}, "Missing overage checks"
    )
    total = 0
    for path in files + more:
        report = json.loads(path.read_bytes())
        require(path.stem.endswith(report["month"]), "Wrong month for CSV check")
        if path in files:
            csv_check.compare(report, folder)
        else:
            fuel_check.check(folder, report)
        total += report["plant_rows"]
    registers = json.loads((folder / "register-check.json").read_bytes())
    require(
        {r["id_ons"] for r in registers["cases"]} == {"RRUTNP", "SCTRO1"},
        "Missing example",
    )
    for r in registers["cases"]:
        source = json.loads((folder / f"fuel-check-{r['month']}.json").read_bytes())
        detail = next(
            t
            for t in source["summary"]
            if t["zone"] == r["zone"] and t["scenario"] == "four"
        )
        row = next(x for x in detail["positive_oil_rows"] if x["id_ons"] == r["id_ons"])
        close(row["MW"], str(r["source_plant_MW"]))
        require(detail["peak_time"] == r["time"], "Peak times disagree")
        require(
            len(r["positive_readings"]) == r["positive_hours"],
            "Wrong plant observation count",
        )
        close(
            str(r["observation_to_nominal_ratio"]),
            D(row["MW"]) / D(str(r["recorded_nominal_MW"])),
        )
    return total


def run(folder):
    receipts = check_inventory(folder)
    months = index(read_csv(folder, "months"), "period", "zone")
    require(
        set(months)
        == {(m, z) for kind, m in receipts if kind == "plants" for z in ZONES},
        "Incomplete monthly summaries",
    )
    check_fuels(folder, months, receipts)
    trials = check_residuals(folder, months)
    csv_rows = check_csv_sources(folder)
    summary = json.loads((folder / "summary.json").read_bytes())
    for key, field in [
        ("raw_plant_rows", "records"),
        ("missing_plant_values", "missing_records"),
        ("negative_plant_values", "negative_records"),
        ("subsystem_hours", "hours"),
    ]:
        require(
            sum(int(r[field]) for r in months.values()) == summary[key],
            "Invalid total for " + key,
        )
    national = index(read_csv(folder, "windows"), "window", "zone")["all", "BR"]
    for field in [
        "thermal_balance_MWh",
        "absolute_gap_MWh",
        "nuclear_MWh",
        "thermal_MWh",
        "named_MWh",
        "forecast_group_MWh",
    ]:
        close(sum(D(r[field]) for r in months.values()), national[field], D("0.0002"))
    over = sum(
        int(r["hours_over_1MW"]) for r in trials.values() if r["scenario"] == "four"
    )
    print(
        f"OK  {len(receipts)} source files, {len(months)} regional months, {summary['subsystem_hours']:,} regional hours"
    )
    print(
        f"OK  {summary['raw_plant_rows']:,} plant records, {csv_rows:,} rows in the eight CSV checks"
    )
    print(
        f"OK  {over:,} regional hours with four fuels plus nuclear over balance by more than 1 MW"
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("folder", nargs="?", type=Path, default=HERE / "data")
    run(p.parse_args().folder)
