# SPDX-License-Identifier: AGPL-3.0-or-later
"""Select monthly and annual resources from two ONS public CKAN packages."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from urllib.request import urlopen

BASE = "https://dados.ons.org.br"
BUCKET = "https://ons-aws-prod-opendata.s3.amazonaws.com/dataset/"
PLANT = "geracao-usina-2"
BALANCE = "balanco-energia-subsistema"


def metadata(package, saved):
    url = f"{BASE}/api/3/action/package_show?id={package}"
    if saved:
        doc = json.loads(saved.read_bytes())
    else:
        with urlopen(url, timeout=45) as response:
            doc = json.loads(response.read(6_000_000))
    assert doc["success"]
    root = doc["result"]
    if "results" in root:
        root = next(x for x in root["results"] if x["name"] == package)
    assert root["name"] == package
    assert root["author"] == "ONS" and root["license_id"] == "cc-by"
    return root


def url_for(kind, key):
    if kind == "balance":
        return (
            BUCKET
            + f"balanco_energia_subsistema_ho/BALANCO_ENERGIA_SUBSISTEMA_{key}.parquet"
        )
    if kind == "plants":
        return (
            BUCKET
            + f"geracao_usina_2_ho/GERACAO_USINA-2_{key.replace('-', '_')}.parquet"
        )
    raise ValueError(kind)


def build(plants=None, balance=None):
    catalog = {}
    for ident, kind, source in [
        (PLANT, "plants", plants),
        (BALANCE, "balance", balance),
    ]:
        package = metadata(ident, source)
        index = {
            r["url"]: r
            for r in package["resources"]
            if r["format"].upper() == "PARQUET"
        }
        pdf = next(r for r in package["resources"] if r["format"].upper() == "PDF")
        entry = {
            k: package[k]
            for k in [
                "title",
                "name",
                "author",
                "license_title",
                "license_url",
                "metadata_modified",
            ]
        }
        entry["homepage"] = f"{BASE}/dataset/{ident}"
        entry["dictionary"] = pdf["url"]
        entry["resources"] = {}
        periods = (
            [f"{y}-{m:02}" for y in range(2022, 2027) for m in range(1, 13)]
            if kind == "plants"
            else [str(y) for y in range(2022, 2027)]
        )
        for key in periods:
            url = url_for(kind, key)
            resource = index[url]
            entry["resources"][key] = {
                k: resource[k] for k in ["url", "size", "last_modified", "id"]
            }
        catalog[kind] = entry
    return catalog


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("destination", type=Path)
    p.add_argument("--plants", type=Path)
    p.add_argument("--balance", type=Path)
    args = p.parse_args()
    if not __debug__:
        raise RuntimeError("Run without -O")
    data = build(args.plants, args.balance)
    with args.destination.open("x", encoding="utf-8") as stream:
        json.dump(data, stream, indent=2, ensure_ascii=False)
        stream.write("\n")
    print({k: len(v["resources"]) for k, v in data.items()})
