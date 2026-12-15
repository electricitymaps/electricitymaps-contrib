import json
from datetime import datetime
from importlib import resources

import pytest
from freezegun import freeze_time
from requests_mock import GET

from electricitymap.contrib.parsers.CNDC import (
    DATA_URL,
    SERIES,
    fetch_generation_forecast,
    fetch_production,
    tz_bo,
)
from electricitymap.contrib.parsers.lib.exceptions import ParserException
from electricitymap.contrib.types import ZoneKey


@pytest.fixture(autouse=True)
def target_datetime():
    yield datetime(2026, 12, 15, tzinfo=tz_bo)


@pytest.fixture(autouse=True)
def mock_response(requests_mock, target_datetime):
    requests_mock.register_uri(
        GET,
        DATA_URL.format(target_datetime.strftime("%Y-%m-%d")),
        json=json.loads(
            resources.files("electricitymap.contrib.parsers.tests.mocks.CNDC")
            .joinpath("data.json")
            .read_text()
        ),
    )


def test_fetch_generation_forecast(session, snapshot, target_datetime):
    assert snapshot == fetch_generation_forecast(
        ZoneKey("BO"),
        session=session,
        target_datetime=target_datetime,
    )


@freeze_time("2026-12-15 16:00:00")  # 12:00 in La Paz, the day is in progress
def test_fetch_production(session, snapshot, target_datetime):
    assert snapshot == fetch_production(
        ZoneKey("BO"),
        session=session,
        target_datetime=target_datetime,
    )


@pytest.mark.parametrize(
    "payload",
    [
        [],
        [{"codigo": "TOT", "valores": [1] * 96}],
        [{"codigo": code, "valores": [1] * 95} for code in SERIES],
    ],
    ids=["empty", "missing_series", "wrong_length"],
)
def test_fetch_production_raises_on_bad_payload(
    session, requests_mock, target_datetime, payload
):
    requests_mock.register_uri(
        GET, DATA_URL.format(target_datetime.strftime("%Y-%m-%d")), json=payload
    )
    with pytest.raises(ParserException):
        fetch_production(
            ZoneKey("BO"), session=session, target_datetime=target_datetime
        )


@freeze_time("2026-12-16 04:10:00")  # 00:10 in La Paz, today has no data yet
def test_fetch_production_live_after_midnight(session, requests_mock):
    requests_mock.register_uri(GET, DATA_URL.format("2026-12-16"), json=[])
    production = fetch_production(ZoneKey("BO"), session=session)
    assert len(production) == 11
    assert {event["datetime"].date().isoformat() for event in production} == {
        "2026-12-15"
    }


@pytest.mark.parametrize(
    "now, expected_hours",
    [
        ("2026-12-16 05:00:00", 24),  # 01:00 the next day in La Paz, the day is final
        ("2026-12-16 03:50:00", 23),  # 23:50 in La Paz, hour 23 is in progress
    ],
)
def test_fetch_production_permanent_missing_slot(
    session, requests_mock, target_datetime, now, expected_hours
):
    payload = [{"codigo": code, "valores": [1] * 95 + [-1]} for code in SERIES]
    requests_mock.register_uri(
        GET, DATA_URL.format(target_datetime.strftime("%Y-%m-%d")), json=payload
    )
    with freeze_time(now):
        production = fetch_production(
            ZoneKey("BO"), session=session, target_datetime=target_datetime
        )
    assert len(production) == expected_hours
