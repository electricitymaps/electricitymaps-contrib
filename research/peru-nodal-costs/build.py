"""Build the comparison tables locally from a private COES download directory."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

from analysis import Panel, collapse, compare, digest, overview
from reader import Sample, expected, index_slots, read
from sources import SOURCES, form_for

PAIRS = [
    ("nov-fortnight", "nov-preliminary"),
    ("nov-preliminary", "nov-final"),
    ("nov-bulk", "nov-final"),
    ("dec-bulk", "dec-fortnight"),
    ("day-bulk", "day-ieod"),
    ("day-bulk", "day-all"),
    ("day-0030", "day-ieod"),
    ("day-1430", "day-ieod"),
    ("day-2359", "day-ieod"),
]
BULK = ("nov-bulk", "dec-bulk", "day-bulk")


def scalar(value):
    if isinstance(value, float):
        return f"{value:.9f}" if abs(value) > 0.5e-9 else "0.000000000"
    return value


def save_csv(path: Path, rows: list[dict]) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=rows[0].keys(), lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow({k: scalar(v) for k, v in row.items()})


def bus_counts(sample: Sample) -> list[dict]:
    rows = Counter()
    slots = Counter()
    for group in sample.values():
        rows.update(r.name for r in group)
        slots.update({r.name for r in group})
    return [
        {
            "name": name,
            "slots": slots[name],
            "rows": rows[name],
            "extra_rows": rows[name] - slots[name],
        }
        for name in sorted(rows)
    ]


def availability(panel: Panel, schedule: list[datetime]) -> list[dict]:
    union = {name for slot in panel.values() for name in slot.by_name}
    result = []
    for t in schedule:
        slot = panel.get(t)
        names = len(slot.by_name) if slot else 0
        status = (
            "absent" if not slot else ("full" if names == len(union) else "partial")
        )
        result.append(
            {
                "start": t.isoformat(),
                "status": status,
                "names": names,
                "rows": slot.rows if slot else 0,
                "weight_shift": slot.mean - slot.row_mean if slot else "",
            }
        )
    return result


def collect(directory: Path):
    panels = {}
    calendar = []
    rosters = []
    coverage = []
    inputs = []
    process_grid = []
    for item in SOURCES:
        print(f"Checking {item.name}", flush=True)
        path = directory / item.name
        blob = path.read_bytes()
        form = form_for(item, directory)
        entry = {
            "file": item.name,
            "retrieved_utc": datetime.fromtimestamp(
                path.stat().st_mtime, UTC
            ).isoformat(timespec="seconds"),
            "method": "POST" if form else "GET",
            "url": item.url,
            "form": form,
            "bytes": len(blob),
            "sha256": hashlib.sha256(blob).hexdigest(),
        }
        inputs.append(entry)
        schedule = expected(item.first, item.last)
        if item.kind == "index":
            process_grid = index_slots(blob, item)
            if process_grid != schedule:
                raise ValueError("The index no longer covers the sampled day")
            entry["slots"] = len(process_grid)
            continue
        key = path.stem
        data = read(blob, item)
        entry["selected_sha256"] = digest(data)
        panel = {t: collapse(rows) for t, rows in data.items()}
        panels[key] = panel
        if item.kind == "detail":
            schedule = [t for t in process_grid if t in panel]
            if len(schedule) != 1:
                raise ValueError("Expected exactly one indexed interval")
        coverage.append({"source": key, **overview(panel, schedule)})
        rosters.extend({"source": key, **record} for record in bus_counts(data))
        if key in BULK:
            calendar.extend(
                {"source": key, **record} for record in availability(panel, schedule)
            )
        del data
    return panels, inputs, coverage, rosters, calendar


def spot_checks(panels: dict[str, Panel]) -> list[dict]:
    result = []
    for key in ("day-0030", "day-1430", "day-2359"):
        t, slot = next(iter(panels[key].items()))
        daily = panels["day-ieod"][t]
        bulk = panels["day-bulk"].get(t)
        result.append(
            {
                "start": t.isoformat(),
                "source_clock": key[4:6] + ":" + key[6:],
                "detail_rows": slot.rows,
                "detail_names": len(slot.by_name),
                "detail_row_mean": slot.row_mean,
                "detail_name_mean": slot.mean,
                "daily_names": len(daily.by_name),
                "daily_name_mean": daily.mean,
                "bulk_names": len(bulk.by_name) if bulk else 0,
                "bulk_name_mean": bulk.mean if bulk else "",
            }
        )
    return result


def export(out: Path, panels, inputs, coverage, rosters, calendar):
    out.mkdir(parents=True, exist_ok=True)
    summaries, paired = [], []
    for left, right in PAIRS:
        summary, pairs = compare(panels[left], panels[right])
        labels = {"left": left, "right": right}
        summaries.append({**labels, **summary})
        paired.extend({**labels, **entry} for entry in pairs)
    save_csv(out / "coverage.csv", coverage)
    save_csv(out / "rosters.csv", rosters)
    save_csv(out / "availability.csv", calendar)
    save_csv(out / "comparisons.csv", summaries)
    save_csv(out / "intervals.csv", paired)
    save_csv(out / "spot-checks.csv", spot_checks(panels))
    (out / "sources.json").write_text(
        json.dumps(inputs, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    export(args.out, *collect(args.directory))


if __name__ == "__main__":
    main()
