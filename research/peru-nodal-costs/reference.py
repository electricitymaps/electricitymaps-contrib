"""Print an experimental equal-name mean only on the full November roster."""

from __future__ import annotations

import argparse
import csv
import sys
from datetime import datetime
from pathlib import Path
from statistics import fmean

from analysis import Panel, collapse
from reader import STEP, expected, read
from sources import SOURCES

ROSTERS = Path(__file__).resolve().parent / "data" / "rosters.csv"


def fixed_roster() -> frozenset[str]:
    with ROSTERS.open(encoding="utf-8", newline="") as f:
        names = [
            row["name"] for row in csv.DictReader(f) if row["source"] == "nov-final"
        ]
    if len(names) != len(set(names)) or len(names) != 86:
        raise ValueError("Unexpected November reference roster")
    return frozenset(names)


def indicators(
    source: str,
    panel: Panel,
    schedule: list[datetime],
    required: frozenset[str],
) -> list[dict]:
    """Do not substitute a partial panel or combine stages within one series."""
    if (
        not required
        or not schedule
        or schedule != sorted(set(schedule))
        or set(panel).difference(schedule)
    ):
        raise ValueError("Missing roster or invalid calendar")
    rows = []
    for t in schedule:
        entry = panel.get(t)
        observed = entry.by_name if entry else {}
        missing = required.difference(observed)
        extra = observed.keys() - required
        mean = ""
        if not entry:
            status = "missing_interval"
        elif missing or extra:
            status = "different_roster"
        elif entry.rows != len(observed):
            status = "repeated_name"
        else:
            status = "complete"
            mean = f"{fmean(observed[name] for name in sorted(required)):.9f}"
        rows.append(
            {
                "source": source,
                "start": t.isoformat(),
                "end_exclusive": (t + STEP).isoformat(),
                "required_names": len(required),
                "present_names": len(observed),
                "missing_names": len(missing),
                "extra_names": len(extra),
                "status": status,
                "experimental_mean_pen_per_mwh": mean,
            }
        )
    return rows


def main() -> None:
    files = {s.name: s for s in SOURCES if s.kind in {"daily", "revised", "bulk"}}
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("file", choices=sorted(files))
    args = parser.parse_args()
    source = files[args.file]
    blob = (args.directory / source.name).read_bytes()
    sample = read(blob, source)
    panel = {t: collapse(rows) for t, rows in sample.items()}
    rows = indicators(
        source.name, panel, expected(source.first, source.last), fixed_roster()
    )
    writer = csv.DictWriter(sys.stdout, fieldnames=rows[0], lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)


if __name__ == "__main__":
    main()
