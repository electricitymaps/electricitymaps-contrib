from datetime import UTC, datetime

import pytest

from electricitymap.contrib.parsers.ELEXON import parse_datetime


@pytest.mark.parametrize(
    ("settlement_date", "settlement_period", "expected"),
    [
        ("2025-01-15", 1, datetime(2025, 1, 15, 0, 0, tzinfo=UTC)),
        ("2025-06-21", 1, datetime(2025, 6, 20, 23, 0, tzinfo=UTC)),
        ("2025-06-21", 9, datetime(2025, 6, 21, 3, 0, tzinfo=UTC)),
        # Spring clock change: 46 periods, clocks jump after period 2.
        ("2025-03-30", 2, datetime(2025, 3, 30, 0, 30, tzinfo=UTC)),
        ("2025-03-30", 3, datetime(2025, 3, 30, 1, 0, tzinfo=UTC)),
        ("2025-03-30", 46, datetime(2025, 3, 30, 22, 30, tzinfo=UTC)),
        # Autumn clock change: 50 periods, 01:00-02:00 local time happens twice.
        ("2025-10-26", 1, datetime(2025, 10, 25, 23, 0, tzinfo=UTC)),
        ("2025-10-26", 5, datetime(2025, 10, 26, 1, 0, tzinfo=UTC)),
        ("2025-10-26", 50, datetime(2025, 10, 26, 23, 30, tzinfo=UTC)),
    ],
)
def test_parse_datetime_matches_elexon_utc_start_time(
    settlement_date: str, settlement_period: int, expected: datetime
):
    """Expected values are the UTC startTime Elexon's /demand/outturn returns."""
    assert parse_datetime(settlement_date, settlement_period) == expected
