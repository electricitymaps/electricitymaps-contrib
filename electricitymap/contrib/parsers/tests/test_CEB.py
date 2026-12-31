import json
from datetime import UTC, datetime
from importlib import resources

import pytest
from freezegun import freeze_time
from requests_mock import ANY, GET

from electricitymap.contrib.parsers.CEB import fetch_production
from electricitymap.contrib.types import ZoneKey


@pytest.fixture(autouse=True)
def mock_response(requests_mock):
    requests_mock.register_uri(
        GET,
        ANY,
        json=json.loads(
            resources.files("electricitymap.contrib.parsers.tests.mocks.CEB")
            .joinpath("response.json")
            .read_text()
        ),
    )


def test_production(session, snapshot):
    assert snapshot == fetch_production(ZoneKey("LK"), session=session)


@pytest.mark.parametrize(
    ("target_datetime", "expected_date"),
    [
        (datetime(2026, 11, 20, 18, 29, 59, tzinfo=UTC), "2026-11-20"),
        (datetime(2026, 11, 20, 18, 30, tzinfo=UTC), "2026-11-21"),
        (datetime(2026, 11, 20, 18, 30), "2026-11-21"),  # Naive datetimes are UTC
        (None, "2026-11-21"),
    ],
)
@freeze_time("2026-11-20 18:30:00+00:00")
def test_requests_colombo_date(session, requests_mock, target_datetime, expected_date):
    fetch_production(session=session, target_datetime=target_datetime)

    assert requests_mock.last_request.qs["date"] == [expected_date]
