"""Extract numeric observations from the pinned public PDFs using Poppler."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
from decimal import Decimal
from pathlib import Path
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parent
SOURCES = json.loads((ROOT / "sources.json").read_text(encoding="utf-8"))
YEARS = ("1995", "2000", "2005", "2010", "2015", "2020", "2021")
# The order is the operator's generation table on PDF page 23.
STATIONS = (
    "Miravalles I",
    "Miravalles II",
    "Miravalles III",
    "Boca de Pozo 1",
    "Miravalles V",
    "Pailas",
    "Las Pailas II",
)


def get_file(key: str, folder: Path, download: bool) -> Path:
    meta = SOURCES[key]
    path = folder / f"{key}.pdf"
    if not path.exists() and download:
        url = meta["url"]
        if not url.startswith("https://"):
            raise ValueError("Expected an HTTPS source")
        req = Request(
            url,
            headers={
                "User-Agent": "Open-source power emissions reference check/1.0",
                "Accept": "application/pdf",
            },
        )
        with urlopen(req, timeout=90) as response:
            data = response.read(meta["bytes"] + 1)
    else:
        data = path.read_bytes()
    if (
        not data.startswith(b"%PDF")
        or len(data) != meta["bytes"]
        or hashlib.sha256(data).hexdigest() != meta["sha256"]
    ):
        raise ValueError(f"{key}: source differs from sources.json")
    if not path.exists():
        with path.open("xb") as f:
            f.write(data)
    return path


def pages(folder: Path, download: bool) -> dict[tuple[str, int], str]:
    if download:
        folder.mkdir(parents=True, exist_ok=True)
    result = {}
    for key, meta in SOURCES.items():
        pdf = get_file(key, folder, download)
        for n in meta["pages"]:
            raw = subprocess.check_output(
                [
                    "pdftotext",
                    "-enc",
                    "UTF-8",
                    "-layout",
                    "-f",
                    str(n),
                    "-l",
                    str(n),
                    pdf,
                    "-",
                ]
            )
            text = "\n".join(
                " ".join(line.split()) for line in raw.decode().splitlines()
            )
            result[key, n] = text
    return result


def one(text: str, pattern: str) -> str:
    matches = re.findall(pattern, text, re.MULTILINE)
    if len(matches) != 1:
        raise ValueError(f"Expected one match for {pattern!r}, found {len(matches)}")
    return matches[0]


def number(s: str) -> str:
    if not re.fullmatch(r"\d+(?: \d{3})*,\d+", s):
        raise ValueError(f"Unexpected number {s!r}")
    return s.replace(" ", "").replace(",", ".")


def generation(line: str) -> list[str | None]:
    """Parse twelve monthly cells plus the annual cell. Keep dashes distinct."""
    parts = re.findall(r"\d{1,3}(?: \d{3})*,\d{3}|-", line)
    if len(parts) != 13 or " ".join(parts) != line:
        raise ValueError(f"Expected 13 generation cells in {line!r}")
    return [None if s == "-" else number(s) for s in parts]


def grid(text: str) -> tuple[list[str], list[str]]:
    def read(label: str) -> list[str]:
        cell = r"\d{1,3}(?: \d{3})*,\d{2}"
        pair = one(text, rf"^{label} ({cell} {cell})(?: |$)")
        return [number(value) for value in re.findall(cell, pair)]

    return read("Sistema Eléctrico Geotérmica"), read("Producción SEN Total")


def inventory(p: dict[tuple[str, int], str]) -> dict:
    table = p["inventory", 50]
    category = p["inventory", 74]
    method = p["inventory", 75]
    if (
        "1.B.3 Otras emisiones" not in table
        or "Cuadro 3.37. Emisiones fugitivas de CO2" not in category
    ):
        raise ValueError("Geothermal inventory category not found")
    if not all(
        ref in method
        for ref in (
            "Cuadro 3.39.",
            "(ton CO2/GWh)",
            "(3.4)",
            "CENCE para el período 2010-2021",
        )
    ):
        raise ValueError("Method or units not found")
    detailed = one(table, r"^provenientes de la 0 ([\d, ]+)$")
    rounded = one(category, r"^NO ((?:\d+,\d ){6}\d+,\d)$")
    # The uncertainty tables use a different presentation precision for 2021.
    annex = []
    for page in (295, 299):
        row = one(
            p["inventory", page],
            r"^Geotérmica CO2 ((?:\d+,\d+ ){2}(?:\d+,\d+% ){2}\d+,\d+%) ",
        )
        annex.append([number(v.removesuffix("%")) for v in row.split()])
    if annex[0] != annex[1]:
        raise ValueError("The two annex entries disagree")
    previous, current, activity, factor, combined = annex[0]
    _, heading, old = p["prior", 332].partition(
        "Cuadro B.1.6. Datos de actividad de la categoría 1.B.3"
    )
    if not heading:
        raise ValueError("Prior activity table missing")
    old_years = [str(n) for n in range(1994, 2018)]
    if " ".join(old_years) not in old:
        raise ValueError("Unexpected control years")
    historic = {}
    for kind, label in (("flash", "Flash"), ("binary", "Binaria")):
        values = one(old, rf"^Generación {label} (.*)$").split()
        historic[kind] = {
            year: None if value == "NO" else number(value)
            for year, value in zip(old_years, values, strict=True)
            if year in YEARS or year == "2017"
        }
    return {
        "table_3_2_Gg": dict(zip(YEARS, map(number, detailed.split()), strict=True)),
        "table_3_37_Gg": dict(zip(YEARS, map(number, rounded.split()), strict=True)),
        "table_3_39_t_CO2_per_GWh": {
            "flash": number(one(method, r"Plantas de vapor flash (\d+,\d+)$")),
            "binary": number(one(method, r"Plantas de ciclo binario (\d+,\d+)$")),
        },
        "annex_II": {
            "2017_Gg": previous,
            "2021_Gg": current,
            "activity_uncertainty_percent": activity,
            "factor_uncertainty_percent": factor,
            "combined_uncertainty_percent": combined,
        },
        "prior_inventory_table_B_1_6_GWh": historic,
    }


def ice_annual(year: str, page: str) -> dict:
    """Read the ICE Geo block. Earlier reports also list a separate BOT block."""

    def cells(text: str) -> list[str | None]:
        if year in ("2015", "2017"):
            # Earlier tables use a comma as a thousands separator.
            if not all(
                re.fullmatch(r"\d{1,3}(?:,\d{3})*\.\d{3}|-", token)
                for token in text.split()
            ):
                raise ValueError(f"Unexpected generation cells in {text!r}")
            text = text.replace(",", " ").replace(".", ",")
        return generation(text)

    if year == "2019":
        # Poppler can put the first station's label just below its values.
        page = re.sub(
            r"^([0-9 ,\-]+)\nMiravalles I$",
            r"Miravalles I \1",
            page,
            flags=re.MULTILINE,
        )
    rows = {}
    names = STATIONS[:6] if year in ("2015", "2017") else STATIONS
    for name in names:
        rows[name] = cells(one(page, rf"^{re.escape(name)} ([0-9 .,\-]+)$"))
    block = page.split("\nPailas ", 1)[1]
    match = re.search(r"^Subtotal (.+)$", block, re.MULTILINE)
    if not match:
        raise ValueError(f"Missing ICE Geo subtotal in {year}")
    subtotal = cells(match.group(1))

    def compare(values: list[str | None], target: str | None) -> None:
        actual = [Decimal(v) for v in values if v is not None]
        if target is None or abs(sum(actual) - Decimal(target)) > Decimal("0.0005") * (
            len(actual) + 1
        ):
            raise ValueError(f"Check station totals for {year}")

    for series in [*rows.values(), subtotal]:
        compare(series[:-1], series[-1])
    for i, value in enumerate(subtotal):
        compare([series[i] for series in rows.values()], value)
    return {
        "stations_MWh": {k: v[-1] for k, v in rows.items()},
        "ICE_Geo_subtotal_MWh": subtotal[-1],
    }


def operator(p: dict[tuple[str, int], str]) -> dict:
    g1, t1 = grid(p["operator", 8])
    g2, t2 = grid(p["next_report", 8])
    if (g1[1], t1[1]) != (g2[0], t2[0]):
        raise ValueError("The reports disagree on 2021 generation")
    detail = p["operator", 23]
    plates = p["operator", 29]
    rows = {}
    for name in STATIONS:
        cells = generation(one(detail, rf"^{re.escape(name)} ([0-9 ,-]+)$"))
        # Page 29 uses a Roman I for the wellhead and a footnote marker on Pailas II.
        alternate = {
            "Boca de Pozo 1": "Boca de Pozo I",
            "Las Pailas II": "Las Pailas II7",
        }
        label = alternate.get(name, name)
        entry = one(plates, rf"^{re.escape(label)} (\d+ \d{{1,3}} \d{{3}})(?: |$)")
        units, kw = entry.split(" ", 1)
        rows[name] = {
            "units": int(units),
            "nameplate_kW": int(kw.replace(" ", "")),
            "months_MWh": cells[:12],
            "year_MWh": cells[12],
        }
    row_text = one(detail, r"^Geotérmico (.*)$")
    subtotal = generation(row_text)
    if (
        "Subtotal Geotérmico 8 258 840" not in plates
        or f"Subtotal {row_text}" not in detail.splitlines()
    ):
        raise ValueError("Geothermal totals missing")
    total = generation(one(detail, r"^Producción S\.E\.N\. ([0-9 ,-]+)$"))
    return {
        "geothermal_MWh": dict(zip(("2020", "2021"), g1, strict=True)),
        "system_MWh": dict(zip(("2020", "2021"), t1, strict=True)),
        "2021_subtotal_MWh": subtotal,
        "2021_system_MWh": total[-1],
        "2021_stations": rows,
    }


def technology(p: dict[tuple[str, int], str]) -> dict:
    """Check the source passages used for the plant crosswalk in the README."""
    for key, n, phrases in (
        (
            "ice2023",
            5,
            (
                "Las Pailas I unit",
                "combined cycle binary plant",
                "Pailas II unit, a 55 MWe flash plant",
            ),
        ),
        ("ice2026", 4, ("4 flash units and one binary",)),
        (
            "ice2026",
            5,
            (
                "Pailas I unit",
                "combined cycle binary plant",
                "II unit, a 55 MWe flash plant",
            ),
        ),
        (
            "review",
            14,
            (
                "three flash condensing power units",
                "One backpressure unit",
                "and a 55 MW flash plant",
            ),
        ),
    ):
        text = " ".join(p[key, n].split())
        for phrase in phrases:
            if phrase not in text:
                raise ValueError(f"{key} p. {n}: check {phrase!r}")
    table = p["review", 14]
    return {
        label: one(table, rf"^{label} \d+ \d+\.\d+ \d+\.\d+ (\d+\.\d+) \d+\.\d+$")
        for label in ("Flash", "Binary ORC", "Backpressure", "Total")
    }


def collect(folder: Path, download: bool = False) -> dict:
    p = pages(folder, download)
    return {
        "inventory": inventory(p),
        "operator": operator(p),
        "earlier_ICE_generation": {
            str(year): ice_annual(str(year), p[f"operator_{year}", n])
            for year, n in ((2015, 19), (2017, 21), (2019, 20), (2020, 21))
        },
        "review_2021_table_4_GWh": technology(p),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "folder", type=Path, help="Directory containing the PDFs listed in sources.json"
    )
    parser.add_argument(
        "--download",
        action="store_true",
        help="Download missing PDFs and check their hashes",
    )
    parser.add_argument(
        "--output", type=Path, help="Write the extracted data to a new file"
    )
    args = parser.parse_args()
    record = collect(args.folder, args.download)
    if args.output:
        with args.output.open("x", encoding="utf-8") as f:
            f.write(json.dumps(record, indent=2, ensure_ascii=False) + "\n")
    else:
        if record != json.loads(
            (ROOT / "observations.json").read_text(encoding="utf-8")
        ):
            raise ValueError("The extracted records do not match observations.json")
        print("Verified all sources and all observations.")


if __name__ == "__main__":
    main()
