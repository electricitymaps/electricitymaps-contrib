from datetime import datetime
from importlib import resources

from requests_mock import GET, POST

from electricitymap.contrib.parsers.ESTADISTICO_UT import (
    DAILY_OPERATION_URL,
    ZONE_INFO,
    fetch_production,
)


def test_fetch_production_live(requests_mock, session, snapshot):
    requests_mock.register_uri(
        GET,
        DAILY_OPERATION_URL,
        text=resources.files(
            "electricitymap.contrib.parsers.tests.mocks.ESTADISTICO_UT"
        )
        .joinpath("get_live.html")
        .read_text(),
    )
    requests_mock.register_uri(
        POST,
        DAILY_OPERATION_URL,
        text=resources.files(
            "electricitymap.contrib.parsers.tests.mocks.ESTADISTICO_UT"
        )
        .joinpath("post_live.html")
        .read_text(),
    )
    assert snapshot == fetch_production(session=session)


def test_fetch_production_historical(requests_mock, session, snapshot):
    dt = datetime.fromisoformat("2025-01-01").replace(tzinfo=ZONE_INFO)

    requests_mock.register_uri(
        GET,
        DAILY_OPERATION_URL,
        text=resources.files(
            "electricitymap.contrib.parsers.tests.mocks.ESTADISTICO_UT"
        )
        .joinpath("get_historical.html")
        .read_text(),
    )
    requests_mock.register_uri(
        POST,
        DAILY_OPERATION_URL,
        text=resources.files(
            "electricitymap.contrib.parsers.tests.mocks.ESTADISTICO_UT"
        )
        .joinpath("post_historical.html")
        .read_text(),
    )

    assert snapshot == fetch_production(session=session, target_datetime=dt)


def test_fetch_production_with_javascript_escapes_in_remarks(requests_mock, session):
    # 2026-11-19: a free-text remark has JavaScript escapes like "\-", which
    # aren't valid JSON.
    mocks = resources.files("electricitymap.contrib.parsers.tests.mocks.ESTADISTICO_UT")
    requests_mock.register_uri(
        GET,
        DAILY_OPERATION_URL,
        text=mocks.joinpath("get_historical.html").read_text(),
    )
    requests_mock.register_uri(
        POST,
        DAILY_OPERATION_URL,
        text=mocks.joinpath("post_with_remarks.html").read_text(),
    )
    dt = datetime.fromisoformat("2026-11-19").replace(tzinfo=ZONE_INFO)

    result = fetch_production(session=session, target_datetime=dt)

    assert len(result) == 24
    assert result[0]["datetime"] == dt
    assert result[12]["production"]["geothermal"] > 0
