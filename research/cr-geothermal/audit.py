"""Test the published calculation for Costa Rican geothermal generation.

The arithmetic uses decimal strings as printed. A Gg is 1,000 tonnes.
One tonne per GWh has the same numerical value as one gram per kWh.
"""

from __future__ import annotations

import argparse
import json
from decimal import Decimal as D
from pathlib import Path

ROOT = Path(__file__).resolve().parent
FLASH = ("Miravalles I", "Miravalles II", "Miravalles III", "Las Pailas II")
OTHER = ("Boca de Pozo 1", "Miravalles V", "Pailas")
MILLION = D(1000000)


def margin(x: D) -> D:
    """Allow half a unit in the last displayed decimal place."""
    return D("0.5").scaleb(x.as_tuple().exponent)


def reconcile(values: list[D], total: D) -> D:
    residual = sum(values) - total
    if abs(residual) > sum(map(margin, values)) + margin(total):
        raise ValueError(f"Sum differs from {total} by {residual}")
    return residual


def intensity(gg: D, mwh: D) -> D:
    if gg < 0 or mwh <= 0:
        raise ValueError("Expected nonnegative emissions and positive generation")
    return (gg * MILLION / mwh).quantize(D("0.00000001"))


def check_generation(operator: dict) -> tuple[dict, dict]:
    rows = operator["2021_stations"]
    if set(rows) != set(FLASH + OTHER):
        raise ValueError(
            "Verify the station names before applying the technology mapping"
        )
    if (
        sum(r["units"] for r in rows.values()) != 8
        or sum(r["nameplate_kW"] for r in rows.values()) != 258840
    ):
        raise ValueError("Nameplate totals differ from the operator register")
    monthly = {}
    annual = {}
    differences = {}
    for name, row in rows.items():
        # A dash contributes nothing to the printed total. Preserve it in observations.
        monthly[name] = [D(v) if v is not None else None for v in row["months_MWh"]]
        if len(monthly[name]) != 12:
            raise ValueError("Expected twelve months")
        values = [v for v in monthly[name] if v is not None]
        annual[name] = D(row["year_MWh"])
        if any(v < 0 for v in values) or annual[name] <= 0:
            raise ValueError("Invalid generation")
        differences[name] = reconcile(values, annual[name])
    totals = list(map(D, operator["2021_subtotal_MWh"]))
    if len(totals) != 13:
        raise ValueError("Expected twelve subtotals and an annual total")
    months = []
    for i, total in enumerate(totals[:-1]):
        amounts = [row[i] for row in monthly.values() if row[i] is not None]
        months.append(reconcile(amounts, total))
    reference = D(operator["geothermal_MWh"]["2021"])
    return annual, {
        "months_minus_year": differences,
        "stations_minus_monthly_subtotals": months,
        "months_minus_annual_subtotal": reconcile(totals[:-1], totals[-1]),
        "stations_minus_annual_subtotal": reconcile(list(annual.values()), totals[-1]),
        "stations_minus_national_geothermal": reconcile(
            list(annual.values()), reference
        ),
        "system_minus_national_total": reconcile(
            [D(operator["2021_system_MWh"])], D(operator["system_MWh"]["2021"])
        ),
    }


def controls(old: dict, reported: dict, flash: D, binary: D) -> dict:
    """Use the six common historical years and the displayed factors."""
    out = {}
    for year in ("1995", "2000", "2005", "2010", "2015", "2017"):
        activity = D(old["flash"][year])
        terms = [(activity, flash)]
        value = old["binary"][year]
        if value is not None:
            terms.append((D(value), binary))
        expected = sum(gwh * rate for gwh, rate in terms) / 1000
        target = reported[year]
        allowance = (
            margin(target) + sum(margin(gwh) * rate for gwh, rate in terms) / 1000
        )
        out[year] = {
            "calculated_Gg": expected,
            "reported_Gg": target,
            "rounding_allowance_Gg": allowance,
            "consistent_at_printed_precision": abs(expected - target) <= allowance,
        }
    return out


def compare_stations(
    obs: dict, annual: dict, reported: dict, flash: D, binary: D
) -> dict:
    """Test a possible grouping against two years with published activity data."""
    earlier = obs["earlier_ICE_generation"]
    history = obs["inventory"]["prior_inventory_table_B_1_6_GWh"]
    out = {}
    for year in ("2015", "2017", "2019", "2020", "2021"):
        baseline = year in ("2015", "2017")
        if year == "2021":
            rows = annual
        else:
            record = earlier[year]
            rows = {k: D(v) for k, v in record["stations_MWh"].items()}
            expected = set(FLASH + OTHER)
            if baseline:
                expected.remove("Las Pailas II")
            if set(rows) != expected or min(rows.values()) < 0:
                raise ValueError(f"Unexpected ICE station rows for {year}")
            total = D(record["ICE_Geo_subtotal_MWh"])
            reconcile(list(rows.values()), total)
            if year == "2020":
                reconcile([total], D(obs["operator"]["geothermal_MWh"][year]))

        # Keep the older grouping fixed. The wellhead is in this comparison
        # only, never in the independent four-station flash subtotal.
        first = sum(
            rows[k]
            for k in (
                "Miravalles I",
                "Miravalles II",
                "Miravalles III",
                "Boca de Pozo 1",
            )
        )
        pailas = rows["Pailas"]
        check = {
            "older_group_MWh": first,
            "Pailas_I_MWh": pailas,
        }
        if baseline:
            for key, value in (("flash", first), ("binary", pailas)):
                printed = D(history[key][year])
                check[f"matches_{key}_activity"] = (value / 1000).quantize(
                    printed
                ) == printed
        else:
            extra = rows["Las Pailas II"]
            base = (first * flash + pailas * binary) / MILLION
            higher = base + extra * flash / MILLION
            lower = base + extra * binary / MILLION
            four = sum(rows[name] for name in FLASH) * flash / MILLION
            check.update(
                {
                    "Pailas_II_MWh": extra,
                    "four_flash_only_Gg": four,
                    "Pailas_II_at_flash_rate_Gg": higher,
                    "Pailas_II_at_binary_rate_Gg": lower,
                    "difference_between_scenarios_Gg": higher - lower,
                }
            )
            if year in reported:
                check["four_flash_minus_inventory_Gg"] = four - reported[year]
                check["binary_scenario_minus_inventory_Gg"] = lower - reported[year]
        out[year] = check
    return out


def analyze(obs: dict) -> dict:
    inv = obs["inventory"]
    op = obs["operator"]
    annual, residuals = check_generation(op)
    reported = {y: D(v) for y, v in inv["table_3_2_Gg"].items()}
    for y, num in inv["table_3_37_Gg"].items():
        reconcile([reported[y]], D(num))
    annex = inv["annex_II"]
    reported["2017"] = D(annex["2017_Gg"])
    if D(annex["2021_Gg"]) != D(inv["table_3_37_Gg"]["2021"]):
        raise ValueError("Check the rounded 2021 inventory entry against Annex II")
    rates = inv["table_3_39_t_CO2_per_GWh"]
    flash, binary = D(rates["flash"]), D(rates["binary"])
    if flash <= binary or binary < 0:
        raise ValueError("Check the order of the technology factors")
    national = {}
    for y in ("2020", "2021"):
        mwh = D(op["geothermal_MWh"][y])
        national[y] = {
            "geothermal_MWh": mwh,
            "reported_Gg": reported[y],
            "implied_g_CO2_per_geothermal_kWh": intensity(reported[y], mwh),
            "contribution_g_CO2_per_system_kWh": intensity(
                reported[y], D(op["system_MWh"][y])
            ),
        }
    generation = sum(annual[k] for k in FLASH)
    subtotal = generation * flash / MILLION
    total = reported["2021"]
    # All other rows are omitted, including the wellhead unit.
    least_output = sum(annual[k] - margin(annual[k]) for k in FLASH)
    least_subtotal = least_output * (flash - margin(flash)) / MILLION
    greatest_inventory = total + margin(total)
    review = {k: D(v) for k, v in obs["review_2021_table_4_GWh"].items()}
    reconcile(
        [review[k] for k in ("Flash", "Binary ORC", "Backpressure")], review["Total"]
    )
    return {
        "inventory_ratios": national,
        "inventory_uncertainty_percent": {
            key.removesuffix("_uncertainty_percent"): D(v)
            for key, v in annex.items()
            if key.endswith("_uncertainty_percent")
        },
        "operator_rounding_residuals_MWh": residuals,
        "prior_activity_check": controls(
            inv["prior_inventory_table_B_1_6_GWh"], reported, flash, binary
        ),
        "station_grouping_check": compare_stations(
            obs, annual, reported, flash, binary
        ),
        "four_flash_rows_2021": {
            "included_MWh": {name: annual[name] for name in FLASH},
            "excluded_MWh": {name: annual[name] for name in OTHER},
            "generation_MWh": generation,
            "applied_t_CO2_per_GWh": flash,
            "conditional_subtotal_Gg": subtotal,
            "subtotal_minus_inventory_Gg": subtotal - total,
            "minimum_gap_under_display_rounding_Gg": least_subtotal
            - greatest_inventory,
            "conditional_g_CO2_per_geothermal_kWh": intensity(
                subtotal, national["2021"]["geothermal_MWh"]
            ),
            "upper_rate_if_all_reported_CO2_assigned_to_four_g_per_kWh": intensity(
                total, generation
            ),
        },
        "review_table_4_cross_check": {
            "flash_GWh": review["Flash"],
            "flash_only_Gg_at_inventory_rate": review["Flash"] * flash / 1000,
            "total_GWh": review["Total"],
            "operator_minus_review_flash_GWh": generation / 1000 - review["Flash"],
            "operator_minus_review_total_GWh": national["2021"]["geothermal_MWh"] / 1000
            - review["Total"],
        },
    }


def sensitivity(repo: Path, result: dict) -> dict:
    """Read the repository's fallback shares without editing the configuration."""
    import yaml

    def config(path: str) -> dict:
        return yaml.load(
            (repo / path).read_text(encoding="utf-8"), Loader=yaml.BaseLoader
        )

    default = config("config/defaults.yaml")["emissionFactors"]
    cr = config("config/zones/CR.yaml")
    for basis in ("direct", "lifecycle"):
        if "geothermal" in cr["emissionFactors"][basis]:
            raise ValueError(
                f"Review the CR {basis} override before using the defaults"
            )
    now = D(default["direct"]["geothermal"]["value"])
    trial = result["inventory_ratios"]["2021"][
        "implied_g_CO2_per_geothermal_kWh"
    ].quantize(D("0.01"))
    shares = {
        row["datetime"]: D(row["value"]["geothermal"])
        for row in cr["fallbackZoneMixes"]["powerOriginRatios"]
    }
    rows = {}
    for day in ("2021-01-01", "2024-01-01"):
        ratio = shares[day]
        if not 0 <= ratio <= 1:
            raise ValueError(f"Invalid share for {day}")
        rows[day] = {
            "geothermal_share": ratio,
            "illustrative_change_g_per_mix_kWh": (trial - now) * ratio,
        }
    return {
        "direct_default": now,
        "lifecycle_default": D(default["lifecycle"]["geothermal"]["value"]),
        "illustrative_direct_value": trial,
        "fallback_mix_only": rows,
    }


def main() -> None:
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument(
        "--repository",
        type=Path,
        help="Check the fallback mix at this repository root (requires PyYAML)",
    )
    cli.add_argument("--observations", type=Path, default=ROOT / "observations.json")
    cli.add_argument(
        "--output", type=Path, help="Write the results to a new file instead of stdout"
    )
    args = cli.parse_args()
    result = analyze(json.loads(args.observations.read_text(encoding="utf-8")))
    if args.repository:
        result["sensitivity_only"] = sensitivity(args.repository, result)
    text = json.dumps(result, indent=2, default=str, ensure_ascii=False) + "\n"
    if args.output:
        with args.output.open("x", encoding="utf-8") as f:
            f.write(text)
    else:
        print(text, end="")


if __name__ == "__main__":
    main()
