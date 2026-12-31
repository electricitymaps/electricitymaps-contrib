"""Small, fixed sample of COES publications for an offline comparison."""

from __future__ import annotations

import argparse
import json
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from urllib.parse import urlencode

import requests

PORTAL = "https://www.coes.org.pe/Portal/"
MARKET = PORTAL + "mercadomayorista/costosmarginales/"
REVISIONS = "Operación/Costos Marginales CP/Revisados/2026/"
LIMIT = 16 * 1024**2
DAY = date(2026, 12, 29)


@dataclass(frozen=True)
class Source:
    name: str
    kind: str
    first: date
    last: date
    url: str
    form: tuple[tuple[str, str], ...] = ()
    slot: str | None = None


def file_url(path: str) -> str:
    return PORTAL + "browser/download?" + urlencode({"url": path})


def revised(name: str, month: int, last: int, suffix: str = "") -> Source:
    month_name = {11: "Noviembre", 12: "Diciembre"}[month]
    stage = "Preliminar" if suffix else "Final"
    folder = f"{month}_{month_name.upper()}/02_Reportes Costos Marginales CP/{stage}/"
    url = file_url(f"{REVISIONS}{folder}RptCostoMarginal_{month_name}{suffix}.xlsx")
    return Source(
        name + ".xlsx", "revised", date(2026, month, 1), date(2026, month, last), url
    )


def bulk(name: str, first: date, last: date, *, default: bool = True) -> Source:
    url = (
        f"{MARKET}ExportarMasivo?fechaInicio={first:%d/%m/%Y}"
        f"&fechaFin={last:%d/%m/%Y}&defecto={'S' if default else ''}"
    )
    return Source(name + ".xlsx", "bulk", first, last, url)


def detail(label: str) -> Source:
    return Source(
        f"day-{label.replace(':', '')}.html",
        "detail",
        DAY,
        DAY,
        MARKET + "lista",
        slot=label,
    )


# In this sample the second November file contains the entire month.
SOURCES = (
    revised("nov-fortnight", 11, 15, " (1era quincena)"),
    revised("nov-preliminary", 11, 30, " (2da quincena)"),
    revised("nov-final", 11, 30),
    revised("dec-fortnight", 12, 15, " (1era quincena)"),
    Source(
        "day-ieod.zip",
        "daily",
        DAY,
        DAY,
        file_url("Post Operación/Reportes/IEOD/2026/12_Diciembre/29/CMg20261229.zip"),
    ),
    bulk("nov-bulk", date(2026, 11, 1), date(2026, 11, 30)),
    bulk("dec-bulk", date(2026, 12, 1), date(2026, 12, 15)),
    bulk("day-bulk", DAY, DAY),
    bulk("day-all", DAY, DAY, default=False),
    Source(
        "day-index.json",
        "index",
        DAY,
        DAY,
        MARKET + "listaproceso",
        (("fecha", DAY.strftime("%d/%m/%Y")),),
    ),
    detail("00:30"),
    detail("14:30"),
    detail("23:59"),
)


def process_ids(data: bytes) -> dict[str, int]:
    """Resolve the operator's process by time label, never by list order or id order."""
    records = json.loads(data)
    if not isinstance(records, list):
        raise TypeError("Unexpected process list")
    result = {}
    for row in records:
        label, code = row["FechaProceso"], row["Cmgncorrelativo"]
        if label in result or type(code) is not int or code <= 0:
            raise ValueError(f"Ambiguous process for {label!r}")
        result[label] = code
    if not result or len(set(result.values())) != len(result):
        raise ValueError("Missing or repeated process ids")
    return result


def form_for(source: Source, directory: Path) -> dict[str, str]:
    if source.slot is None:
        return dict(source.form)
    codes = process_ids((directory / "day-index.json").read_bytes())
    return {"correlativo": str(codes[source.slot]), "defecto": ""}


def fetch(session: requests.Session, source: Source, directory: Path) -> None:
    """Retrieve each published file at most once. Leave existing files alone."""
    target = directory / source.name
    if target.exists():
        return
    data = form_for(source, directory)
    response = session.request(
        "POST" if data else "GET",
        source.url,
        data=data or None,
        stream=True,
        timeout=(10, 65),
        allow_redirects=False,
    )
    with response:
        response.raise_for_status()
        if response.status_code != 200:
            raise ValueError(
                f"Expected HTTP 200 for {source.name}, got {response.status_code}"
            )
        body = bytearray()
        for chunk in response.iter_content(64 * 1024):
            body.extend(chunk)
            if len(body) > LIMIT:
                raise ValueError(f"Unexpected response size for {source.name}")
    if source.kind in {"revised", "daily", "bulk"} and not body.startswith(
        b"PK\x03\x04"
    ):
        raise ValueError(f"Expected a workbook or ZIP for {source.name}")
    if source.kind == "index":
        process_ids(body)
    if source.kind == "detail" and b'id="tablaResultado"' not in body:
        raise ValueError(f"Expected an interval table for {source.name}")
    with target.open("xb") as handle:
        handle.write(body)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "directory", type=Path, help="Private cache for the original reports"
    )
    args = parser.parse_args()
    args.directory.mkdir(exist_ok=True, parents=True)
    with requests.Session() as session:
        for item in SOURCES:
            print(item.name, flush=True)
            fetch(session, item, args.directory)


if __name__ == "__main__":
    main()
