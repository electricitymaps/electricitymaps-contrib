# SPDX-License-Identifier: AGPL-3.0-or-later
"""Identify public storage records without guessing missing dates or capacities."""

from __future__ import annotations

import argparse
import hashlib
import json
from datetime import date
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

import australia

ONS_ID = "ear-diario-por-subsistema"
CATALOG_URL = f"https://dados.ons.org.br/api/3/action/package_show?id={ONS_ID}"
ONS_FOLDER = "https://ons-aws-prod-opendata.s3.amazonaws.com/dataset/ear_subsistema_di/"
CAISO = "https://www.caiso.com"
YEARS = tuple(range(2000, 2027))
CA_DAYS = (
    date(2026, 3, 7),
    date(2026, 3, 8),
    date(2026, 3, 9),
    date(2026, 10, 31),
    date(2026, 11, 1),
    date(2026, 11, 2),
    *(date(2026, 12, i) for i in range(1, 30)),
)
MONTHS = [
    "jan",
    "feb",
    "mar",
    "apr",
    "may",
    "jun",
    "jul",
    "aug",
    "sep",
    "oct",
    "nov",
    "dec",
]
MAX_BYTES = 2_000_000


def resource_map():
    result = {f"{ONS_ID}.json": CATALOG_URL}
    doc = "DicionarioDados_EarPorSubsistema.pdf"
    result[doc] = ONS_FOLDER + doc
    for year in YEARS:
        for fmt in ("csv", "parquet"):
            name = f"EAR_DIARIO_SUBSISTEMA_{year}.{fmt}"
            result[name] = ONS_FOLDER + name
    for day in CA_DAYS:
        stamp = f"{MONTHS[day.month - 1]}-{day.day:02d}-{day.year}"
        result[f"caiso-{day}.html"] = (
            f"{CAISO}/documents/daily-energy-storage-report-{stamp}.html"
        )
        result[f"caiso-{day}.csv"] = f"{CAISO}/outlook/history/{day:%Y%m%d}/storage.csv"
    result.update(australia.inputs())
    return result


def check_catalog(raw, resources):
    payload = json.loads(raw)
    package = payload["result"]
    if not payload["success"] or package["name"] != ONS_ID:
        raise ValueError("Unexpected ONS dataset")
    current = {row["url"] for row in package["resources"]}
    expected = {v for v in resources.values() if v.startswith(ONS_FOLDER)}
    if not expected <= current:
        raise ValueError(f"ONS catalogue changed. Recheck {sorted(expected - current)}")
    return {"name": package["title"], "license": package["license_title"]}


def read_url(url):
    request = Request(url, headers={"User-Agent": "Public-energy-data-study/1.0"})
    with urlopen(request, timeout=45) as response:
        final = urlsplit(response.geturl())
        if final.scheme != "https" or final.netloc != urlsplit(url).netloc:
            raise ValueError(f"Unexpected redirect for {url}")
        limit = 12_000_000 if url.endswith(".zip") else MAX_BYTES
        blob = response.read(limit + 1)
        if not blob or len(blob) > limit:
            raise ValueError(f"Unexpected response size at {url}")
        return blob


def manifest(folder, fetch=False, category="all"):
    files = resource_map()
    result = {}
    for name, uri in files.items():
        if category == "aemo" and not uri.startswith(australia.NEMWEB):
            continue
        if category == "ons" and (
            uri.startswith(CAISO) or uri.startswith(australia.NEMWEB)
        ):
            continue
        if category == "caiso" and not uri.startswith(CAISO):
            continue
        target = folder / name
        if not target.exists() and fetch:
            try:
                raw = read_url(uri)
            except HTTPError as exc:
                if exc.code != 404:
                    raise
                print("No file at", uri, flush=True)
                continue
            if uri == CATALOG_URL:
                check_catalog(raw, files)
            elif (
                (uri.endswith(".parquet") and not raw.startswith(b"PAR1"))
                or (uri.endswith(".pdf") and not raw.startswith(b"%PDF-"))
                or (uri.endswith(".csv") and b"<html" in raw[:240].lower())
            ):
                raise ValueError(uri)
            with target.open("xb") as out:
                out.write(raw)
            print(name, len(raw), flush=True)
        if not target.is_file():
            raise FileNotFoundError(name)
        blob = target.read_bytes()
        if uri == CATALOG_URL:
            check_catalog(blob, files)
        result[name] = {
            "url": uri,
            "bytes": len(blob),
            "sha256": hashlib.sha256(blob).hexdigest(),
        }
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument(
        "--category", choices=("ons", "caiso", "aemo", "all"), default="all"
    )
    parser.add_argument("--fetch", action="store_true", help="Get absent files only")
    args = parser.parse_args()
    if args.fetch:
        args.folder.mkdir(parents=True, exist_ok=True)
    found = manifest(args.folder, args.fetch, args.category)
    if args.category == "all" and set(found) != set(resource_map()):
        raise RuntimeError("Missing reports. Check the dates above.")
    print("Found", len(found), "public source files")
