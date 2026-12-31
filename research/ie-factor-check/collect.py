"""Rebuild the Irish annual observations from the files listed in sources.json."""

import argparse
import calendar
import csv
import hashlib
import json
import math
from datetime import date, timedelta
from pathlib import Path
from urllib.error import URLError
from urllib.parse import urlparse
from urllib.request import Request, urlopen

from openpyxl import load_workbook
from ruamel.yaml import YAML

HERE = Path(__file__).resolve().parent
YEARS = range(2017, 2026)
MEG_YEARS = range(2020, 2024)
FUEL_CODES = {
    "gas": "G3000",
    "coal": "C0129",
    "gasoil": "O4671XR5220B",
    "fueloil": "O4680",
}
GROSS = "GEP_MAPE"
THERMAL = "TI_EHG_MAPE_E"


def require(condition, label):
    if not condition:
        raise ValueError(f"Unexpected source data for {label}")


def verify_file(raw, spec, name):
    require(len(raw) == spec["bytes"], name + " length")
    require(hashlib.sha256(raw).hexdigest() == spec["sha256"], name + " revision")


def sources(folder, download):
    specs = json.loads((HERE / "sources.json").read_bytes())
    if download:
        folder.mkdir(parents=True, exist_ok=True)
    for name, spec in specs.items():
        require(Path(name).name == name and name not in {".", ".."}, name)
        target = folder / name
        if download and not target.exists():
            url = spec["url"]
            require(urlparse(url).scheme == "https", name)
            request = Request(
                url,
                headers={
                    "User-Agent": "IE-factor-check/1.0 (public annual electricity research)"
                },
            )
            try:
                with urlopen(request, timeout=90) as response:
                    raw = response.read(spec["bytes"] + 1)
            except URLError as exc:
                raise RuntimeError(f"Could not fetch {name} from {url}: {exc}") from exc
            verify_file(raw, spec, name)
            with target.open("xb") as handle:
                handle.write(raw)
        verify_file(target.read_bytes(), spec, name)


def labels(dataset, field):
    """Use JSON-stat coordinates, including publishers that provide a code-to-position map."""
    index = dataset["dimension"][field]["category"]["index"]
    if isinstance(index, dict):
        require(sorted(index.values()) == list(range(len(index))), field)
        return sorted(index, key=index.get)
    require(isinstance(index, list) and len(index) == len(set(index)), field)
    return index


def eurostat(path, table):
    dataset = json.loads(path.read_bytes())
    require(dataset["extension"]["id"] == table, table)
    axes = {name: labels(dataset, name) for name in dataset["id"]}
    require([len(values) for values in axes.values()] == dataset["size"], table)
    require(axes["geo"] == ["IE"] and axes["freq"] == ["A"], table)

    def cell(year, **selection):
        position = 0
        coordinates = dict(selection, geo="IE", freq="A", time=str(year))
        require(coordinates.keys() == axes.keys(), coordinates)
        for dim, codes in axes.items():
            position = position * len(codes) + codes.index(coordinates[dim])
        key = str(position)
        value = dataset["value"].get(key)
        require(
            dataset.get("status", {}).get(key) is None, (table, coordinates, "flag")
        )
        require(
            isinstance(value, (float, int)) and math.isfinite(value) and value >= 0,
            (table, coordinates),
        )
        return value

    return cell


def intervals(row, day, code):
    # Only the two skipped slots on 26 March 2023 are null for these four fuels.
    absent = [i for i, v in enumerate(row) if v is None]
    require(
        len(row) == 49 and absent == ([2, 3] if day == "2023M03D26" else []),
        (day, code),
    )
    reported = [v for v in row[:-1] if v is not None]
    require(all(math.isfinite(v) for v in reported), (day, code))
    # 48 half-hour readings and their daily total can each round by 0.00005 MWh.
    difference = math.fsum(reported) - row[-1]
    require(
        abs(difference) <= (len(reported) + 1) * 0.00005 + 1e-8, (day, code, difference)
    )
    return reported


def metered(path):
    """Keep daily totals as a separate control. CSO reports energy for each half hour."""
    d = json.loads(path.read_bytes())
    require(d["extension"]["matrix"] == "MEG01" and d["extension"]["official"], "MEG01")
    require(
        d["id"] == ["STATISTIC", "TLIST(D1)", "C04199V04971", "C04200V04972"], d["id"]
    )
    statistic, days, slots, fuels = [labels(d, k) for k in d["id"]]
    require(
        statistic == ["MEG01C01"] and d["size"] == [1, len(days), 49, len(fuels)],
        "MEG01 dimensions",
    )
    unit = d["dimension"]["STATISTIC"]["category"]["unit"]["MEG01C01"]
    require(unit["label"] == "Megawatt hours" and unit["decimals"] == 4, unit)
    require(slots == [str(t) for t in range(100, 580, 10)] + ["-"], "half-hour codes")
    names = {"gas": "140", "coal": "120", "oil": "160", "distillate": "130"}
    categories = d["dimension"]["C04200V04972"]["category"]["label"]
    require(
        all(categories[code].lower() == label for label, code in names.items()), "fuels"
    )
    values = d["value"]
    require(len(values) == math.prod(d["size"]) and len(days) == 1461, "MEG01 coverage")
    annual = {y: {k: [] for k in names} for y in MEG_YEARS}
    for i, day in enumerate(days):
        when = date(2020, 1, 1) + timedelta(days=i)
        require(day == when.strftime("%YM%mD%d"), day)
        for label, code in names.items():
            start = i * 49 * len(fuels) + fuels.index(code)
            row = values[start : start + 49 * len(fuels) : len(fuels)]
            annual[when.year][label].extend(intervals(row, day, code))
    for year, group in annual.items():
        for label, readings in group.items():
            require(
                len(readings)
                == (365 + calendar.isleap(year)) * 48 - (2 if year == 2023 else 0),
                (year, label),
            )
            group[label] = round(math.fsum(readings), 4)
    return annual


def repo_factors(path):
    direct = YAML(typ="safe").load(path.read_text(encoding="utf-8"))["emissionFactors"][
        "direct"
    ]
    result = {}
    for key in ("gas", "coal", "oil"):
        values = direct[key]
        require([r["datetime"] for r in values] == [f"{y}-01-01" for y in YEARS], key)
        require(
            [r["source"] for r in values]
            == [f"EU-ETS 2025, ENTSO-E {y}" for y in YEARS],
            key,
        )
        result[key] = {y: r["value"] for y, r in zip(YEARS, values, strict=True)}
    return result


def thermal_factors(path):
    fuels = {
        "gas": "Natural gas (NCV)",
        "coal": "Bituminous coal",
        "gasoil": "Diesel / gasoil (100% petroleum)",
        "fueloil": "Residual fuel oil / fuel oil",
    }
    book = load_workbook(path, read_only=True, data_only=True, keep_links=False)
    try:
        table = book["Emission factors timeseries"]
        data = list(table.iter_rows(min_row=21, max_row=61, values_only=True))
        require(list(data[0][21:30]) == list(YEARS), "SEAI years")
        factors = {}
        for name, label in fuels.items():
            (row,) = [r for r in data if r[1] == label and r[2] == "gCO2/kWh"]
            factors[name] = dict(zip(YEARS, row[21:30], strict=True))
        return factors
    finally:
        book.close()


def national_inputs(path):
    labels = {
        "gas": "Natural Gas",
        "coal": "Bituminous Coal",
        "gasoil": "Gasoil / Diesel /DERV",
        "fueloil": "Fueloil",
    }
    book = load_workbook(path, read_only=True, data_only=True, keep_links=False)
    try:
        inputs = {}
        for year in YEARS:
            rows = list(book[str(year)].iter_rows(max_row=10, values_only=True))
            header = [v.strip() if isinstance(v, str) else v for v in rows[0]]
            require(" ".join(header[0].split()) == f"{year} Units = ktoe", header[0])
            require(rows[9][0].strip() == "Public Thermal Power Plants (Input)", year)
            inputs[year] = {k: rows[9][header.index(v)] for k, v in labels.items()}
        return inputs
    finally:
        book.close()


def moneypoint(path, edition):
    """Match one stationary installation, avoiding aircraft, ships and CH fields."""
    book = load_workbook(path, read_only=True, data_only=True, keep_links=False)
    try:
        rows = book["data"].iter_rows(values_only=True)
        header = next(r for r in rows if "REGISTRY_CODE" in r)
        registry, unit, activity, account, name = [
            header.index(field)
            for field in (
                "REGISTRY_CODE",
                "INSTALLATION_IDENTIFIER",
                "MAIN_ACTIVITY_TYPE_CODE",
                "ACCOUNT_TYPE",
                "INSTALLATION_NAME",
            )
        ]
        # The 2024 workbook spells "HOLDING" as "HOLDINIG".
        spelling = {
            2024: "OPERATOR HOLDINIG ACCOUNT",
            2025: "OPERATOR HOLDING ACCOUNT",
        }[edition]
        matches = [
            r
            for r in rows
            if r[registry] == "IE" and str(r[unit]) == "54" and r[account] == spelling
        ]
        require(len(matches) == 1, (edition, len(matches)))
        row = matches[0]
        require(
            str(row[activity]) == "20"
            and row[name] == "ESB Moneypoint Generating Station",
            row[name],
        )
        emitted = {}
        for year in YEARS:
            if year <= edition:
                column = f"VERIFIED_EMISSIONS_{year}"
                require(header.count(column) == 1, column)
                value = float(row[header.index(column)])
                require(value.is_integer() and value > 0, column)
                emitted[year] = int(value)
        return emitted
    finally:
        book.close()


def fuel_cells(get, year, flow, unit):
    def lookup(code):
        return get(year, nrg_bal=flow, siec=code, unit=unit)

    data = {k: lookup(code) for k, code in FUEL_CODES.items()}
    require(data["coal"] == lookup("C0000X0350-0370"), (year, flow, "solid fuels"))
    require(
        abs(data["gasoil"] + data["fueloil"] - lookup("O4000XBIO")) <= 0.00101,
        (year, flow, "oil products"),
    )
    return data


def collect(folder):
    direct = repo_factors(folder / "IE.yaml")
    gross = eurostat(folder / "ie-output.json", "NRG_BAL_PEH")
    inputs = eurostat(folder / "ie-balance.json", "NRG_BAL_C")
    inventory = eurostat(folder / "ie-air.json", "ENV_AIR_GGE")
    seai = thermal_factors(folder / "factors.xlsx")
    national = national_inputs(folder / "balance.xlsx")
    meg = metered(folder / "meg01.json")
    station = moneypoint(folder / "ets-25.xlsx", 2025)
    prior = moneypoint(folder / "ets-24.xlsx", 2024)
    require(prior == {y: station[y] for y in YEARS if y <= 2024}, "registry overlap")

    for year in YEARS:
        row = {"year": year}
        for fuel in direct:
            row[f"direct_{fuel}_g_kwh"] = direct[fuel][year]
        output = fuel_cells(gross, year, GROSS, "GWH")
        heat = fuel_cells(inputs, year, THERMAL, "KTOE")
        for fuel in FUEL_CODES:
            row[f"gross_{fuel}_gwh"] = output[fuel]
            row[f"input_{fuel}_ktoe"] = heat[fuel]
            row[f"seai_{fuel}_ktoe"] = round(national[year][fuel], 9)
            row[f"thermal_{fuel}_g_kwh"] = round(seai[fuel][year], 9)
        for section, code in [("power_heat", "CRF1A1A"), ("industries", "CRF1A1")]:
            for poll, gas in [("CO2", "co2"), ("GHG", "co2e")]:
                row[f"{section}_kt_{gas}"] = (
                    inventory(year, airpol=poll, src_crf=code, unit="THS_T")
                    if year <= 2024
                    else None
                )
        for fuel in ("gas", "coal", "oil", "distillate"):
            row[f"metered_{fuel}_mwh"] = meg.get(year, {}).get(fuel)
        row["moneypoint_verified_t"] = station[year]
        yield row


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "folder", type=Path, help="Source directory outside the repository"
    )
    parser.add_argument(
        "--download",
        action="store_true",
        help="Fetch missing originals and check their sizes and hashes",
    )
    parser.add_argument(
        "--output",
        type=Path,
        required=True,
        help="Path to write the rebuilt annual observations",
    )
    args = parser.parse_args()
    sources(args.folder, args.download)
    result = list(collect(args.folder))
    with args.output.open("x", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(result[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(result)


if __name__ == "__main__":
    main()
