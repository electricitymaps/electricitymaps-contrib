# SPDX-License-Identifier: AGPL-3.0-or-later
"""Derive all tables from public files and compare with the archived snapshot."""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
from pathlib import Path

import australia
import batteries
import hydro
import integrate
import sources

HERE = Path(__file__).resolve().parent


def json_bytes(obj):
    return (json.dumps(obj, allow_nan=False, indent=2, sort_keys=True) + "\n").encode()


def table(rows):
    buf = io.StringIO(newline="")
    writer = csv.DictWriter(buf, fieldnames=list(rows[0]), lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return buf.getvalue().encode("utf-8")


def derive(folder):
    inputs = sources.manifest(folder)
    records = [batteries.read(folder, day) for day in sources.CA_DAYS]
    coverage = [d.coverage() for d in records]
    integration = [
        integrate.metrics(d, *spec)
        for d in records
        if d.comparable
        for spec in integrate.models()
    ]
    hydro_years, latest = hydro.summarize(folder)
    result = {
        "source-files.json": json_bytes(inputs),
        "dispatch-intervals.csv": table(australia.summarize(folder)),
        "hydro-annual.csv": table(hydro_years),
        "hydro-latest.csv": table(latest),
        "battery-coverage.csv": table(coverage),
        "battery-comparisons.csv": table(integration),
        "battery-sensitivity.csv": table(integrate.summaries(integration)),
    }
    result["digests.json"] = json_bytes(
        {name: hashlib.sha256(raw).hexdigest() for name, raw in result.items()}
    )
    return result


def compare(folder, data):
    rebuilt = derive(folder)
    for name, raw in rebuilt.items():
        if raw != (data / name).read_bytes():
            raise ValueError(f"Difference in {name}. Check for source revisions.")
    print("Matched all tables and source checksums.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inputs", type=Path)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--output", type=Path, help="Write to a new folder")
    action.add_argument("--compare", type=Path, help="Compare to an existing result")
    args = parser.parse_args()
    if args.output:
        payload = derive(args.inputs)
        args.output.mkdir()
        for name, raw in payload.items():
            (args.output / name).write_bytes(raw)
            print(name, len(raw))
    else:
        compare(args.inputs, args.compare)
