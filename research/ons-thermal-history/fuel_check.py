# SPDX-License-Identifier: AGPL-3.0-or-later
"""Trace peak fuel overages to separate official CSV data using decimal arithmetic."""

from __future__ import annotations

import argparse
import csv
import json
from collections import defaultdict
from decimal import Decimal
from pathlib import Path

from csv_check import KEYS, ROOT, reader

D = Decimal
ZONES = {"N": "BR-N", "S": "BR-S", "NE": "BR-NE", "SE": "BR-CS"}
CROSSWALK = {
    "Gás": "gas",
    "Carvão": "coal",
    "Biomassa": "biomass",
    "Óleo Diesel": "oil",
    "Óleo Combustível": "oil",
    "Multi-Combustível Diesel/Óleo": "oil",
}
MODES = ("gas", "coal", "oil", "biomass")


def run(month):
    if not (len(month) == 7 and month[4] == "-" and month.replace("-", "").isdigit()):
        raise ValueError("Expected YYYY-MM")
    header = []
    reference = (
        ROOT
        + f"balanco_energia_subsistema_ho/BALANCO_ENERGIA_SUBSISTEMA_{month[:4]}.csv"
    )
    plants = ROOT + f"geracao_usina_2_ho/GERACAO_USINA-2_{month.replace('-', '_')}.csv"
    values = {}
    liquids = defaultdict(list)
    for row in reader(reference, header):
        area = row["id_subsistema"].strip()
        ts = row["din_instante"].strip()
        if area not in KEYS or not ts.startswith(month):
            continue
        key = (area, ts)
        if key in values:
            raise ValueError("Duplicate regional balance row")
        values[key] = defaultdict(D, balance=D(row["val_gertermica"]))
    rows = 0
    for row in reader(plants, header):
        rows += 1
        key = row["id_subsistema"].strip(), row["din_instante"].strip()
        r = values[key]
        r["rows"] += 1
        label = row["nom_tipousina"].strip()
        if label not in {"NUCLEAR", "TÉRMICA"}:
            continue
        raw = row["val_geracao"].strip()
        if not raw:
            r["required_missing"] += 1
            continue
        measurement = D(raw)
        if not measurement.is_finite() or measurement < 0:
            raise ValueError("Check the fuel readings")
        fuel = row["nom_tipocombustivel"].strip()
        category = "nuclear" if label == "NUCLEAR" else CROSSWALK.get(fuel, "other")
        r[category] += measurement
        if category == "oil" and measurement:
            liquids[key].append(
                {
                    "id_ons": row["id_ons"].strip(),
                    "nom_usina": row["nom_usina"].strip(),
                    "id_estado": row["id_estado"].strip(),
                    "fuel": fuel,
                    "MW": str(measurement),
                }
            )
    if not values or any(not r["rows"] for r in values.values()):
        raise ValueError("Missing joined plant rows")
    summary = []
    for area in sorted(KEYS):
        selected = {key: r for key, r in values.items() if key[0] == area}
        for name, modes in (("four", MODES), ("without_biomass", MODES[:3])):
            known = {key: sum(r[m] for m in modes) for key, r in selected.items()}
            over = {
                key: max(D(0), known[key] + r["nuclear"] - r["balance"])
                for key, r in selected.items()
            }
            peak = max(over, key=over.get)
            reported = {
                "zone": ZONES[area],
                "scenario": name,
                "hours": len(selected),
                "incomplete_input_hours": sum(
                    r["required_missing"] > 0 for r in selected.values()
                ),
                "classified_MWh": str(sum(known.values())),
                "excess_MWh": str(sum(over.values())),
                "peak_excess_MW": str(over[peak]),
                "hours_over_10kW": sum(x > D("0.01") for x in over.values()),
                "hours_over_1MW": sum(x > 1 for x in over.values()),
                "hours_over_10MW": sum(x > 10 for x in over.values()),
                "hours_over_1MW_without_missing": sum(
                    x > 1 and not selected[k]["required_missing"]
                    for k, x in over.items()
                ),
            }
            if over[peak] > 1 and name == "four":
                reported.update(
                    peak_time=peak[1],
                    peak_MW={
                        k: str(selected[peak][k])
                        for k in ["balance", "nuclear", *MODES]
                    },
                    positive_oil_rows=liquids[peak],
                )
            summary.append(reported)
    return {"month": month, "sources": header, "plant_rows": rows, "summary": summary}


def check(data, result):
    m = result["month"]
    with (data / "residual-months.csv").open(newline="", encoding="utf-8") as f:
        table = {
            (r["zone"], r["scenario"]): r for r in csv.DictReader(f) if r["period"] == m
        }
    summary = result["summary"]
    if (
        len(table) != 8
        or len(summary) != 8
        or set(table) != {(r["zone"], r["scenario"]) for r in summary}
    ):
        raise ValueError("Missing an area or scenario")
    with (data / "months.csv").open(newline="", encoding="utf-8") as f:
        total = sum(int(r["records"]) for r in csv.DictReader(f) if r["period"] == m)
    if total != result["plant_rows"]:
        raise ValueError("Different counts of plant records")
    for row in summary:
        saved = table[row["zone"], row["scenario"]]
        for key, value in row.items():
            if key not in saved or key in {"zone", "scenario"}:
                continue
            tolerance = D("0.00001") if key.endswith(("MW", "MWh")) else D(0)
            if abs(D(value) - D(saved[key])) > tolerance:
                raise ValueError((m, row["zone"], key, value, saved[key]))
        if "peak_time" in row:
            peak = row["peak_MW"]
            oil = sum((D(r["MW"]) for r in row["positive_oil_rows"]), D(0))
            excess = (
                sum(D(peak[k]) for k in MODES) + D(peak["nuclear"]) - D(peak["balance"])
            )
            if oil != D(peak["oil"]) or excess != D(row["peak_excess_MW"]):
                raise ValueError("Inconsistent peak-hour decomposition")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("folder", type=Path)
    p.add_argument("months", nargs="+")
    p.add_argument("--offline", action="store_true")
    args = p.parse_args()
    for m in args.months:
        dest = args.folder / f"fuel-check-{m}.json"
        report = json.loads(dest.read_bytes()) if args.offline else run(m)
        if report["month"] != m:
            raise ValueError("Mismatching date")
        check(args.folder, report)
        if not args.offline:
            with dest.open("x", encoding="utf-8") as f:
                json.dump(report, f, ensure_ascii=False, indent=2)
                f.write("\n")
        print(m, report["plant_rows"], "CSV rows matched", flush=True)
        for row in report["summary"]:
            if "peak_time" in row:
                print(
                    row["zone"],
                    row["peak_time"],
                    row["peak_excess_MW"],
                    "MW",
                    flush=True,
                )


if __name__ == "__main__":
    main()
