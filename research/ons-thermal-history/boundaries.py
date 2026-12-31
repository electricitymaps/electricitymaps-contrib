# SPDX-License-Identifier: AGPL-3.0-or-later
"""Audit the location of two discrepancies without changing official regional labels."""

from __future__ import annotations

import argparse
import io
import json
import os
from pathlib import Path

os.environ.setdefault("POLARS_MAX_THREADS", "1")
import polars as pl

from aggregate import THERMAL
from collect import PLANT, REGION, TIME, VALUE, clean, digest, get_resource

c = pl.col
RR = (c("id_estado") == "RR") & (c(REGION) == "N")
IV = (c("id_ons") == "CJU_MSIVI2").fill_null(False)


def key_series(raw, key):
    cols = [TIME, REGION, PLANT, VALUE, "id_estado", "id_ons", "nom_usina"]
    frame = clean(pl.read_parquet(io.BytesIO(raw), columns=cols))
    if frame.schema[VALUE] == pl.String:
        frame = frame.with_columns(c(VALUE).str.strip_chars().replace("", None))
    frame = frame.with_columns(
        c(VALUE).cast(pl.Float64), c(PLANT, "id_estado", "id_ons").str.strip_chars()
    )
    thermal = frame.filter(c(PLANT) == THERMAL)
    iv_rows = thermal.filter(IV)
    labels = thermal.filter(c("nom_usina").str.to_uppercase().str.contains("IVINHEM"))
    meta = {
        "key": key,
        "iv_names": sorted(iv_rows["nom_usina"].unique().drop_nulls().to_list()),
        "iv_name_matches_with_different_id": labels.filter(~IV).height,
        "subsystems_for_rr": sorted(
            thermal.filter(c("id_estado") == "RR")[REGION]
            .unique()
            .drop_nulls()
            .to_list()
        ),
        "subsystems_for_iv": sorted(iv_rows[REGION].unique().drop_nulls().to_list()),
    }
    pieces = []
    for code, mask in [
        ("rr", RR),
        ("iv_se", IV & (c(REGION) == "SE")),
        ("iv_s", IV & (c(REGION) == "S")),
    ]:
        pieces += [
            c(VALUE).filter(mask).sum().round(9).alias(code + "_mw"),
            mask.sum().alias(code + "_records"),
            c(VALUE).filter(mask).null_count().alias(code + "_missing"),
        ]
    return thermal.group_by(TIME).agg(*pieces).sort(TIME), meta


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument(
        "data", type=Path, help="Directory containing inputs.json and hourly.parquet"
    )
    p.add_argument("scratch", type=Path)
    p.add_argument("--cache", type=Path)
    args = p.parse_args()
    source = args.data
    tmp = args.scratch
    tmp.mkdir(exist_ok=True, parents=True)
    inputs = json.loads((source / "inputs.json").read_bytes())
    groups = []
    notes = []
    for entry in inputs:
        if entry["kind"] != "plants":
            continue
        key = entry["key"]
        f = tmp / (key + ".parquet")
        r = tmp / (key + ".json")
        if not (f.is_file() and r.is_file()):
            raw = get_resource("plants", key, entry, args.cache)
            if digest(raw) != entry["sha256"]:
                raise ValueError(f"The source snapshot for {key} has changed")
            frame, metadata = key_series(raw, key)
            frame.write_parquet(f)
            metadata.update(
                source_sha256=entry["sha256"], reduced_sha256=digest(f.read_bytes())
            )
            r.write_text(
                json.dumps(metadata, ensure_ascii=False) + "\n", encoding="utf-8"
            )
        metadata = json.loads(r.read_bytes())
        if (
            entry["sha256"] != metadata["source_sha256"]
            or digest(f.read_bytes()) != metadata["reduced_sha256"]
        ):
            raise ValueError(f"Stale or damaged intermediate results for {key}")
        print(key, metadata["iv_names"], metadata["subsystems_for_rr"], flush=True)
        groups.append(f)
        notes.append(metadata)
    probe = pl.read_parquet(groups).sort(TIME)
    h = pl.read_parquet(source / "hourly.parquet")
    if not probe[TIME].equals(h[TIME].unique().sort()):
        raise ValueError("Mismatching clock labels")
    err = c("thermal") + c("nuclear") - c("thermal_balance")
    for zone in ["N", "S", "SE"]:
        sub = h.filter(c(REGION) == zone).select(
            TIME, err.alias("gap_" + zone), c("thermal_balance").alias("ref_" + zone)
        )
        probe = probe.join(sub, on=TIME, validate="1:1")
    probe.sort(TIME).write_parquet(source / "boundary-series.parquet")
    (source / "boundary-notes.json").write_text(
        json.dumps(notes, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    print("Matched hours", len(probe))


if __name__ == "__main__":
    main()
