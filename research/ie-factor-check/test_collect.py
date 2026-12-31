"""Exercise source validation without downloading any datasets."""

import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import collect


class CollectionTests(unittest.TestCase):
    def test_download_checked_before_caching(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            with (
                patch.object(
                    collect, "urlopen", return_value=io.BytesIO(b"Unavailable")
                ),
                self.assertRaisesRegex(ValueError, "length"),
            ):
                collect.sources(folder, True)
            self.assertEqual(list(folder.iterdir()), [])

    def test_size_is_insufficient(self):
        with self.assertRaisesRegex(ValueError, "revision"):
            collect.verify_file(b"123", {"bytes": 3, "sha256": "0" * 64}, "test")

    def test_flatten_in_declared_order(self):
        fields = {
            "freq": ["A"],
            "fuel": {"coal": 1, "gas": 0},
            "geo": ["IE"],
            "time": {"2022": 1, "2021": 0},
        }
        raw = {
            "extension": {"id": "TEST"},
            "dimension": {k: {"category": {"index": v}} for k, v in fields.items()},
            "id": list(fields),
            "size": [1, 2, 1, 2],
            "value": {"1": 11, "2": 12, "3": 13},
            "status": {"3": "m"},
        }
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "data.json"
            path.write_text(json.dumps(raw))
            cell = collect.eurostat(path, "TEST")
            self.assertEqual(cell(2022, fuel="gas"), 11)
            self.assertEqual(cell(2021, fuel="coal"), 12)
            with self.assertRaises(ValueError):
                cell(2021, fuel="gas")
            with self.assertRaisesRegex(ValueError, "flag"):
                cell(2022, fuel="coal")

    def test_daily_total_is_excluded(self):
        readings = collect.intervals([1.0] * 48 + [48.001], "2022M05D12", "140")
        self.assertEqual(sum(readings), 48)
        with self.assertRaises(ValueError):
            collect.intervals([1.0] * 48 + [48.003], "2022M05D12", "140")

    def test_spring_gap_is_specific(self):
        row = [1.0] * 48 + [46.0]
        row[2:4] = [None, None]
        self.assertEqual(len(collect.intervals(row, "2023M03D26", "140")), 46)
        with self.assertRaises(ValueError):
            collect.intervals(row, "2023M03D25", "140")
        row[1], row[2] = row[2], row[1]
        with self.assertRaises(ValueError):
            collect.intervals(row, "2023M03D26", "140")

    def test_independent_oil_control(self):
        data = {
            "G3000": 1,
            "C0129": 2,
            "O4671XR5220B": 3,
            "O4680": 4,
            "O4000XBIO": 7,
            "C0000X0350-0370": 2,
        }

        def get(_year, *, siec, **_):
            return data[siec]

        self.assertEqual(collect.fuel_cells(get, 2022, collect.GROSS, "GWH")["coal"], 2)
        data["O4000XBIO"] = 8
        with self.assertRaisesRegex(ValueError, "oil products"):
            collect.fuel_cells(get, 2022, collect.GROSS, "GWH")


if __name__ == "__main__":
    unittest.main()
