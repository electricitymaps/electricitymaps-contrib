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


def test_fetch_consumption_raises_on_http_error(session, requests_mock):
    requests_mock.register_uri(GET, REAL_TIME_URL, status_code=503)
    with pytest.raises(ParserException, match="HTTP 503"):
        fetch_consumption(ZoneKey("KR"), session)


def test_fetch_price_raises_on_http_error(session, requests_mock):
    requests_mock.register_uri(GET, PRICE_URL, status_code=500)
    with pytest.raises(ParserException, match="HTTP 500"):
        fetch_price(ZoneKey("KR"), session)


def test_fetch_production_realtime_raises_on_http_error(session, requests_mock):
    requests_mock.register_uri(GET, REAL_TIME_URL, status_code=503)
    with pytest.raises(ParserException, match="HTTP 503"):
        fetch_production(ZoneKey("KR"), session)


def test_production_historical_raises_on_http_error(session, requests_mock):
    requests_mock.register_uri(GET, HISTORICAL_PRODUCTION_URL, content=None)
    requests_mock.register_uri(POST, HISTORICAL_PRODUCTION_URL, status_code=403)
    dt = datetime(2023, 9, 1, 0, 0, 0, tzinfo=UTC)
    with pytest.raises(ParserException, match="HTTP 403"):
        fetch_production(ZoneKey("KR"), session, dt)


def test_fetch_production_raises_without_production_data(session, requests_mock):
    requests_mock.register_uri(GET, REAL_TIME_URL, text="<html></html>")
    with pytest.raises(ParserException, match="Could not find production data"):
        fetch_production(ZoneKey("KR"), session)
