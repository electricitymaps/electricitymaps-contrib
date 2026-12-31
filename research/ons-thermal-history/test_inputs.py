# SPDX-License-Identifier: AGPL-3.0-or-later
"""Small synthetic failure cases and consistency checks for the ONS review."""

from __future__ import annotations

import io
import os
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

os.environ.setdefault("POLARS_MAX_THREADS", "1")
import polars as pl

from aggregate import GROUP, THERMAL, balance_frame, pair, to_hourly
from boundaries import key_series
from boundary_summary import calculate as analyze_boundaries
from catalog import url_for
from collect import (
    BALANCE,
    CLASS,
    FUEL,
    PLANT,
    REGION,
    TIME,
    VALUE,
    audit,
    collect,
    get_resource,
    group_plants,
    read_balance,
)
from rebuild import compare_resources
from residuals import calculate as assess_remainder
from summarize import aggregate

STAMP = datetime(2025, 7, 1)
HOUR = timedelta(hours=1)
CODES = ["SE", "N", "NE", "S"]


def encode(d):
    buf = io.BytesIO()
    d.write_parquet(buf)
    return buf.getvalue()


def plants(
    labels=("Gás", "Carvão", "Biomassa", "Óleo Diesel"), values=("1", "2", "3", "4")
):
    size = len(values)
    return pl.DataFrame(
        {
            TIME: [STAMP] * size,
            REGION: [" N "] * size,
            PLANT: ["TÉRMICA "] * size,
            FUEL: list(labels),
            CLASS: [" TIPO I "] * size,
            VALUE: list(values),
        }
    )


def balance():
    return pl.DataFrame(
        {
            TIME: [STAMP] * 5,
            REGION: [*CODES, "SIN"],
            **{k: [2.0, 1.0, 3.0, 4.0, 10.0] for k in BALANCE},
        }
    )


class PlantData(unittest.TestCase):
    def test_blank_null_and_zero(self):
        source = plants(labels=["Gás"] * 4, values=[None, " \t ", "0", " 4.5"])
        raw, red = group_plants(encode(source))
        self.assertEqual(raw[VALUE].to_list(), [None, None, 0.0, 4.5])
        self.assertEqual(red.select("records", "missing", VALUE).row(0), (4, 2, 4.5))
        self.assertEqual(
            red.select(REGION, PLANT, CLASS).row(0), ("N", THERMAL, "TIPO I")
        )

    def test_wholly_absent_group(self):
        raw, red = group_plants(encode(plants(values=["", "  ", None, " "])))
        self.assertEqual(raw[VALUE].null_count(), 4)
        row = to_hourly(red).row(0, named=True)
        self.assertEqual(
            (row["thermal"], row["thermal_missing"], row["thermal_records"]), (0, 4, 4)
        )

    def test_bad_number(self):
        for value, error in [
            ("oops", pl.exceptions.InvalidOperationError),
            ("NaN", ValueError),
            ("inf", ValueError),
        ]:
            with self.subTest(value=value), self.assertRaises(error):
                group_plants(encode(plants(values=["1", "2", "3", value])))

    def test_fuel_labels(self):
        source = plants(
            [
                "Multi-Combustível Diesel/Óleo",
                "Outras Multi-Combustível",
                "Resíduos Industriais",
                "NEW",
            ]
        )
        source = source.with_columns(
            pl.Series(CLASS, ["TIPO I", GROUP, "TIPO I", "TIPO I"])
        )
        _, red = group_plants(encode(source))
        row = to_hourly(red).row(0, named=True)
        self.assertEqual(
            [
                row[k]
                for k in (
                    "oil",
                    "named",
                    "thermal",
                    "mixed",
                    "forecast_group",
                    "industrial",
                    "other_fuel",
                )
            ],
            [1, 1, 10, 2, 2, 3, 4],
        )

    def test_nuclear_and_negative(self):
        source = plants(values=["-1", "2", "3", "4"]).with_columns(
            pl.Series(PLANT, ["EOLIELÉTRICA", THERMAL, "NUCLEAR", THERMAL])
        )
        _, red = group_plants(encode(source))
        row = to_hourly(red).row(0, named=True)
        self.assertEqual(
            [
                row[k]
                for k in (
                    "negative_records",
                    "required_negative",
                    "nuclear",
                    "thermal",
                    "wind",
                )
            ],
            [1, 0, 3, 6, -1],
        )

    def test_invalid_subsystem_or_hour(self):
        for change in [
            pl.Series(REGION, ["N", "SE", "S", "SIN"]),
            pl.lit(STAMP + timedelta(minutes=30)).alias(TIME),
            pl.lit(STAMP - HOUR).alias(TIME),
        ]:
            source = (
                plants().with_columns(pl.Series(REGION, CODES)).with_columns(change)
            )
            content = encode(source)
            with self.assertRaises(ValueError):
                audit("plants", "2025-07", content, group_plants(content))


class SubsystemBalance(unittest.TestCase):
    def test_duplicate_balance(self):
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            read_balance(encode(pl.concat([balance(), balance().head(1)])))

    def test_no_double_count(self):
        _, balance_table = read_balance(encode(balance()))
        self.assertEqual(balance_frame(balance_table)["thermal_balance"].sum(), 10)
        _, table = group_plants(encode(plants().with_columns(pl.Series(REGION, CODES))))
        result, info = pair(table, balance_table)
        self.assertEqual(info["hours_joined"], 4)
        self.assertEqual(info["holes_in_plant_span"], 0)
        self.assertEqual(result["thermal_balance"].sum(), 10)
        pooled = aggregate(
            result.with_columns(pl.lit("BR").alias("zone")), ["zone"]
        ).row(0, named=True)
        self.assertEqual(pooled["with_nuclear_bias_pct"], 0)
        self.assertEqual(pooled["with_nuclear_wape_pct"], 20)

    def test_no_cross_pairing(self):
        _, table = group_plants(encode(plants().with_columns(pl.Series(REGION, CODES))))
        ref = balance().with_columns(
            pl.when(pl.col(REGION) == "S")
            .then(pl.lit(STAMP + HOUR))
            .otherwise(pl.col(TIME))
            .alias(TIME)
        )
        result, info = pair(table, ref)
        self.assertEqual(result.height, 3)
        self.assertEqual(
            (info["hours_plants_only"], info["hours_balance_only"]), (1, 1)
        )

    def test_incomplete_reference_rejected(self):
        _, table = group_plants(encode(plants().with_columns(pl.Series(REGION, CODES))))
        result, _ = pair(table, balance())
        result = result.with_columns(
            pl.lit(None, dtype=pl.Float64).alias("thermal_balance")
        )
        with self.assertRaises(AssertionError):
            aggregate(result, [REGION])


class Provenance(unittest.TestCase):
    def test_revision_and_duplicate_detection(self):
        row = {"kind": "plants", "key": "2025-07", "sha256": "abc"}
        compare_resources([row], [dict(row, processed_utc="later")])
        for alternative in [[], [dict(row, sha256="changed")], [row, row]]:
            with self.subTest(alternative=alternative), self.assertRaises(ValueError):
                compare_resources([row], alternative)

    def test_optional_snapshot_retention(self):
        with TemporaryDirectory() as d:
            path = Path(d)
            url = url_for("plants", "2025-07")
            raw = encode(plants().with_columns(pl.Series(REGION, CODES)))
            item = {"url": url, "size": len(raw)}
            cache = path / "snapshot"
            with patch("collect.urlopen", return_value=io.BytesIO(raw)):
                collect("plants", "2025-07", item, path, cache, save=True)
            with patch("collect.urlopen", side_effect=AssertionError):
                self.assertEqual(get_resource("plants", "2025-07", item, cache), raw)

    def test_unexpected_url(self):
        with self.assertRaisesRegex(ValueError, "Unexpected resource"):
            get_resource("plants", "2025-07", {"url": "file:///unexpected"}, None)

    def test_reject_corrupt_cache(self):
        with TemporaryDirectory() as d:
            path = Path(d)
            url = url_for("plants", "2025-07")
            resource = path / url.rsplit("/", 1)[-1]
            resource.write_bytes(b"not parquet")
            with self.assertRaisesRegex(ValueError, "Invalid Parquet"):
                get_resource("plants", "2025-07", {"url": url}, path)
            raw = encode(plants().with_columns(pl.Series(REGION, CODES)))
            resource.write_bytes(raw)
            item = {"url": url, "size": len(raw)}
            with patch("collect.urlopen", side_effect=AssertionError):
                collect("plants", "2025-07", item, path, path)
                (path / "plants-2025-07.parquet").write_bytes(b"damaged")
                with self.assertRaisesRegex(ValueError, "Invalid saved data"):
                    collect("plants", "2025-07", item, path, path)


class Diagnostics(unittest.TestCase):
    def test_identify_by_plant_code(self):
        src = plants().with_columns(
            pl.Series(REGION, ["SE", "N", "SE", "N"]),
            pl.Series("id_estado", ["MS", "RR", "MS", "RR"]),
            pl.Series("id_ons", ["CJU_MSIVI2", "A", "B", "C"]),
            pl.Series("nom_usina", ["Renamed", "Other", "Ivinhema fake", "Other 2"]),
            pl.Series(PLANT, [THERMAL, THERMAL, THERMAL, "HIDROELÉTRICA"]),
        )
        data, meta = key_series(encode(src), "2025-07")
        self.assertEqual(
            data.select("iv_se_mw", "iv_se_records", "rr_mw", "rr_records").row(0),
            (1, 1, 2, 1),
        )
        self.assertEqual(meta["iv_name_matches_with_different_id"], 1)

    def test_do_not_count_missing_or_zero_as_support(self):
        sample = pl.DataFrame(
            {
                TIME: [STAMP + i * HOUR for i in range(5)],
                "rr_records": [1] * 5,
                "rr_missing": [0] * 5,
                "rr_mw": [1.0] * 5,
                "iv_se_records": [0, 1, 1, 1, 1],
                "iv_se_missing": [0, 1, 0, 0, 0],
                "iv_se_mw": [0.0, 0.0, 0.0, 1.0, 1.0],
                "gap_N": [1.0] * 5,
                "gap_S": [0.0, 0.0, 0.0, -1.0, -0.99],
                "gap_SE": [0.0, 0.0, 0.0, 1.0, 1.0],
                **{"ref_" + k: [2.0] * 5 for k in ["N", "S", "SE"]},
            }
        )
        months, _ = analyze_boundaries(sample)
        south = months.filter(pl.col("zone") == "BR-S").row(0, named=True)
        self.assertEqual(
            [
                south[k]
                for k in (
                    "absent_hours",
                    "incomplete_hours",
                    "low_output_hours",
                    "informative_hours",
                    "matched_hours",
                )
            ],
            [1, 1, 1, 2, 1],
        )
        self.assertEqual(south["match_pct"], 50)
        months, _ = analyze_boundaries(sample.head(3))
        self.assertIsNone(months.filter(pl.col("zone") == "BR-CS")["match_pct"].item())

    def test_negative_unknown_remainder(self):
        _, table = group_plants(encode(plants()))
        frame, _ = pair(table, balance())
        frame = frame.with_columns(
            pl.lit("BR-N").alias("zone"), pl.lit("2025-07").alias("period")
        )
        months, _, details = assess_remainder(frame)
        self.assertEqual(details["remainder_MW"].item(), -9.0)
        self.assertEqual(months["peak_excess_MW"].to_list(), [9.0, 6.0])
        self.assertEqual(months["hours_over_10MW"].sum(), 0)
        self.assertEqual(months["hours_over_1MW_without_missing"].sum(), 2)


if __name__ == "__main__":
    unittest.main()
