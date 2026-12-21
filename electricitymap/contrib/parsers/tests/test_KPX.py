from datetime import UTC, datetime

import pytest
from requests_mock import GET, POST

from electricitymap.contrib.parsers.KPX import (
    HISTORICAL_PRODUCTION_URL,
    PRICE_URL,
    REAL_TIME_URL,
    fetch_consumption,
    fetch_price,
    fetch_production,
)
from electricitymap.contrib.parsers.lib.exceptions import ParserException
from electricitymap.contrib.types import ZoneKey


@pytest.fixture()
def mock_response_as_realtime(requests_mock):
    with open(
        "electricitymap/contrib/parsers/tests/mocks/KPX/realtime.html", "rb"
    ) as mock:
        requests_mock.register_uri(GET, REAL_TIME_URL, content=mock.read())


@pytest.fixture()
def mock_response_as_historical(requests_mock):
    with open(
        "electricitymap/contrib/parsers/tests/mocks/KPX/historical.html", "rb"
    ) as mock:
        requests_mock.register_uri(POST, HISTORICAL_PRODUCTION_URL, content=mock.read())
        requests_mock.register_uri(GET, HISTORICAL_PRODUCTION_URL, content=None)


def test_fetch_consumption_realtime(session, snapshot, mock_response_as_realtime):
    assert snapshot == fetch_consumption(ZoneKey("KR"), session)


def test_fetch_production_realtime(session, snapshot, mock_response_as_realtime):
    assert snapshot == fetch_production(ZoneKey("KR"), session)


def test_production_historical(session, snapshot, mock_response_as_historical):
    dt = datetime(2023, 9, 1, 0, 0, 0, tzinfo=UTC)
    assert snapshot == fetch_production(ZoneKey("KR"), session, dt)


def test_production_historical_asks_for_the_korean_day(
    session, mock_response_as_historical, requests_mock
):
    # 23:00 UTC is already the next morning in Korea, and the site is queried
    # by Korean calendar day.
    dt = datetime(2023, 8, 31, 23, 0, 0, tzinfo=UTC)
    fetch_production(ZoneKey("KR"), session, dt)
    assert "view_sdate=2023-09-01" in requests_mock.last_request.text
    assert "view_edate=2023-09-01" in requests_mock.last_request.text
