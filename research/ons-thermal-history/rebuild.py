# SPDX-License-Identifier: AGPL-3.0-or-later
"""Reconstruct the published study in a separate directory and check for drift."""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
PUBLISHED = HERE / "data"


def stage(tool, *args):
    print(f"\nRunning {tool}", flush=True)
    subprocess.run(
        [sys.executable, "-B", str(HERE / (tool + ".py")), *args], check=True
    )


def compare_resources(expected, current):
    def receipts(records):
        return {(r["kind"], r["key"]): r["sha256"] for r in records}

    old = receipts(expected)
    new = receipts(current)
    if len(old) != len(expected) or len(new) != len(current):
        raise ValueError("Duplicate source receipts")
    changed = sorted(key for key in set(old) | set(new) if old.get(key) != new.get(key))
    if changed:
        raise ValueError(
            f"Source files differ from the captured study. Check revisions before mixing results. Changed resources {changed}"
        )


def run(work, raw, refresh_csv):
    dest = work / "tables"
    if dest.exists():
        raise FileExistsError(
            "Choose a fresh output directory. The tables folder already exists."
        )
    work.mkdir(parents=True, exist_ok=True)
    cache = raw if raw else work / "raw"
    args = ["--cache", cache]
    if not raw:
        args.append("--save")
    stage("collect", work / "reduced", *args)
    stage("aggregate", work / "reduced", dest)
    compare_resources(
        json.loads((PUBLISHED / "inputs.json").read_bytes()),
        json.loads((dest / "inputs.json").read_bytes()),
    )
    stage("summarize", dest)
    stage("boundaries", dest, work / "units", "--cache", cache)
    stage("boundary_summary", dest)
    stage("residuals", dest)
    for prog, prefix in [("csv_check", "csv-"), ("fuel_check", "fuel-check-")]:
        saved = sorted(PUBLISHED.glob(prefix + "*.json"))
        if refresh_csv:
            stage(prog, dest, *(path.stem[len(prefix) :] for path in saved))
            for path in saved:
                original = json.loads(path.read_bytes())
                current = json.loads((dest / path.name).read_bytes())
                if original != current:
                    raise ValueError("CSV receipt or values changed for " + path.name)
        else:
            for path in saved:
                shutil.copyfile(path, dest / path.name)
    stage("nameplates", dest, "--cache", cache)
    reg = json.loads((PUBLISHED / "register-check.json").read_bytes())
    current = json.loads((dest / "register-check.json").read_bytes())
    if current["cases"] != reg["cases"] or any(
        current["registers"][key]["sha256"] != r["sha256"]
        for key, r in reg["registers"].items()
    ):
        raise ValueError(
            "A register snapshot has changed. Compare data/register-check.json before continuing."
        )
    stage("replay", dest)
    print("Rebuilt", dest)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("work", type=Path)
    p.add_argument(
        "--cache", type=Path, help="Optional previously saved source directory"
    )
    p.add_argument(
        "--also-csv",
        action="store_true",
        help="Download and parse the independent CSV sources as well",
    )
    args = p.parse_args()
    run(
        args.work.resolve(), args.cache.resolve() if args.cache else None, args.also_csv
    )
