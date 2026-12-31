"""Cross-check the 2022 Irish total using only the public impact tables in #8820."""

import csv
import hashlib
import io
import json
from decimal import Decimal
from pathlib import Path
from urllib.request import urlopen

HERE = Path(__file__).resolve().parent
TOTALS = "ci_impact_over_5pct.csv"
DRIVERS = "ci_impact_drivers.csv"
HALF = Decimal("0.005")
MILLION = 1_000_000
FUELS = ("gas", "coal", "oil")


def supplied(name):
    spec = json.loads((HERE / "sources.json").read_text(encoding="utf-8"))[name]
    if not spec["url"].startswith(
        "https://gist.githubusercontent.com/PaulRoms/050244bcd9f230c7fc13b03f7f676ea9/raw/"
    ):
        raise ValueError("Unexpected source URL")
    with urlopen(spec["url"], timeout=45) as response:
        data = response.read(spec["bytes"] + 1)
    if len(data) != spec["bytes"] or hashlib.sha256(data).hexdigest() != spec["sha256"]:
        raise ValueError(f"Source revision changed for {name}")
    return data


def published(read):
    """Keep only IE records. The totals table selects changes over five percent."""

    def rows(name):
        for row in csv.DictReader(io.StringIO(read(name).decode("utf-8"))):
            if row["zone"] == "IE":
                yield row

    items = []
    for row in rows(TOTALS):
        values = {
            k: Decimal(row[k])
            for k in [
                "total_gwh",
                "ci_old_direct",
                "ci_new_direct",
                "delta_direct",
                "delta_lifecycle",
            ]
        }
        for kind in ["direct", "lifecycle"]:
            residual = (
                Decimal(row[f"ci_new_{kind}"])
                - Decimal(row[f"ci_old_{kind}"])
                - values[f"delta_{kind}"]
            )
            if abs(residual) > 3 * HALF:
                raise ValueError(f"Inconsistent {kind} change")
        items.append({"year": int(row["year"]), **values})
    if [r["year"] for r in items] != list(range(2017, 2023)):
        raise ValueError("Check the coverage of the impact table")
    modes = {}
    for row in rows(DRIVERS):
        if row["year"] == "2022":
            key = row["mode"]
            if key in modes:
                raise ValueError(f"Duplicate {key}")
            modes[key] = tuple(
                Decimal(row[k])
                for k in ("old_lifecycle", "new_lifecycle", "contribution_lifecycle")
            )
    if set(modes) != set(FUELS):
        raise ValueError("Unexpected 2022 modes")
    return items, modes


def exposure(total, old, new, contribution):
    """Bound an impact weight times total GWh, assuming nearest 0.01 rounding."""
    delta = new - old
    if total <= HALF or contribution <= HALF or delta <= 2 * HALF:
        raise ValueError("Expected positive 2022 contributions and factor changes")
    return (
        (total - HALF) * (contribution - HALF) / (delta + 2 * HALF),
        total * contribution / delta,
        (total + HALF) * (contribution + HALF) / (delta - 2 * HALF),
    )


def tonnes(year):
    return tuple(year["total_gwh"] * year[f"ci_{key}_direct"] for key in ("old", "new"))


def describe(rows, modes):
    subject = rows[-1]
    if abs(sum(m[2] for m in modes.values()) - subject["delta_lifecycle"]) > 4 * HALF:
        raise ValueError("The 2022 contributions do not sum to the lifecycle change")
    print("IE     Output (GWh)   Old direct (Mt)   New direct (Mt)")
    for row in rows:
        before, after = tonnes(row)
        print(
            f"{row['year']}   {row['total_gwh']:11.2f}   {before / MILLION:15.4f}   {after / MILLION:15.4f}"
        )
    print(
        "The 2022 change in g/kWh is",
        subject["delta_direct"],
        "direct and",
        subject["delta_lifecycle"],
        "lifecycle.",
    )
    print("Approximate 2022 output used for impact weighting (GWh)")
    for fuel in FUELS:
        low, center, high = exposure(subject["total_gwh"], *modes[fuel])
        print(f"{fuel:>5}   {center:9.2f}   (rounding range {low:.2f} to {high:.2f})")


if __name__ == "__main__":
    describe(*published(supplied))
