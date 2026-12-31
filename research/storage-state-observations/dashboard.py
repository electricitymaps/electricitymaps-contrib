# SPDX-License-Identifier: AGPL-3.0-or-later
"""Build an offline report entirely from the checked tables."""

from __future__ import annotations

import json
from pathlib import Path

import sources
import verify

HERE = Path(__file__).resolve().parent


def payload(data):
    """Keep the column names, source strings and decimal precision of the tables."""
    tables = {}
    for name, rows in sorted(data.items()):
        fields = list(rows[0])
        tables[name] = [fields, *[[r[f] for f in fields] for r in rows]]
    urls = {
        k: v
        for k, v in sources.resource_map().items()
        if k.startswith("caiso-") or k.endswith(".csv")
    }
    return json.dumps(
        {"tables": tables, "urls": urls}, separators=(",", ":"), sort_keys=True
    ).replace("<", r"\u003c")


def render():
    template = (HERE / "dashboard.tpl").read_text(encoding="utf-8")
    marker = "@@PAYLOAD@@"
    if template.count(marker) != 1:
        raise ValueError("Missing or repeated data marker")
    return template.replace(marker, payload(verify.check(HERE / "data")))


if __name__ == "__main__":
    output = HERE / "report.html"
    output.write_bytes(render().encode("utf-8"))
    print(f"Wrote {output.name} ({output.stat().st_size:,} bytes).")
