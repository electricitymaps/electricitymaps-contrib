# SPDX-License-Identifier: AGPL-3.0-or-later
"""Fetch and reduce ONS Parquet resources. Keep raw clock labels and fuel names."""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
from datetime import UTC, datetime
from pathlib import Path
from urllib.request import urlopen

os.environ.setdefault("POLARS_MAX_THREADS", "1")

import polars as pl

from catalog import url_for

TIME = "din_instante"
REGION = "id_subsistema"
PLANT = "nom_tipousina"
FUEL = "nom_tipocombustivel"
CLASS = "cod_modalidadeoperacao"
VALUE = "val_geracao"
BALANCE = [
    "val_gerhidraulica",
    "val_gertermica",
    "val_gereolica",
    "val_gersolar",
    "val_carga",
    "val_intercambio",
]
LIMIT = 15_000_000
SUBSYSTEM = {"N", "NE", "S", "SE"}


def digest(data):
    return hashlib.sha256(data).hexdigest()


def get_resource(kind, key, entry, folder):
    url = url_for(kind, key)
    if url != entry["url"]:
        raise ValueError("Unexpected resource location")
    if folder and (folder / url.rsplit("/", 1)[-1]).is_file():
        data = (folder / url.rsplit("/", 1)[-1]).read_bytes()
    else:
        with urlopen(url, timeout=60) as page:
            data = page.read(LIMIT + 1)
    if not 8 < len(data) <= LIMIT or data[:4] != b"PAR1" or data[-4:] != b"PAR1":
        raise ValueError(f"Invalid Parquet resource for {key}")
    return data


def clean(d):
    return d.with_columns(
        pl.col(TIME).cast(pl.Datetime("us")),
        pl.col(REGION).str.strip_chars(),
    )


def group_plants(data):
    columns = [TIME, REGION, PLANT, FUEL, CLASS, VALUE]
    frame = clean(pl.read_parquet(io.BytesIO(data), columns=columns))
    categories = [PLANT, FUEL, CLASS]
    for field in categories:
        frame = frame.with_columns(pl.col(field).str.strip_chars())
    # Some historical Parquet files encode missing measurements as blank text.
    # Preserve the distinction between a blank, a measured zero and malformed data.
    if frame.schema[VALUE] == pl.String:
        frame = frame.with_columns(pl.col(VALUE).str.strip_chars().replace("", None))
    frame = frame.with_columns(pl.col(VALUE).cast(pl.Float64))
    if not frame.select(pl.col(VALUE).drop_nulls().is_finite().all()).item():
        raise ValueError("Nonfinite plant generation")
    groups = [TIME, REGION, *categories]
    reduced = (
        frame.group_by(groups, maintain_order=True)
        .agg(
            pl.col(VALUE).sum().round(9),
            pl.len().alias("records"),
            pl.col(VALUE).null_count().alias("missing"),
            (pl.col(VALUE) < 0).sum().alias("negative"),
        )
        .sort(groups)
    )
    assert reduced["records"].sum() == len(frame)
    # Track incomplete groups separately even when the observed subtotal is zero.
    assert abs(frame[VALUE].sum() - reduced[VALUE].sum()) < 0.001
    return frame, reduced


def read_balance(data):
    source = clean(pl.read_parquet(io.BytesIO(data), columns=[TIME, REGION, *BALANCE]))
    frame = source.with_columns(pl.col(BALANCE).cast(pl.Float64))
    if frame.select(pl.struct(TIME, REGION).n_unique()).item() != len(frame):
        raise ValueError("Duplicate balance hour for a subsystem")
    return source, frame.sort([TIME, REGION])


def audit(kind, key, raw, table):
    frame = table[0]
    if frame[TIME].null_count() or frame[REGION].null_count():
        raise ValueError("Missing hour or subsystem")
    if not (frame[TIME].dt.truncate("1h") == frame[TIME]).all():
        raise ValueError("Expected one-hour timestamps")
    zones = set(frame[REGION].unique())
    expected = SUBSYSTEM if kind == "plants" else SUBSYSTEM | {"SIN"}
    if not SUBSYSTEM <= zones <= expected:
        raise ValueError(f"Unexpected subsystem codes {zones}")
    first, last = frame[TIME].min(), frame[TIME].max()
    for stamp in [first, last]:
        if not stamp.isoformat().startswith(key):
            raise ValueError(f"Unexpected clock label {stamp} in {key}")
    return {
        "kind": kind,
        "key": key,
        "version": pl.__version__,
        "url": url_for(kind, key),
        "sha256": digest(raw),
        "bytes": len(raw),
        "records": len(frame),
        "subsystems": sorted(zones),
        "start": str(first),
        "end": str(last),
        "hours": frame[TIME].n_unique(),
        "missing": frame.null_count().to_dicts()[0],
        "aggregated_rows": len(table[1]),
        "processed_utc": datetime.now(UTC).isoformat(),
    }


def collect(kind, key, item, out, cache, save=False):
    base = out / f"{kind}-{key}"
    table_file = base.with_suffix(".parquet")
    receipt = base.with_suffix(".json")
    if receipt.is_file() and table_file.is_file():
        saved = json.loads(receipt.read_bytes())
        if saved["url"] != url_for(kind, key) or saved["table_sha256"] != digest(
            table_file.read_bytes()
        ):
            raise ValueError(f"Invalid saved data for {key}")
        return saved
    raw = get_resource(kind, key, item, cache)
    table = group_plants(raw) if kind == "plants" else read_balance(raw)
    meta = audit(kind, key, raw, table)
    meta["catalog_size_matches"] = item["size"] == len(raw)
    if save:
        if cache is None:
            raise ValueError("A destination is required to retain raw snapshots")
        cache.mkdir(exist_ok=True, parents=True)
        target = cache / item["url"].rsplit("/", 1)[-1]
        if not target.exists():
            with target.open("xb") as f:
                f.write(raw)
    scratch = base.with_suffix(".part")
    table[1].write_parquet(scratch, compression="zstd")
    meta["table_sha256"] = digest(scratch.read_bytes())
    scratch.replace(table_file)
    receipt.write_text(
        json.dumps(meta, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    return meta


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument(
        "out",
        type=Path,
        help="Intermediate results, one small Parquet file per resource",
    )
    p.add_argument(
        "--cache",
        type=Path,
        help="Optional directory containing original files by exact name",
    )
    p.add_argument(
        "--catalog", type=Path, default=Path(__file__).with_name("catalog.json")
    )
    p.add_argument(
        "--save",
        action="store_true",
        help="Keep downloaded files under --cache for the plant-level cross-check",
    )
    p.add_argument(
        "--periods",
        nargs="+",
        help="Choose one or more YYYY-MM keys, defaults to the entire catalog",
    )
    args = p.parse_args()
    if not __debug__:
        raise RuntimeError("Run without -O")
    if args.save and not args.cache:
        p.error("--save requires --cache")
    args.out.mkdir(exist_ok=True, parents=True)
    catalog = json.loads(args.catalog.read_bytes())
    periods = args.periods or sorted(catalog["plants"]["resources"])
    for kind, keys in [
        ("balance", sorted({k[:4] for k in periods})),
        ("plants", periods),
    ]:
        for k in keys:
            item = catalog[kind]["resources"][k]
            meta = collect(kind, k, item, args.out, args.cache, save=args.save)
            print(
                kind, k, meta["records"], meta["hours"], meta["sha256"][:10], flush=True
            )


if __name__ == "__main__":
    main()
