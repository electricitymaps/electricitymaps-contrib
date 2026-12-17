from datetime import UTC, datetime, timedelta
from importlib import resources
from json import loads

import pytest
from requests_mock import GET

from electricitymap.contrib.parsers import DK
from electricitymap.contrib.types import ZoneKey


@pytest.fixture(autouse=True)
def clear_production_cache():
    DK._production_cache.clear()


@pytest.fixture(autouse=True)
def mock_response(requests_mock):
    requests_mock.register_uri(
        GET,
        DK.EXCHANGE_URL,
        json=loads(
            resources.files("electricitymap.contrib.parsers.tests.mocks.DK")
            .joinpath("ElectricityProdex5MinRealtime.json")
            .read_text()
        ),
    )

    requests_mock.register_uri(
        GET,
        DK.FORECAST_URL,
        json=loads(
            resources.files("electricitymap.contrib.parsers.tests.mocks.DK")
            .joinpath("Forecasts_5Min.json")
            .read_text()
        ),
    )

    requests_mock.register_uri(
        GET,
        DK.PRODUCTION_URL,
        json=loads(
            resources.files("electricitymap.contrib.parsers.tests.mocks.DK")
            .joinpath("GenerationProdTypeExchange.json")
            .read_text()
        ),
    )


def test_fetch_exchange(session, snapshot):
    target_datetime = datetime(2025, 2, 21)

    assert snapshot == DK.fetch_exchange(
        "DK-DK2",
        "SE-SE4",
        session=session,
        target_datetime=target_datetime,
    )


def test_fetch_forecast(session, snapshot):
    target_datetime = datetime(2025, 2, 21)

    assert snapshot == DK.fetch_wind_solar_forecasts(
        "DK-DK1",
        session=session,
        target_datetime=target_datetime,
    )


def test_fetch_production(session, snapshot):
    assert snapshot == DK.fetch_production(
        ZoneKey("DK-DK2"),
        session=session,
        target_datetime=datetime(2026, 12, 1, tzinfo=UTC),
    )


def test_fetch_production_shares_one_request_between_zones(session, requests_mock):
    target_datetime = datetime(2026, 12, 1, tzinfo=UTC)

    dk1, dk2 = (
        DK.fetch_production(ZoneKey(zone), session, target_datetime)
        for zone in ("DK-DK1", "DK-DK2")
    )

    assert requests_mock.call_count == 1
    assert requests_mock.last_request.timeout == DK.PRODUCTION_TIMEOUT.total_seconds()
    assert {event["zoneKey"] for event in dk1} == {"DK-DK1"}
    assert {event["zoneKey"] for event in dk2} == {"DK-DK2"}
    assert [e["datetime"] for e in dk1] == [e["datetime"] for e in dk2]
    assert dk1[0]["production"] != dk2[0]["production"]


def test_fetch_production_requests_again_after_a_failure(session, requests_mock):
    target_datetime = datetime(2026, 12, 1, tzinfo=UTC)
    requests_mock.get(
        DK.PRODUCTION_URL,
        [
            {"status_code": 429, "text": "Rate limit is exceeded."},
            {"json": _production_response(target_datetime - timedelta(hours=1))},
        ],
    )

    with pytest.raises(DK.ParserException, match="429"):
        DK.fetch_production(ZoneKey("DK-DK1"), session, target_datetime)
    assert DK.fetch_production(ZoneKey("DK-DK1"), session, target_datetime)


@pytest.mark.parametrize("is_refetch", [True, False])
def test_fetch_production_window_and_retries(session, requests_mock, is_refetch):
    now = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)
    window = DK.PRODUCTION_REFETCH_WINDOW if is_refetch else DK.PRODUCTION_LOOKBACK
    inside = now - window + timedelta(hours=1)
    outside = now - window - timedelta(hours=1)
    requests_mock.get(DK.PRODUCTION_URL, json=_production_response(inside, outside))

    production = DK.fetch_production(
        ZoneKey("DK-DK1"), session, target_datetime=now if is_refetch else None
    )

    assert [event["datetime"] for event in production] == [inside]
    # Live calls must fail fast instead of waiting out the rate limit.
    retries = session.adapters["https://"].max_retries
    assert retries.is_retry("GET", 429) == is_refetch


def _production_response(*hours: datetime) -> dict:
    modes = dict.fromkeys(DK.PRODUCTION_MODE_MAPPING, 1.0)
    return {
        "records": [
            {
                "TimeUTC": hour.strftime("%Y-%m-%dT%H:%M:%S"),
                "PriceArea": "DK1",
                **modes,
            }
            for hour in hours
        ]
    }


def test_fetch_exchange_unsupported_pair():
    with pytest.raises(DK.ParserException) as exc_info:
        DK.fetch_exchange("DK-DK1", "FR")
    assert "Only able to fetch data for exchanges that are connected to Denmark" in str(
        exc_info.value
    )


def test_fetch_forecast_unsupported_zone():
    with pytest.raises(DK.ParserException) as exc_info:
        DK.fetch_wind_solar_forecasts("FR")
    assert "Only able to fetch forecasts for zones" in str(exc_info.value)


def test_fetch_data_no_records_none_datetime(requests_mock):
    requests_mock.register_uri(
        GET,
        DK.EXCHANGE_URL,
        json={"total": 0, "records": []},
    )
    with pytest.raises(DK.ParserException) as exc_info:
        DK.fetch_exchange("DK-DK2", "SE-SE4", target_datetime=None)
    assert "No exchange data was returned for" in str(exc_info.value)


def test_fetch_data_http_error_none_datetime(requests_mock):
    requests_mock.register_uri(
        GET,
        DK.EXCHANGE_URL,
        status_code=500,
    )
    with pytest.raises(DK.ParserException) as exc_info:
        DK.fetch_exchange("DK-DK2", "SE-SE4", target_datetime=None)
    assert "No exchange data was returned for" in str(exc_info.value)
