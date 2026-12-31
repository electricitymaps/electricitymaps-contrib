"""Offline cross-checks for the published comparisons. Uses the standard library."""

from __future__ import annotations

import argparse
import csv
import json
import math
import re
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path
from statistics import fmean, median
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent / "data"
BULK = {"nov-bulk", "dec-bulk", "day-bulk"}
CSV_FILES = {
    "coverage",
    "rosters",
    "availability",
    "comparisons",
    "intervals",
    "spot-checks",
}


def require(condition, label):
    if not condition:
        raise ValueError(f"Check failed: {label}")


def close(actual: str | float, value: float):
    require(
        math.isclose(float(actual), value, abs_tol=3e-9, rel_tol=1e-10),
        f"{actual} vs {value}",
    )


def table(folder: Path, name: str):
    with (folder / f"{name}.csv").open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def groups(rows, *keys):
    result = defaultdict(list)
    for row in rows:
        result[tuple(row[key] for key in keys)].append(row)
    return result


def starts(rows):
    times = [datetime.fromisoformat(row["start"]) for row in rows]
    require(times == sorted(set(times)), "time order or duplicated timestamp")
    for t in times:
        require(
            t.utcoffset() == timedelta(hours=-5)
            and t.minute in {0, 30}
            and t.second == t.microsecond == 0,
            f"Lima half-hour {t}",
        )
    return times


def check_rosters(coverage, rosters, available):
    require(set(rosters) == {(key,) for key in coverage}, "source names in rosters")
    require(set(available) == {(key,) for key in BULK}, "bulk calendars")
    for name, c in coverage.items():
        rows = rosters[name,]
        require(len({r["name"] for r in rows}) == len(rows) == int(c["names"]), name)
        for k, source_k in [
            ("rows", "rows"),
            ("slots", "name_slots"),
            ("extra_rows", "extra_rows"),
        ]:
            require(sum(int(r[k]) for r in rows) == int(c[source_k]), f"{name} {k}")
        for r in rows:
            require(
                r["name"].endswith("220")
                and int(r["rows"]) - int(r["slots"]) == int(r["extra_rows"]) >= 0,
                name,
            )
        observed = int(c["observed_slots"])
        require(int(c["expected_slots"]) == observed + int(c["missing_slots"]), name)
        require(0 < int(c["min_names"]) <= len(rows), name)
        require(0 <= int(c["conflicting_name_slots"]) <= int(c["extra_rows"]), name)
        require(
            observed * len(rows) - int(c["name_slots"])
            == int(c["missing_cells_in_present_slots"]),
            name,
        )
        require(0 <= float(c["max_balance_error"]) <= 2e-6, name)
        if name not in BULK:
            continue
        slots = available[name,]
        times = starts(slots)
        require(len(times) == int(c["expected_slots"]), name)
        require(
            all(t == times[0] + i * timedelta(minutes=30) for i, t in enumerate(times)),
            name,
        )
        for s in slots:
            n = int(s["names"])
            expected = "absent" if n == 0 else "partial" if n < len(rows) else "full"
            require(
                s["status"] == expected and n <= len(rows) and n <= int(s["rows"]), name
            )
            require((s["weight_shift"] == "") == (n == 0), name)
        require(
            sum(r["status"] == "full" for r in slots) == int(c["full_roster_slots"]),
            name,
        )
        require(sum(r["status"] != "absent" for r in slots) == observed, name)
        require(sum(int(s["names"]) for s in slots) == int(c["name_slots"]), name)
        require(sum(int(s["rows"]) for s in slots) == int(c["rows"]), name)
        close(
            c["max_abs_weight_shift"],
            max(abs(float(s["weight_shift"] or 0)) for s in slots),
        )


def check_pair(summary, rows):
    require(len(starts(rows)) == int(summary["paired_slots"]), "paired times")
    shared = sum(int(r["shared_names"]) for r in rows)
    require(shared == int(summary["shared_name_slots"]), "shared cells")
    require(
        sum(int(r["changed_names"]) for r in rows)
        == int(summary["changed_name_slots"]),
        "changed cells",
    )
    require(
        sum(int(r["changed_names"]) > 0 for r in rows) == int(summary["changed_slots"]),
        "changed times",
    )
    for r in rows:
        require(
            0
            <= int(r["changed_names"])
            <= int(r["shared_names"])
            <= min(int(r["left_names"]), int(r["right_names"])),
            r["start"],
        )
        close(
            r["mean_change"],
            math.fsum(
                float(r[k])
                for k in ("left_to_shared", "shared_mean_change", "shared_to_right")
            ),
        )
        require(
            abs(float(r["shared_mean_change"]))
            <= float(r["max_abs_cost_change"]) + 2e-9,
            r["start"],
        )
    absolute = [abs(float(r["mean_change"])) for r in rows]
    close(summary["mean_abs_mean_change"], fmean(absolute))
    close(summary["median_abs_mean_change"], median(absolute))
    close(summary["max_abs_mean_change"], max(absolute))
    close(
        summary["mean_abs_cost_change"],
        math.fsum(float(r["sum_abs_cost_change"]) for r in rows) / shared,
    )
    close(
        summary["max_abs_cost_change"],
        max(float(r["max_abs_cost_change"]) for r in rows),
    )
    close(
        summary["mean_abs_shared_mean_change"],
        fmean(abs(float(r["shared_mean_change"])) for r in rows),
    )
    peaks = {r["start"] for r in rows if abs(float(r["mean_change"])) == max(absolute)}
    require(
        summary["peak_start"] in peaks
        if max(absolute) > 1e-6
        else not summary["peak_start"],
        "peak slot",
    )


def check(folder: Path):
    files = json.loads((folder / "sources.json").read_text(encoding="utf-8"))
    inputs = {row["file"]: row for row in files}
    require(len(inputs) == len(files) == 13, "source inventory")
    for item in files:
        url = urlparse(item["url"])
        require(
            url.scheme == "https" and url.hostname == "www.coes.org.pe", item["file"]
        )
        require(
            item["bytes"] > 0 and re.fullmatch("[0-9a-f]{64}", item["sha256"]),
            item["file"],
        )
    require(inputs["day-index.json"]["slots"] == 48, "operator day index")
    coverage = {r["source"]: r for r in table(folder, "coverage")}
    require(
        {Path(k).stem for k in inputs if k != "day-index.json"} == set(coverage),
        "coverage inventory",
    )
    rosters = groups(table(folder, "rosters"), "source")
    available = groups(table(folder, "availability"), "source")
    check_rosters(coverage, rosters, available)

    pairs = groups(table(folder, "intervals"), "left", "right")
    comparisons = table(folder, "comparisons")
    require(len(pairs) == len(comparisons) == 9, "comparison count")
    for summary in comparisons:
        left, right = summary["left"], summary["right"]
        require(summary["left_slots"] == coverage[left]["observed_slots"], left)
        require(summary["right_slots"] == coverage[right]["observed_slots"], right)
        paired = pairs[left, right]
        check_pair(summary, paired)
        if left in BULK:
            observed = [s for s in available[left,] if s["status"] != "absent"]
            require(
                [(r["start"], r["left_names"], r["left_weight_shift"]) for r in paired]
                == [(s["start"], s["names"], s["weight_shift"]) for s in observed],
                left,
            )

    spot = table(folder, "spot-checks")
    require(
        [r["source_clock"] for r in spot] == ["00:30", "14:30", "23:59"],
        "sampled slots",
    )
    for row in spot:
        key = "day-" + row["source_clock"].replace(":", "")
        (one,) = pairs[key, "day-ieod"]
        require(row["start"] == one["start"], key)
        close(
            one["mean_change"],
            float(row["daily_name_mean"]) - float(row["detail_name_mean"]),
        )
        close(
            one["left_weight_shift"],
            float(row["detail_name_mean"]) - float(row["detail_row_mean"]),
        )
        require((row["bulk_name_mean"] == "") == (row["bulk_names"] == "0"), key)
    print(
        f"{len(files)} sources, {len(coverage)} cost tables, "
        f"{sum(len(r) for r in pairs.values()):,} paired half-hours reconciled."
    )


def compare_rebuild(directory: Path) -> None:
    """Allow metadata changes when normalized observations and results agree."""

    def by_file(root):
        return {
            f["file"]: f
            for f in json.loads((root / "sources.json").read_text(encoding="utf-8"))
        }

    old, new = by_file(ROOT), by_file(directory)
    require(old.keys() == new.keys(), "identical input inventory")
    for key in old:
        require(
            old[key].get("selected_sha256") == new[key].get("selected_sha256"),
            f"selected data changed in {key}",
        )
    for stem in sorted(CSV_FILES):
        ref, rebuilt = table(ROOT, stem), table(directory, stem)
        require(len(ref) == len(rebuilt), stem)
        for i, (a, b) in enumerate(zip(ref, rebuilt, strict=True), 2):
            require(a.keys() == b.keys(), stem)
            for key in a:
                if a[key] != b[key]:
                    require("." in a[key] and "." in b[key], f"{stem}, row {i}, {key}")
                    close(a[key], float(b[key]))
    print("Selected observation digests and CSV results match the published snapshot.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rebuild", type=Path)
    args = parser.parse_args()
    check(ROOT)
    if args.rebuild:
        check(args.rebuild)
        compare_rebuild(args.rebuild)
