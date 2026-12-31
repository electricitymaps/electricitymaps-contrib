"""Build a standalone, read-only HTML view from the checked CSV snapshot."""

from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path

from verify import ROOT, check, groups, table

HERE = Path(__file__).resolve().parent
LABELS = {
    "nov-bulk": "November bulk",
    "nov-fortnight": "November first half",
    "nov-preliminary": "November preliminary",
    "nov-final": "November final",
    "dec-bulk": "December bulk",
    "dec-fortnight": "December first half",
    "day-bulk": "29 Dec bulk",
    "day-ieod": "29 Dec daily report",
}


def prepare():
    check(ROOT)
    days = defaultdict(list)
    for row in table(ROOT, "availability"):
        days[row["start"][:10]].append(
            [
                int(row["names"]),
                int(row["rows"]),
                float(row["weight_shift"]) if row["weight_shift"] else None,
            ]
        )
    matched = groups(table(ROOT, "intervals"), "left", "right")
    comparisons = []
    for summary in table(ROOT, "comparisons"):
        left = summary["left"]
        right = summary["right"]
        if left not in LABELS or right not in LABELS:
            continue
        series = matched[left, right]
        peak = max(series, key=lambda row: abs(float(row["mean_change"])))
        comparisons.append(
            {
                "label": LABELS[left] + " to " + LABELS[right],
                "slots": int(summary["paired_slots"]),
                "costs": int(summary["shared_name_slots"]),
                "changed": int(summary["changed_name_slots"]),
                "count": int(summary["changed_slots"]),
                "mad": float(summary["mean_abs_mean_change"]),
                "median": float(summary["median_abs_mean_change"]),
                "time": peak["start"][:16].replace("T", " "),
                "gap": float(peak["mean_change"]),
                "components": [
                    float(peak[k])
                    for k in ("left_to_shared", "shared_mean_change", "shared_to_right")
                ],
                "names": [
                    int(peak[k]) for k in ("left_names", "shared_names", "right_names")
                ],
            }
        )
    return {"days": dict(days), "pairs": comparisons}


def render() -> str:
    """Render the complete report from the checked tables without writing files."""
    data = prepare()
    doc = (HERE / "report.tpl").read_text(encoding="utf-8")
    payload = json.dumps(data, ensure_ascii=True, separators=(",", ":")).replace(
        "<", r"\u003c"
    )
    if doc.count("@@PAYLOAD@@") != 1:
        raise ValueError("Expected exactly one report data block")
    return doc.replace("@@PAYLOAD@@", payload)


if __name__ == "__main__":
    (HERE / "report.html").write_bytes(render().encode("utf-8"))
