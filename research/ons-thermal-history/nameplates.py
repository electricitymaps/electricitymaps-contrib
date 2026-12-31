# SPDX-License-Identifier: AGPL-3.0-or-later
"""Cross-check the two largest observed overages against public ONS registers."""

from __future__ import annotations

import argparse
import io
import json
import os
from datetime import datetime
from pathlib import Path
from urllib.request import urlopen

os.environ.setdefault("POLARS_MAX_THREADS", "1")

import polars as pl

from catalog import BASE, BUCKET, metadata
from collect import TIME, VALUE, clean, digest, get_resource

CANDIDATES = [
    ("2024-02", "BR-N", "RRUTNP", "capacidade-geracao"),
    ("2026-11", "BR-S", "SCTRO1", "modalidade-usina"),
]
TABLES = {
    "capacidade-geracao": "capacidade-geracao/CAPACIDADE_GERACAO.parquet",
    "modalidade-usina": "modalidade_usina/MODALIDADE_USINA.parquet",
}
c = pl.col


def register(package, cache):
    path = cache / (package + ".json") if cache else None
    meta = metadata(package, path if path and path.is_file() else None)
    url = BUCKET + TABLES[package]
    entry = next(x for x in meta["resources"] if x["url"] == url)
    pdf = next(x["url"] for x in meta["resources"] if x["format"].upper() == "PDF")
    saved = cache / url.split("/")[-1] if cache else None
    if saved and saved.is_file():
        raw = saved.read_bytes()
    else:
        with urlopen(url, timeout=50) as response:
            raw = response.read(5_000_001)
    if (
        raw[:4] != b"PAR1"
        or raw[-4:] != b"PAR1"
        or len(raw) != entry["size"]
        or len(raw) > 5_000_000
    ):
        raise ValueError("Recheck the register resource")
    fields = [
        "name",
        "title",
        "author",
        "license_title",
        "license_url",
        "metadata_modified",
    ]
    return pl.read_parquet(io.BytesIO(raw)), {
        **{k: meta[k] for k in fields},
        "homepage": f"{BASE}/dataset/{package}",
        "dictionary": pdf,
        "url": url,
        "sha256": digest(raw),
        "bytes": len(raw),
    }


def source_peak(folder, month, zone, probe, cache):
    check = json.loads((folder / f"fuel-check-{month}.json").read_bytes())
    peak = next(
        r for r in check["summary"] if r["scenario"] == "four" and r["zone"] == zone
    )
    row = next(r for r in peak["positive_oil_rows"] if r["id_ons"] == probe)
    index = json.loads((folder / "inputs.json").read_bytes())
    entry = next(e for e in index if e["kind"] == "plants" and e["key"] == month)
    raw = get_resource("plants", month, entry, cache)
    if digest(raw) != entry["sha256"]:
        raise ValueError(f"Source changed for {month}")
    data = clean(pl.read_parquet(io.BytesIO(raw)))
    plant = (
        data.filter(c("id_ons").str.strip_chars() == probe)
        .with_columns(c(VALUE).cast(pl.Float64), c("ceg").str.strip_chars())
        .sort(TIME)
    )
    if (
        plant["ceg"].n_unique() != 1
        or plant["ceg"].null_count()
        or plant[TIME].n_unique() != len(plant)
    ):
        raise ValueError(f"Ambiguous join for {probe}")
    peak_hour = datetime.fromisoformat(peak["peak_time"])
    at_peak = plant.filter(c(TIME) == peak_hour).row(0, named=True)
    if (
        at_peak["nom_usina"].strip() != row["nom_usina"]
        or at_peak["id_estado"].strip() != row["id_estado"]
        or at_peak["nom_tipocombustivel"].strip() != row["fuel"]
        or abs(float(row["MW"]) - at_peak[VALUE]) > 1e-7
        or at_peak[VALUE] != plant[VALUE].max()
    ):
        raise ValueError("CSV and Parquet disagree")
    return {
        "month": month,
        "zone": zone,
        "time": str(peak_hour),
        "ceg": at_peak["ceg"],
        "label": row["nom_usina"],
        "id_ons": probe,
        "fuel": row["fuel"],
        "source_plant_MW": at_peak[VALUE],
        "hours_in_plant_file": len(plant),
        "null_hours_in_rows": plant[VALUE].null_count(),
        "positive_hours": int((plant[VALUE] > 0).sum()),
        "positive_readings": [
            [str(t), x]
            for t, x in plant.filter(c(VALUE) > 0).select(TIME, VALUE).rows()
        ],
    }


def match(reference, obs, registry):
    stamp = obs["time"][:10]
    group = reference.filter(c("ceg").str.strip_chars() == obs["ceg"])
    if registry == "capacidade-geracao":
        active = group.filter(
            (c("dat_entradaoperacao").cast(pl.String) <= stamp)
            & (
                c("dat_desativacao").is_null()
                | (c("dat_desativacao").cast(pl.String) > stamp)
            )
        )
        field = "val_potenciaefetiva"
    else:
        active = group.filter(c("id_ons").str.strip_chars() == obs["id_ons"])
        field = "val_potenciaautorizada"
    if len(group) != 1 or len(active) != 1:
        raise ValueError("Register match changed, review manually")
    row = active.row(0, named=True)
    nominal = float(row[field])
    if nominal <= 0:
        raise ValueError("Invalid nominal power")
    result = {
        "register": registry,
        "field": field,
        "recorded_nominal_MW": nominal,
        "observation_to_nominal_ratio": obs["source_plant_MW"] / nominal,
        "hours_above_nominal": sum(
            value > nominal for _, value in obs["positive_readings"]
        ),
    }
    if field == "val_potenciaefetiva":
        result.update(
            dat_entradaoperacao=str(row["dat_entradaoperacao"]),
            dat_desativacao=str(row["dat_desativacao"]),
        )
    return {**obs, **result}


def calculate(folder, cache):
    sources = {}
    comparisons = []
    for month, zone, probe, dataset in CANDIDATES:
        table, sources[dataset] = register(dataset, cache)
        observed = source_peak(folder, month, zone, probe, cache)
        comparisons.append(match(table, observed, dataset))
    return {"registers": sources, "cases": comparisons}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("folder", type=Path)
    p.add_argument("--cache", type=Path)
    args = p.parse_args()
    if not __debug__:
        raise RuntimeError("Run without -O")
    report = calculate(args.folder, args.cache)
    (args.folder / "register-check.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    for r in report["cases"]:
        print(
            r["id_ons"],
            r["time"],
            r["source_plant_MW"],
            r["recorded_nominal_MW"],
            r["observation_to_nominal_ratio"],
            r["hours_above_nominal"],
        )


if __name__ == "__main__":
    main()
