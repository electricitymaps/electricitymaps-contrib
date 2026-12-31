"""Read 220 kV marginal costs from the selected COES publications.

Keep each reported row until an analysis specifies how to group equal labels.
No interpolation, alias mapping, clipping or implicit replacement of missing data.
"""

from __future__ import annotations

import json
import math
import re
from collections import defaultdict
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from html.parser import HTMLParser
from io import BytesIO
from zipfile import ZipFile
from zoneinfo import ZoneInfo

from openpyxl import load_workbook

from sources import LIMIT, Source, process_ids

LIMA = ZoneInfo("America/Lima")
STEP = timedelta(minutes=30)
TOLERANCE = 0.000002
SHEETS = ("Cmg_Barra", "Cmg_Ener", "Cmg_Cong")
LONG_HEADER = (
    "FECHA HORA",
    "NODO EMD",
    "NOMBRE BARRA",
    "ENERGÍA",
    "CONGESTIÓN",
    "TOTAL",
)
TABLE_HEADER = [
    "Hora",
    "Barra",
    "CM Energía (S/. / MWh)",
    "CM Congestión (S/. / MWh)",
    "CM Total (S/. / MWh)",
]


@dataclass(frozen=True, slots=True, order=True)
class Reading:
    name: str
    total: float
    energy: float
    congestion: float
    code: str = ""


Sample = dict[datetime, list[Reading]]


def is_220(name: str) -> bool:
    """Match both 'NAME 220' and 'NAME220'. The EMD code is not the voltage."""
    return (
        name.endswith("220")
        and len(name) > 3
        and (name[-4].isalpha() or name[-4].isspace())
    )


def number(value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise TypeError(f"Unexpected cost {value!r}")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError("Non-finite cost")
    return result


def cost(
    name: str, total: object, energy: object, congestion: object, code: str = ""
) -> Reading:
    row = Reading(name, number(total), number(energy), number(congestion), code)
    if abs(row.total - (row.energy + row.congestion)) > TOLERANCE:
        raise ValueError(f"Cost components disagree for {name}")
    return row


def start(label: datetime, source: Source) -> datetime:
    """Convert a local end label to the start of its 30-minute CMgCP slot."""
    if label.tzinfo is not None or not source.first <= label.date() <= source.last:
        raise ValueError(f"Unexpected local time for {source.name}: {label}")
    if label.time() == time(23, 59):
        label += timedelta(minutes=1)
    elif (
        label.time() == time() or label.minute % 30 or label.second or label.microsecond
    ):
        raise ValueError(f"Unexpected half-hour label: {label}")
    return label.replace(tzinfo=LIMA) - STEP


def expected(first: date, last: date) -> list[datetime]:
    midnight = datetime.combine(first, time(), LIMA)
    return [midnight + i * STEP for i in range(48 * ((last - first).days + 1))]


def index_slots(blob: bytes, source: Source) -> list[datetime]:
    process_ids(blob)
    slots = []
    for record in json.loads(blob):
        match = re.fullmatch(r"/Date\((\d+)\)/", record["Cmgnfecha"])
        if match is None:
            raise ValueError("Unexpected epoch format")
        local = datetime.fromtimestamp(int(match[1]) / 1000, LIMA)
        if (
            local.strftime("%H:%M") != record["FechaProceso"]
            or local.hour * 60 + local.minute != record["Indicador"]
        ):
            raise ValueError("Process label does not match its local timestamp")
        slots.append(start(local.replace(tzinfo=None), source))
    return sorted(slots)


def unbox(blob: bytes) -> bytes:
    """Read only the published daily workbook. Do not extract the model archives."""
    with ZipFile(BytesIO(blob)) as archive:
        matches = [
            member
            for member in archive.infolist()
            if member.filename == "CMg20261229/CMgCP2912.xlsx"
        ]
        if len(matches) != 1 or matches[0].file_size > LIMIT:
            raise ValueError("Expected one bounded daily workbook")
        return archive.read(matches[0])


def _wide_rows(sheet) -> Iterator[tuple]:
    return sheet.iter_rows(min_row=3, min_col=2, values_only=True)


def wide(book, source: Source) -> Sample:
    streams = [_wide_rows(book[key]) for key in SHEETS]
    headers = [next(rows) for rows in streams]
    if any(header != headers[0] for header in headers) or headers[0][0] != "S/./MWh":
        raise ValueError("Unexpected units or inconsistent bus headers")
    selected = {
        i: label.strip()
        for i, label in enumerate(headers[0][1:], 1)
        if isinstance(label, str) and is_220(label.strip())
    }
    if not selected or len(selected) != len(set(selected.values())):
        raise ValueError("Expected distinct 220 kV columns")
    out = {}
    for total, energy, congestion in zip(*streams, strict=True):
        raw = total[0]
        if raw != energy[0] or raw != congestion[0]:
            raise ValueError("Different timestamps in component sheets")
        if source.kind == "daily" and raw in (None, "Nota:"):
            if any(
                row[j] is not None
                for row in (total, energy, congestion)
                for j in selected
            ):
                raise ValueError("Unexpected data below the daily table")
            continue
        label = (
            raw
            if isinstance(raw, datetime)
            else datetime.strptime(str(raw), "%Y-%m-%d %H:%M")
        )
        t = start(label, source)
        if t in out:
            raise ValueError("Duplicate half-hour row")
        out[t] = [
            cost(name, total[j], energy[j], congestion[j])
            for j, name in selected.items()
        ]
    if sorted(out) != expected(source.first, source.last):
        raise ValueError(f"Incomplete revised grid in {source.name}")
    return out


def long_rows(rows: Iterable[tuple], source: Source) -> Sample:
    out = defaultdict(list)
    for stamp, code, name, energy, congestion, total in rows:
        if not isinstance(name, str) or not name.strip():
            raise ValueError("Missing bus name")
        if not is_220(name.strip()):
            continue
        pattern = "%d/%m/%Y %H:%M:%S" if source.kind == "detail" else "%d/%m/%Y %H:%M"
        label = datetime.strptime(stamp, pattern)
        if source.slot is not None and source.slot != label.strftime("%H:%M"):
            raise ValueError("Interval table belongs to a different process")
        t = start(label, source)
        out[t].append(
            cost(name.strip(), total, energy, congestion, str(code or "").strip())
        )
    if not out:
        raise ValueError("No 220 kV observations")
    return dict(out)


class DetailTable(HTMLParser):
    """Only collect cells inside the public interval result table."""

    def __init__(self):
        super().__init__()
        self.rows: list[list[str]] = []
        self.active = False
        self.cell: list[str] | None = None

    def handle_starttag(self, tag, attrs):
        if tag == "table" and dict(attrs).get("id") == "tablaResultado":
            if self.active or self.rows:
                raise ValueError("Multiple result tables")
            self.active = True
        if self.active:
            if tag == "tr":
                self.rows.append([])
            elif tag in {"td", "th"}:
                self.cell = []

    def handle_data(self, data):
        if self.cell is not None:
            self.cell.append(data)

    def handle_endtag(self, tag):
        if self.active and tag in {"td", "th"} and self.cell is not None:
            self.rows[-1].append("".join(self.cell).strip())
            self.cell = None
        if tag == "table":
            self.active = False


def detail_rows(blob: bytes) -> Iterator[tuple]:
    table = DetailTable()
    table.feed(blob.decode("utf-8-sig"))
    table.close()
    if table.active or not table.rows or table.rows[0] != TABLE_HEADER:
        raise ValueError("Missing or incomplete interval table, or unexpected units")
    for stamp, name, energy, congestion, total in table.rows[1:]:
        yield stamp, "", name, energy, congestion, total


def read(blob: bytes, source: Source) -> Sample:
    if len(blob) > LIMIT:
        raise ValueError("Unexpected input size")
    if source.kind == "detail":
        return long_rows(detail_rows(blob), source)
    if source.kind == "daily":
        blob = unbox(blob)
    with ZipFile(BytesIO(blob)) as archive:
        if sum(member.file_size for member in archive.infolist()) > 192 * 1024**2:
            raise ValueError("Unexpected workbook size")
    book = load_workbook(
        BytesIO(blob), read_only=True, data_only=True, keep_links=False
    )
    try:
        if source.kind == "bulk":
            sheet = book["COSTOMARGINAL"]
            rows = sheet.iter_rows(min_row=5, min_col=2, max_col=7, values_only=True)
            if next(rows) != LONG_HEADER:
                raise ValueError("Unexpected bulk header")
            return long_rows(rows, source)
        if source.kind in {"daily", "revised"}:
            return wide(book, source)
        raise ValueError("Unknown layout")
    finally:
        book.close()
