import logging
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from freezegun import freeze_time
from requests_mock import GET

from electricitymap.contrib.parsers.CA_BC import TIMEZONE, fetch_consumption
from electricitymap.contrib.parsers.lib.exceptions import ParserException
from electricitymap.contrib.types import ZoneKey

MOCKS = Path(__file__).parent / "mocks" / "CA_BC"
ZONE_KEY = ZoneKey("CA-BC")

INDEX_URL = "https://www.bchydro.com/energy-in-bc/operations/transmission/transmission-system/balancing-authority-load-data/historical-transmission-data.html"
REPORTS_URL = "https://www.bchydro.com/content/dam/BCHydro/customer-portal/documents/corporate/suppliers/transmission-system/balancing_authority_load_data"
REPORT_URLS = {
    2024: f"{REPORTS_URL}/Historical%20Transmission%20Data/BalancingAuthorityLoad%202024.xls",
    2025: f"{REPORTS_URL}/Historical%20Transmission%20Data/BalancingAuthorityLoad%202025.xls",
    2026: f"{REPORTS_URL}/BalancingAuthorityLoad%202026.xls",
}


@pytest.fixture
def index_html():
    return MOCKS.joinpath("index.html").read_text(encoding="utf-8")


@pytest.fixture(autouse=True)
def mock_reports(requests_mock, index_html):
    requests_mock.register_uri(GET, INDEX_URL, text=index_html)
    for year, url in REPORT_URLS.items():
        requests_mock.register_uri(
            GET, url, content=MOCKS.joinpath(f"{year}.xls").read_bytes()
        )


def _assert_consecutive_hours(events, start: datetime, count: int):
    start = start.astimezone(UTC)
    assert [event["datetime"].astimezone(UTC) for event in events] == [
        start + timedelta(hours=i) for i in range(count)
    ]


@pytest.mark.parametrize(
    "day, hours, first_values",
    [
        pytest.param(datetime(2026, 1, 1), 24, [8188, 8091], id="regular day"),
        # There is no HE 2, HE 3 is the hour starting at 01:00 PST.
        pytest.param(datetime(2026, 3, 8), 23, [5897, 5884, 5904], id="spring"),
        # HE 2 is followed by HE 2*, the repeated hour.
        pytest.param(
            datetime(2024, 11, 3), 25, [6635, 6524, 6452, 6475], id="autumn 2024"
        ),
        # HE 2* is listed before HE 2.
        pytest.param(
            datetime(2025, 11, 2), 25, [7043, 6859, 6759, 6720], id="autumn 2025"
        ),
        # British Columbia stopped changing its clocks after March 2026.
        pytest.param(datetime(2026, 11, 1), 24, [6954, 6834, 6752], id="autumn 2026"),
    ],
)
def test_fetch_consumption_returns_every_hour_of_the_day(
    session, day, hours, first_values
):
    start = day.replace(tzinfo=TIMEZONE)
    end = (day + timedelta(hours=23)).replace(tzinfo=TIMEZONE)

    events = fetch_consumption(ZONE_KEY, session=session, target_datetime=end)

    events = [event for event in events if event["datetime"] >= start]
    _assert_consecutive_hours(events, start, hours)
    assert [e["consumption"] for e in events[: len(first_values)]] == first_values


@pytest.mark.parametrize(
    "target_datetime",
    [
        datetime(2026, 1, 1, 12, tzinfo=TIMEZONE),
        # The range starts on January 1st in UTC but on December 31st in local time.
        datetime(2026, 1, 2, 3, tzinfo=UTC),
    ],
)
def test_fetch_consumption_across_years(session, target_datetime):
    events = fetch_consumption(
        ZONE_KEY, session=session, target_datetime=target_datetime
    )

    _assert_consecutive_hours(events, target_datetime - timedelta(days=1), 25)


def test_fetch_consumption_reads_naive_target_datetime_as_utc(session):
    events = fetch_consumption(
        ZONE_KEY, session=session, target_datetime=datetime(2026, 1, 2, 3)
    )

    _assert_consecutive_hours(events, datetime(2026, 1, 1, 3, tzinfo=UTC), 25)


@pytest.mark.parametrize(
    "path",
    [
        "BalancingAuthorityLoad2026.xls",
        "BalancingAuthorityLoad 2026.1.xls",
        "Historical%20Transmission%20Data/BalancingAuthorityLoad%202026.xls",
    ],
)
def test_fetch_consumption_follows_the_listed_file_name(
    requests_mock, session, index_html, path
):
    requests_mock.register_uri(
        GET, INDEX_URL, text=index_html.replace("BalancingAuthorityLoad 2026.xls", path)
    )
    requests_mock.register_uri(GET, REPORT_URLS[2026], status_code=404)
    requests_mock.register_uri(
        GET,
        f"{REPORTS_URL}/{path.replace(' ', '%20')}",
        content=MOCKS.joinpath("2026.xls").read_bytes(),
    )

    events = fetch_consumption(
        ZONE_KEY,
        session=session,
        target_datetime=datetime(2026, 1, 1, 23, tzinfo=TIMEZONE),
    )

    assert len(events) == 25


@pytest.fixture
def index_without_2026(requests_mock, index_html):
    lines = [line for line in index_html.splitlines() if "2026" not in line]
    requests_mock.register_uri(GET, INDEX_URL, text="\n".join(lines))


@freeze_time("2026-01-20 12:00:00")
def test_fetch_consumption_before_the_new_year_report_is_published(
    session, index_without_2026, caplog
):
    with caplog.at_level(logging.WARNING):
        events = fetch_consumption(ZONE_KEY, session=session)

    _assert_consecutive_hours(events, datetime(2025, 12, 31, tzinfo=TIMEZONE), 24)
    assert "2026" in caplog.text


def test_fetch_consumption_raises_when_no_report_is_listed(session, index_without_2026):
    with pytest.raises(ParserException, match="2026"):
        fetch_consumption(
            ZONE_KEY,
            session=session,
            target_datetime=datetime(2026, 1, 15, tzinfo=TIMEZONE),
        )


@pytest.mark.parametrize("url", [INDEX_URL, REPORT_URLS[2026]])
def test_fetch_consumption_raises_on_http_error(requests_mock, session, url):
    requests_mock.register_uri(GET, url, status_code=500)

    with pytest.raises(ParserException, match="500"):
        fetch_consumption(
            ZONE_KEY,
            session=session,
            target_datetime=datetime(2026, 3, 8, 12, tzinfo=TIMEZONE),
        )


def test_fetch_consumption_raises_on_html_report(requests_mock, session):
    # Missing files redirect to an HTML error page with a 200 status code.
    requests_mock.register_uri(
        GET, REPORT_URLS[2026], text="<!DOCTYPE html><html><body>404</body></html>"
    )

    with pytest.raises(ParserException, match="not an Excel file"):
        fetch_consumption(
            ZONE_KEY,
            session=session,
            target_datetime=datetime(2026, 3, 8, 12, tzinfo=TIMEZONE),
        )
