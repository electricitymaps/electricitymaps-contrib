"""Check Irish direct emission factors against annual fuel input and output data."""

import argparse
import csv
import io
from decimal import Decimal
from pathlib import Path

HERE = Path(__file__).resolve().parent
YEARS = range(2017, 2026)
FUEL = ("gas", "coal", "gasoil", "fueloil")
MODES = ("gas", "coal", "oil")
GWH_PER_KTOE = Decimal("11.63")
MILLION = 1_000_000


def read(path):
    with path.open(encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        columns = ["year", *(f"direct_{k}_g_kwh" for k in MODES)]
        for k in FUEL:
            columns += [
                f"gross_{k}_gwh",
                f"input_{k}_ktoe",
                f"seai_{k}_ktoe",
                f"thermal_{k}_g_kwh",
            ]
        columns += [
            f"{sector}_kt_{poll}"
            for sector in ("power_heat", "industries")
            for poll in ("co2", "co2e")
        ]
        columns += [f"metered_{k}_mwh" for k in (*MODES, "distillate")]
        columns += ["moneypoint_verified_t"]
        if reader.fieldnames != columns:
            raise ValueError("Observation columns have changed")
        rows = {}
        for year, raw in zip(YEARS, reader, strict=True):
            if raw.pop("year") != str(year) or None in raw:
                raise ValueError(f"Unexpected record for {year}")
            row = {}
            for k, text in raw.items():
                if (k.startswith("metered_") and year not in range(2020, 2024)) or (
                    "_kt_" in k and year > 2024
                ):
                    if text != "":
                        raise ValueError(f"{year} {k} outside source coverage")
                    continue
                if not text:
                    raise ValueError(f"Missing {year} {k}")
                value = Decimal(text)
                if not value.is_finite() or value <= 0:
                    raise ValueError(f"Invalid {year} {k}")
                row[k] = value
            rows[year] = row
        return rows


def annual(row, factors):
    """Return tonnes. One GWh times one gram per kWh equals one tonne."""
    output = {k: row[f"gross_{k}_gwh"] for k in FUEL}
    output["oil"] = output["gasoil"] + output["fueloil"]
    return {k: output[k] * factors[f"direct_{k}_g_kwh"] for k in MODES}


def combustion(row, source):
    return {
        k: row[f"{source}_{k}_ktoe"] * GWH_PER_KTOE * row[f"thermal_{k}_g_kwh"]
        for k in FUEL
    }


def metered(row, include_distillate):
    if "metered_gas_mwh" not in row:
        return None
    total = sum(row[f"metered_{k}_mwh"] * row[f"direct_{k}_g_kwh"] for k in MODES)
    if include_distillate:
        total += row["metered_distillate_mwh"] * row["direct_oil_g_kwh"]
    # These are interval energies in MWh, with one conversion to GWh.
    return total / 1000 / MILLION


def compare(rows, year):
    row = rows[year]
    scaled = annual(row, row)
    estimated = combustion(row, "input")
    result = {"year": year}
    for k in MODES:
        fuels = (k,) if k != "oil" else ("gasoil", "fueloil")
        result[f"at_direct_{k}_mt"] = scaled[k] / MILLION
        result[f"from_input_{k}_mt"] = sum(estimated[f] for f in fuels) / MILLION
    result["at_direct_mt"] = sum(scaled.values()) / MILLION
    result["from_input_mt"] = sum(estimated.values()) / MILLION
    result["from_seai_mt"] = sum(combustion(row, "seai").values()) / MILLION
    result["gap_mt"] = result["at_direct_mt"] - result["from_input_mt"]
    for k in ("gas", "coal"):
        result[f"gross_eff_{k}_pct"] = (
            100 * row[f"gross_{k}_gwh"] / (row[f"input_{k}_ktoe"] * GWH_PER_KTOE)
        )
        result[f"implied_eff_{k}_pct"] = (
            100 * row[f"thermal_{k}_g_kwh"] / row[f"direct_{k}_g_kwh"]
        )
    for label, other in [("prev", year - 1), ("next", year + 1)]:
        result[f"at_{label}_factors_mt"] = (
            sum(annual(row, rows[other]).values()) / MILLION if other in rows else None
        )
    for k in MODES:
        result[f"vs_prev_{k}_mt"] = (
            (scaled[k] - annual(row, rows[year - 1])[k]) / MILLION
            if year - 1 in rows
            else None
        )
    for k in (
        "power_heat_kt_co2",
        "power_heat_kt_co2e",
        "industries_kt_co2",
        "industries_kt_co2e",
    ):
        result[k.replace("_kt_", "_mt_")] = row[k] / 1000 if k in row else None
    result["metered_mt"] = metered(row, True)
    result["metered_excl_distillate_mt"] = metered(row, False)
    # A station-wide numerator divided by a zonal rate gives a scale check only.
    result["station_equivalent_gwh"] = (
        row["moneypoint_verified_t"] / row["direct_coal_g_kwh"]
    )
    result["station_vs_gross_coal_pct"] = (
        100 * result["station_equivalent_gwh"] / row["gross_coal_gwh"]
    )
    return result


def generate(path):
    rows = read(path)
    records = [compare(rows, y) for y in YEARS]
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=list(records[0]), lineterminator="\n")
    writer.writeheader()
    for record in records:
        writer.writerow(
            {k: f"{v:.6f}" if isinstance(v, Decimal) else v for k, v in record.items()}
        )
    return stream.getvalue().encode()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--observations", type=Path, default=HERE / "observations.csv")
    parser.add_argument(
        "--output",
        type=Path,
        help="Write a new CSV instead of checking the archived table",
    )
    args = parser.parse_args()
    raw = generate(args.observations)
    if args.output:
        with args.output.open("xb") as handle:
            handle.write(raw)
    elif raw != (HERE / "annual.csv").read_bytes():
        raise SystemExit("The archived table does not match the calculations")
    else:
        print("All nine years match annual.csv.")


if __name__ == "__main__":
    main()
