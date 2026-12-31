# SPDX-License-Identifier: AGPL-3.0-or-later
"""Independent CSV and Decimal replay for a selected month of ONS observations."""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
from collections import Counter, defaultdict
from decimal import Decimal
from pathlib import Path
from urllib.request import urlopen

D = Decimal
ZERO = D(0)
ROOT = "https://ons-aws-prod-opendata.s3.amazonaws.com/dataset/"
KEYS = {"N", "S", "NE", "SE"}


def reader(url, receipt):
    with urlopen(url, timeout=120) as f:
        if f.status != 200:
            raise ValueError(f"Expected a complete CSV, received HTTP {f.status}")
        data = f.read(100_000_001)
    if len(data) > 100_000_000:
        raise ValueError("Unexpected CSV size")
    try:
        data[:200000].decode("utf-8-sig")
        codec = "utf-8-sig"
    except UnicodeDecodeError as exc:
        codec = "utf-8-sig" if exc.reason == "unexpected end of data" else "latin-1"
    receipt.append(
        {
            "url": url,
            "bytes": len(data),
            "encoding": codec,
            "sha256": hashlib.sha256(data).hexdigest(),
        }
    )
    with io.TextIOWrapper(io.BytesIO(data), encoding=codec, newline="") as stream:
        yield from csv.DictReader(stream, delimiter=";")


def read_month(month):
    if not (
        len(month) == 7
        and month[4] == "-"
        and month[:4].isdigit()
        and month[-2:].isdigit()
    ):
        raise ValueError("Expected YYYY-MM")
    year = month[:4]
    sources = []
    balance_url = (
        ROOT + f"balanco_energia_subsistema_ho/BALANCO_ENERGIA_SUBSISTEMA_{year}.csv"
    )
    plant_url = (
        ROOT + f"geracao_usina_2_ho/GERACAO_USINA-2_{month.replace('-', '_')}.csv"
    )
    hourly = {}
    for row in reader(balance_url, sources):
        area = row["id_subsistema"].strip()
        ts = row["din_instante"].strip()
        if area not in KEYS or not ts.startswith(month):
            continue
        key = (ts, area)
        if key in hourly:
            raise ValueError("Duplicate subsystem hour")
        hourly[key] = defaultdict(Decimal, balance=D(row["val_gertermica"]))
    names = Counter()
    count = 0
    for row in reader(plant_url, sources):
        count += 1
        area = row["id_subsistema"].strip()
        ts = row["din_instante"].strip()
        key = (ts, area)
        values = hourly[key]
        name = row["nom_tipousina"].strip()
        x = row["val_geracao"].strip()
        names[name] += 1
        values["records"] += 1
        if not x:
            values["missing"] += 1
            continue
        val = D(x)
        if not val.is_finite():
            raise ValueError("Invalid measurement")
        if name == "NUCLEAR":
            values["nuclear"] += val
        if name != "TÉRMICA":
            continue
        values["thermal"] += val
        if row["id_estado"].strip() == "RR" and area == "N":
            values["rr"] += val
        if row["id_ons"].strip() == "CJU_MSIVI2" and area == "SE":
            values["iv"] += val
    if not names["TÉRMICA"] or not names["NUCLEAR"]:
        raise ValueError(names)
    records = []
    for area in sorted(KEYS):
        sel = [pair for pair in sorted(hourly) if pair[1] == area]
        if any(hourly[key]["records"] == 0 for key in sel):
            raise ValueError("Incomplete join")

        def error(t, area=area):
            value = hourly[t, area]
            return value["thermal"] + value["nuclear"] - value["balance"]

        base = [error(t) for t, _ in sel]
        residual = []
        for t, _ in sel:
            gap = error(t)
            if area == "N":
                gap -= hourly[t, "N"]["rr"]
            elif area == "S":
                gap += hourly[t, "SE"]["iv"]
            elif area == "SE":
                gap -= hourly[t, "SE"]["iv"]
            residual.append(gap)
        energy = sum(hourly[key]["balance"] for key in sel)
        absolute = sum(map(abs, base))
        records.append(
            {
                "area": area,
                "hours": len(sel),
                "missing": int(sum(hourly[k]["missing"] for k in sel)),
                "balance_MWh": str(energy),
                "absolute_gap_MWh": str(absolute),
                "with_nuclear_wape_pct": str(100 * absolute / energy),
                "counterfactual_wape_pct": str(100 * sum(map(abs, residual)) / energy),
                "counterfactual_max_abs_MW": str(max(map(abs, residual))),
                "counterfactual_under_10kW": sum(abs(x) < D(".01") for x in residual),
            }
        )
    return {"month": month, "sources": sources, "plant_rows": count, "by_area": records}


def compare(report, data):
    zones = {"N": "BR-N", "NE": "BR-NE", "S": "BR-S", "SE": "BR-CS"}
    with (data / "months.csv").open(newline="", encoding="utf-8") as handle:
        by_zone = {
            row["zone"]: row
            for row in csv.DictReader(handle)
            if row["period"] == report["month"]
        }
    with (data / "boundary-months.csv").open(newline="", encoding="utf-8") as handle:
        diagnostic = {
            row["zone"]: row
            for row in csv.DictReader(handle)
            if row["period"] == report["month"]
        }
    if len(report["by_area"]) != 4 or {r["area"] for r in report["by_area"]} != KEYS:
        raise ValueError("Expected all four subsystems")
    if set(by_zone) != set(zones.values()) or set(diagnostic) != set(zones.values()) - {
        "BR-NE"
    }:
        raise ValueError("Incomplete monthly table")
    if sum(int(r["records"]) for r in by_zone.values()) != report["plant_rows"]:
        raise ValueError("Plant row counts differ between CSV and Parquet")
    for area in report["by_area"]:
        zone = zones[area["area"]]
        parq = by_zone[zone]
        if area["hours"] != int(parq["hours"]) or area["missing"] != int(
            parq["missing_records"]
        ):
            raise ValueError(f"Hour or missing counts differ for {zone}")
        for ck, pk in [
            ("balance_MWh", "thermal_balance_MWh"),
            ("absolute_gap_MWh", "absolute_gap_MWh"),
            ("with_nuclear_wape_pct", "with_nuclear_wape_pct"),
        ]:
            diff = abs(D(area[ck]) - D(parq[pk]))
            if diff > (D("0.00001") if ck.endswith("pct") else D("0.01")):
                raise ValueError(f"{zone} {ck} differs by {diff}")
        if zone == "BR-NE":
            continue
        trial = diagnostic[zone]
        for ck, pk in [
            ("counterfactual_wape_pct", "all_residual_wape_pct"),
            ("counterfactual_max_abs_MW", "all_residual_max_abs_MW"),
        ]:
            diff = abs(D(area[ck]) - D(trial[pk]))
            if diff > D("0.00001"):
                raise ValueError(f"{zone} {ck} differs by {diff}")
        if area["counterfactual_under_10kW"] != int(trial["all_residual_under_10kW"]):
            raise ValueError(f"Threshold agreement differs for {zone}")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("folder", type=Path)
    p.add_argument("periods", nargs="+")
    p.add_argument(
        "--offline",
        action="store_true",
        help="Verify existing Decimal reports against the packaged summaries",
    )
    args = p.parse_args()
    for m in args.periods:
        path = args.folder / f"csv-{m}.json"
        if args.offline:
            report = json.loads(path.read_text(encoding="utf-8"))
        else:
            report = read_month(m)
        if report["month"] != m:
            raise ValueError("Unexpected month")
        compare(report, args.folder)
        if not args.offline:
            with path.open("x", encoding="utf-8") as f:
                json.dump(report, f, indent=2)
                f.write("\n")
        print(m, report["plant_rows"], "CSV rows verified")
        for zone in report["by_area"]:
            print(
                zone["area"],
                zone["hours"],
                zone["counterfactual_under_10kW"],
                zone["counterfactual_max_abs_MW"],
            )


if __name__ == "__main__":
    main()
