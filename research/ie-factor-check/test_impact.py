"""Offline tests of the #8820 impact calculation."""

import io
import unittest
from decimal import Decimal as D
from unittest.mock import patch

import impact

TOTALS = """zone,year,ci_old_lifecycle,ci_new_lifecycle,ci_old_direct,ci_new_direct,total_gwh,delta_lifecycle,pct_lifecycle,delta_direct,pct_direct
IE,2022,404.88,589.42,327.47,509.03,31824.31,184.54,45.58,181.56,55.44
"""
DRIVERS = """zone,year,mode,old_lifecycle,new_lifecycle,contribution_lifecycle
IE,2022,gas,532.38,792.77,127.47
IE,2022,coal,1111.08,1682.65,54.1
IE,2022,oil,1228.56,1357.28,2.97
"""


def load(drivers=DRIVERS, totals=TOTALS):
    # Use the same numbers as placeholders for five earlier years in this fixture.
    header, row = totals.splitlines()
    data = [row.replace("2022", str(year)) for year in range(2017, 2023)]
    raw = {
        impact.TOTALS: (
            "\n".join([header, *data, row.replace("IE,", "GB,")]) + "\n"
        ).encode(),
        impact.DRIVERS: drivers.encode(),
    }
    return impact.published(raw.__getitem__)


class TestImpact(unittest.TestCase):
    def test_ie_direct(self):
        rows, _ = load()
        self.assertEqual(len(rows), 6)
        before, after = impact.tonnes(rows[-1])
        self.assertEqual(before, D("10421506.7957"))
        self.assertEqual(after, D("16199528.5193"))
        self.assertEqual(after - before, D("5778021.7236"))

    def test_lifecycle_is_separate(self):
        rows, modes = load()
        year = rows[-1]
        total = sum(v[2] for v in modes.values())
        self.assertEqual(total, year["delta_lifecycle"])
        self.assertNotEqual(total, year["delta_direct"])

    def test_rounding(self):
        rows, modes = load()
        total = rows[-1]["total_gwh"]
        for fuel, value in [
            ("gas", "15579.11"),
            ("coal", "3012.22"),
            ("oil", "734.29"),
        ]:
            with self.subTest(fuel=fuel):
                low, center, high = impact.exposure(total, *modes[fuel])
                self.assertEqual(round(center, 2), D(value))
                self.assertLess(low, center)
                self.assertGreater(high, center)

    def test_guard_against_dividing_by_small_change(self):
        with self.assertRaises(ValueError):
            impact.exposure(D("100"), D("1"), D("1.01"), D("1"))

    def test_source_drift(self):
        with (
            patch.object(impact, "urlopen", return_value=io.BytesIO(b"revision")),
            self.assertRaisesRegex(ValueError, "revision changed"),
        ):
            impact.supplied(impact.TOTALS)

    def test_unexpected_inputs(self):
        with self.assertRaisesRegex(ValueError, "Duplicate gas"):
            load(DRIVERS + DRIVERS.splitlines()[1] + "\n")
        with self.assertRaisesRegex(ValueError, "Unexpected 2022 modes"):
            load(DRIVERS.replace("IE,2022,oil", "IE,2023,oil"))
        with self.assertRaisesRegex(ValueError, "Inconsistent direct"):
            load(totals=TOTALS.replace("181.56", "184.54"))
        with self.assertRaisesRegex(ValueError, "do not sum"):
            impact.describe(*load(DRIVERS.replace("127.47", "127.57")))


if __name__ == "__main__":
    unittest.main()
