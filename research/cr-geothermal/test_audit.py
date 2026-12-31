"""Offline checks for the Costa Rica inventory reconciliation."""

import json
import tempfile
import unittest
from copy import deepcopy
from decimal import Decimal as D
from pathlib import Path
from unittest.mock import patch

import audit
import collect

ROOT = Path(__file__).resolve().parent


class ReconciliationTests(unittest.TestCase):
    def setUp(self):
        self.data = json.loads((ROOT / "observations.json").read_text(encoding="utf-8"))
        self.result = audit.analyze(self.data)

    def test_archived_arithmetic(self):
        expected = json.loads((ROOT / "results.json").read_text(encoding="utf-8"))
        expected.pop("sensitivity_only")
        self.assertEqual(json.loads(json.dumps(self.result, default=str)), expected)

    def test_units(self):
        self.assertEqual(audit.intensity(D("0.122"), D(1000)), 122)
        self.assertEqual(audit.intensity(D(0), D(1)), 0)
        for e, g in [(0, 0), (-1, 1), (1, -1)]:
            with self.assertRaises(ValueError):
                audit.intensity(D(e), D(g))

    def test_denominators(self):
        ratios = self.result["inventory_ratios"]
        self.assertEqual(
            ratios["2020"]["implied_g_CO2_per_geothermal_kWh"], D("70.52561421")
        )
        self.assertEqual(
            ratios["2021"]["implied_g_CO2_per_geothermal_kWh"], D("69.20645685")
        )
        self.assertEqual(
            ratios["2021"]["contribution_g_CO2_per_system_kWh"], D("8.83965649")
        )

    def test_station_and_month_totals(self):
        r = self.result["operator_rounding_residuals_MWh"]
        self.assertEqual(r["stations_minus_annual_subtotal"], D("0.001"))
        self.assertEqual(r["stations_minus_national_geothermal"], 0)
        self.assertEqual(max(map(abs, r["months_minus_year"].values())), D("0.002"))
        self.assertEqual(
            max(map(abs, r["stations_minus_monthly_subtotals"])), D("0.001")
        )

    def test_four_station_comparison(self):
        f = self.result["four_flash_rows_2021"]
        self.assertEqual(
            set(f["included_MWh"]),
            {"Miravalles I", "Miravalles II", "Miravalles III", "Las Pailas II"},
        )
        self.assertEqual(f["generation_MWh"], D("1259178.105"))
        self.assertEqual(f["conditional_subtotal_Gg"], D("153.61972881"))
        self.assertEqual(f["subtotal_minus_inventory_Gg"], D("42.76972881"))
        self.assertGreater(f["minimum_gap_under_display_rounding_Gg"], D("42.7"))
        self.assertLess(
            f["minimum_gap_under_display_rounding_Gg"], f["subtotal_minus_inventory_Gg"]
        )

    def test_review_is_separate(self):
        r = self.result["review_table_4_cross_check"]
        self.assertEqual(r["flash_only_Gg_at_inventory_rate"], D("153.476"))
        self.assertEqual(r["operator_minus_review_total_GWh"], D("2.72916"))
        self.assertEqual(r["operator_minus_review_flash_GWh"], D("1.178105"))

    def test_older_station_groups_match_published_activity(self):
        checks = self.result["station_grouping_check"]
        for y in ("2015", "2017"):
            self.assertTrue(checks[y]["matches_flash_activity"])
            self.assertTrue(checks[y]["matches_binary_activity"])
            self.assertNotIn("Pailas_II_MWh", checks[y])
        self.assertEqual(checks["2015"]["older_group_MWh"], D("948060.548"))
        self.assertEqual(checks["2017"]["Pailas_I_MWh"], D("314387.254"))
        history = self.data["inventory"]["prior_inventory_table_B_1_6_GWh"]
        history["flash"]["2017"] = "754.5"
        changed = audit.analyze(self.data)["station_grouping_check"]
        self.assertFalse(changed["2017"]["matches_flash_activity"])

    def test_scenarios_change_one_station(self):
        checks = self.result["station_grouping_check"]
        for y in ("2019", "2020", "2021"):
            z = checks[y]
            self.assertEqual(
                z["Pailas_II_at_flash_rate_Gg"] - z["Pailas_II_at_binary_rate_Gg"],
                z["Pailas_II_MWh"] * (D("122.0") - D("4.13")) / 1_000_000,
            )
        self.assertNotIn("four_flash_minus_inventory_Gg", checks["2019"])
        self.assertNotIn("binary_scenario_minus_inventory_Gg", checks["2019"])
        self.assertEqual(checks["2019"]["Pailas_II_MWh"], D("171293.021"))
        self.assertEqual(checks["2020"]["four_flash_only_Gg"], D("161.709457554"))
        self.assertEqual(
            checks["2020"]["four_flash_minus_inventory_Gg"], D("42.579457554")
        )
        self.assertEqual(
            checks["2020"]["binary_scenario_minus_inventory_Gg"], D("-0.02185840577")
        )
        self.assertEqual(
            checks["2021"]["binary_scenario_minus_inventory_Gg"], D("-0.01924394193")
        )
        self.assertEqual(
            checks["2021"]["four_flash_only_Gg"],
            self.result["four_flash_rows_2021"]["conditional_subtotal_Gg"],
        )

    def test_previous_record_must_reconcile(self):
        for problem in ("missing", "negative", "subtotal", "national"):
            with self.subTest(problem=problem), self.assertRaises(ValueError):
                data = deepcopy(self.data)
                control = data["earlier_ICE_generation"]["2020"]
                if problem == "missing":
                    control["stations_MWh"].pop("Las Pailas II")
                elif problem == "negative":
                    control["stations_MWh"]["Pailas"] = "-1"
                elif problem == "subtotal":
                    control["ICE_Geo_subtotal_MWh"] = "1689172.521"
                else:
                    data["operator"]["geothermal_MWh"]["2020"] = "1689172.52"
                audit.analyze(data)

    def test_previous_years(self):
        checks = self.result["prior_activity_check"]
        self.assertEqual(set(checks), {"1995", "2000", "2005", "2010", "2015", "2017"})
        self.assertTrue(
            all(r["consistent_at_printed_precision"] for r in checks.values())
        )
        self.assertEqual(checks["2015"]["calculated_Gg"], D("117.043077"))
        self.data["inventory"]["prior_inventory_table_B_1_6_GWh"]["flash"]["2015"] = (
            "949.1"
        )
        changed = audit.analyze(self.data)["prior_activity_check"]
        self.assertFalse(changed["2015"]["consistent_at_printed_precision"])

    def test_annex_precision_and_uncertainty(self):
        controls = self.result["prior_activity_check"]
        self.assertEqual(controls["2017"]["calculated_Gg"], D("93.225472"))
        self.assertEqual(controls["2017"]["reported_Gg"], D("93.23"))
        self.assertEqual(
            self.result["inventory_uncertainty_percent"],
            {"activity": 5, "factor": 100, "combined": D("100.12")},
        )
        self.data["inventory"]["annex_II"]["2021_Gg"] = "110.85"
        with self.assertRaisesRegex(ValueError, "Annex II"):
            audit.analyze(self.data)

    def test_month_swap(self):
        rows = self.data["operator"]["2021_stations"]
        values = rows["Pailas"]["months_MWh"]
        values[0], values[1] = values[1], values[0]
        with self.assertRaises(ValueError):
            audit.analyze(self.data)

    def test_incomplete_or_changed_rows(self):
        for problem in (
            "wrong name",
            "missing month",
            "wrong capacity",
            "wrong unit count",
            "annual digit",
            "year mismatch",
        ):
            with self.subTest(problem=problem), self.assertRaises(ValueError):
                data = deepcopy(self.data)
                rows = data["operator"]["2021_stations"]
                p = rows["Las Pailas II"]
                if problem == "wrong name":
                    rows["Unknown"] = rows.pop("Las Pailas II")
                elif problem == "missing month":
                    p["months_MWh"].pop()
                elif problem == "wrong capacity":
                    p["nameplate_kW"] += 1
                elif problem == "wrong unit count":
                    p["units"] += 1
                elif problem == "annual digit":
                    p["year_MWh"] = "404642.471"
                else:
                    data["inventory"]["table_3_37_Gg"]["2021"] = "119.1"
                audit.analyze(data)

    def test_default_mixes(self):
        try:
            import yaml
        except ImportError:
            self.skipTest("Install PyYAML for the optional repository check")
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            zones = repo / "config" / "zones"
            zones.mkdir(parents=True)
            defaults = {
                "emissionFactors": {
                    k: {"geothermal": {"value": v}}
                    for k, v in (("direct", 0), ("lifecycle", 38))
                }
            }
            cr = {
                "emissionFactors": {"direct": {}, "lifecycle": {}},
                "fallbackZoneMixes": {
                    "powerOriginRatios": [
                        {"datetime": date, "value": {"geothermal": ratio}}
                        for date, ratio in [("2021-01-01", 0.2), ("2024-01-01", 0.1)]
                    ]
                },
            }
            (repo / "config" / "defaults.yaml").write_text(yaml.safe_dump(defaults))
            path = zones / "CR.yaml"
            path.write_text(yaml.safe_dump(cr))
            result = audit.sensitivity(repo, self.result)
            self.assertEqual(
                result["fallback_mix_only"]["2024-01-01"][
                    "illustrative_change_g_per_mix_kWh"
                ],
                D("6.921"),
            )
            cr["emissionFactors"]["direct"]["geothermal"] = {"value": 5}
            path.write_text(yaml.safe_dump(cr))
            with self.assertRaisesRegex(ValueError, "override"):
                audit.sensitivity(repo, self.result)


class SourceTests(unittest.TestCase):
    def test_spanish_number_format(self):
        self.assertEqual(collect.number("1 601 729,16"), "1601729.16")
        self.assertEqual(collect.number("122,0"), "122.0")
        for value in ("1.21", "1 1,01", "-", "3,2%"):
            with self.assertRaises(ValueError):
                collect.number(value)

    def test_monthly_cells(self):
        valid = "34 039,680 " + "- " * 11 + "34 039,680"
        row = collect.generation(valid)
        self.assertEqual(row[0], row[-1])
        self.assertIsNone(row[1])
        for bad in (
            valid + " -",
            valid.replace("- ", "", 1),
            valid.replace("-", "missing", 1),
        ):
            with self.assertRaises(ValueError):
                collect.generation(bad)

    def test_ambiguous_table(self):
        for text in ("", "A\nA"):
            with self.assertRaises(ValueError):
                collect.one(text, "^A$")

    def test_station_block_layouts(self):
        def block(year: str, wrapped: bool = False) -> str:
            labels = collect.STATIONS[:-1] if year == "2017" else collect.STATIONS

            def line(n: int) -> str:
                value = f"{n},200.001" if year == "2017" else f"{n} 200,001"
                annual = "14,400.012" if year == "2017" else "14 400,012"
                return " ".join([value] * 12 + [annual])

            rows = [f"{k} {line(1)}" for k in labels]
            if wrapped:
                rows[0] = line(1) + "\nMiravalles I"
            total = "7,200.006" if year == "2017" else "8 400,007"
            annual = "86,400.072" if year == "2017" else "100 800,084"
            rows.extend(["Subtotal " + " ".join([total] * 12 + [annual]), "Subtotal 0"])
            return "\n".join(rows)

        for year, wrapped in (
            ("2017", False),
            ("2019", True),
            ("2019", False),
            ("2020", False),
        ):
            text = block(year, wrapped)
            record = collect.ice_annual(year, text)
            self.assertEqual(record["stations_MWh"]["Miravalles I"], "14400.012")
            self.assertEqual(len(record["stations_MWh"]), 6 if year == "2017" else 7)
            with self.assertRaises(ValueError):
                collect.ice_annual(year, text.replace("001", "011", 1))
            with self.assertRaises(ValueError):
                collect.ice_annual(year, text.replace("Subtotal ", "Total "))
            with self.assertRaises(ValueError):
                collect.ice_annual(year, text.replace("Miravalles V", "Pailas"))
        with self.assertRaises(ValueError):
            collect.ice_annual(
                "2017", block("2017").replace("1,200.001", "1.200,001", 1)
            )

    def test_source_integrity(self):
        with (
            tempfile.TemporaryDirectory() as d,
            patch.object(collect, "urlopen") as network,
        ):
            folder = Path(d)
            with self.assertRaises(FileNotFoundError):
                collect.get_file("inventory", folder, False)
            path = folder / "inventory.pdf"
            path.write_bytes(b"%PDF changed")
            with self.assertRaisesRegex(ValueError, "differs"):
                collect.get_file("inventory", folder, True)
            network.assert_not_called()
            self.assertEqual(path.read_bytes(), b"%PDF changed")
