"""Checks for units, scope, missing years and the archived Irish results."""

import csv
import io
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

import analysis

HERE = Path(__file__).resolve().parent
SOURCE = HERE / "observations.csv"


class AnnualChecks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows = analysis.read(SOURCE)
        cls.year = cls.rows[2022]
        cls.stats = analysis.compare(cls.rows, 2022)

    def test_archive(self):
        self.assertEqual(analysis.generate(SOURCE), (HERE / "annual.csv").read_bytes())

    def test_gross(self):
        # Each rate is per electrical kWh. The two oil products share one rate.
        t = analysis.annual(self.year, self.year)
        self.assertEqual(t["gas"], Decimal("9794967.41874"))
        self.assertEqual(t["coal"], Decimal("3839655.60055"))
        self.assertEqual(sum(t.values()), Decimal("14827881.05449"))

    def test_combustion(self):
        # One ktoe = 41.868 TJ. One GWh = 3.6 TJ.
        a = analysis.combustion(self.year, "input")
        self.assertEqual(a["gas"], Decimal("5559601.74084420615312"))
        self.assertEqual(
            a["coal"],
            Decimal("564.164") * Decimal("41.868") / Decimal("3.6") * Decimal("340.56"),
        )
        self.assertNotEqual(self.stats["from_input_mt"], self.stats["from_seai_mt"])

    def test_scope(self):
        self.assertEqual(self.stats["power_heat_mt_co2"], Decimal("9.4138"))
        self.assertEqual(self.stats["power_heat_mt_co2e"], Decimal("9.52767"))
        self.assertEqual(self.stats["industries_mt_co2e"], Decimal("9.90288"))

    def test_metered(self):
        self.assertEqual(round(self.stats["metered_mt"], 3), Decimal("15.227"))
        self.assertEqual(
            round(self.stats["metered_excl_distillate_mt"], 3), Decimal("15.131")
        )
        difference = self.stats["metered_mt"] - self.stats["metered_excl_distillate_mt"]
        self.assertEqual(
            difference, self.year["metered_distillate_mwh"] * Decimal("1113.28") / 10**9
        )

    def test_compare_rates_at_fixed_output(self):
        changed = self.stats["at_direct_mt"] - self.stats["at_prev_factors_mt"]
        self.assertEqual(round(self.stats["at_prev_factors_mt"], 4), Decimal("9.2637"))
        self.assertEqual(
            sum(self.stats[f"vs_prev_{k}_mt"] for k in analysis.MODES), changed
        )
        self.assertEqual(round(100 * self.stats["vs_prev_gas_mt"] / changed), 70)
        rows = {**self.rows, 2021: {**self.rows[2021], "gross_gas_gwh": 1}}
        self.assertEqual(analysis.compare(rows, 2022), self.stats)

    def test_station_is_not_capped(self):
        self.assertEqual(
            self.stats["station_equivalent_gwh"],
            Decimal("2652354") / Decimal("1622.65"),
        )
        self.assertGreater(
            analysis.compare(self.rows, 2025)["station_vs_gross_coal_pct"], 100
        )

    def test_out_of_range_is_blank(self):
        rows = list(csv.DictReader(io.StringIO(analysis.generate(SOURCE).decode())))
        self.assertEqual(
            [r["year"] for r in rows if r["metered_mt"]],
            ["2020", "2021", "2022", "2023"],
        )
        self.assertEqual(rows[0]["at_prev_factors_mt"], "")
        self.assertEqual(rows[-1]["at_next_factors_mt"], "")
        self.assertEqual(rows[-1]["power_heat_mt_co2"], "")

    def test_bad_input(self):
        rows = list(csv.reader(SOURCE.read_text().splitlines()))

        def change(year, key, value):
            local = [r.copy() for r in rows]
            local[year - 2016][rows[0].index(key)] = value
            return local

        cases = [
            rows[:-1],
            rows + [rows[-1]],
            rows[:2] + [rows[1]] + rows[3:],
            change(2025, "power_heat_kt_co2", "0"),
            change(2023, "metered_gas_mwh", ""),
            change(2022, "input_gas_ktoe", "-2345.992"),
            change(2022, "direct_gas_g_kwh", "NaN"),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "bad.csv"
            for i, variant in enumerate(cases):
                with self.subTest(case=i):
                    with path.open("w", newline="") as stream:
                        csv.writer(stream).writerows(variant)
                    with self.assertRaises(ValueError):
                        analysis.read(path)


if __name__ == "__main__":
    unittest.main()
