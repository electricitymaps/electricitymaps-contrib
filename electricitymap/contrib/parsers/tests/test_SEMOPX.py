import json
from datetime import UTC, datetime, timedelta
from importlib import resources

import pytest
from freezegun import freeze_time
from requests_mock import GET

from electricitymap.contrib.parsers.lib.exceptions import ParserException
from electricitymap.contrib.parsers.SEMOPX import (
    DA_PREFIX,
    DOCUMENT_URL,
    LIST_URL,
    fetch_price,
    fetch_price_day_ahead,
    parse_market_result,
)
from electricitymap.contrib.types import DayAheadAuction, ZoneKey

MOCKS = resources.files("electricitymap.contrib.parsers.tests.mocks.SEMOPX")
TARGET = datetime(2026, 12, 18, 12, tzinfo=UTC)
# The day-ahead files of the listing fixture that should be read: the one for
# delivery day 17 December and the later of the two for 18 December.
DA_17 = DA_PREFIX + "20261216110000_20261216115501.csv"
DA_18 = DA_PREFIX + "20261217110000_20261217115501.csv"


def _mock(name: str) -> dict:
    return json.loads(MOCKS.joinpath(name).read_text())


def _register_fixtures(requests_mock):
    """Mocks the listing and the two day-ahead documents that should be read.

    The listing also holds an intraday file and an earlier day-ahead file for 18
    December. Neither is mocked, so requesting one of them fails the test.
    """
    requests_mock.register_uri(GET, LIST_URL, json=_mock("static_reports.json"))
    for name in (DA_17, DA_18):
        requests_mock.register_uri(
            GET, DOCUMENT_URL + name, json=_mock(name.removesuffix(".csv") + ".json")
        )


def _listing(*names: str, page: int = 1, total_pages: int = 1) -> dict:
    """A listing page with one file per delivery day, from 17 December on."""
    items = [
        {
            "ResourceName": name,
            "Date": f"2026-12-{17 + (page - 1) + index}T11:00:00",
            "PublishTime": "2026-12-20T01:00:04",
        }
        for index, name in enumerate(names)
    ]
    return {
        "pagination": {"currentPage": page, "totalPages": total_pages},
        "items": items,
    }


def _document(markets: dict[str, list[float]], resolution: int = 30) -> dict:
    """A market result with the given EUR index prices per market, starting at
    2026-12-17 23:00 UTC. A GBP block comes first, as a block that must be skipped."""
    first = datetime(2026, 12, 17, 23, tzinfo=UTC)
    rows = []
    for market, prices in markets.items():
        starts = [
            (first + index * timedelta(minutes=resolution)).strftime(
                "%Y-%m-%dT%H:%M:%SZ"
            )
            for index in range(len(prices))
        ]
        rows.append(
            [
                ["Market", market],
                ["Index prices", resolution, "GBP"],
                starts,
                [price - 20 for price in prices],
                ["Index prices", resolution, "EUR"],
                starts,
                prices,
            ]
        )
    return {"rows": rows}


def _register_document(requests_mock, document: dict):
    """Mocks a listing with a single day-ahead file holding ``document``."""
    requests_mock.register_uri(GET, LIST_URL, json=_listing(DA_18))
    requests_mock.register_uri(GET, DOCUMENT_URL + DA_18, json=document)


def test_fetch_price_day_ahead(requests_mock, session, snapshot):
    _register_fixtures(requests_mock)

    rows = fetch_price_day_ahead(ZoneKey("IE"), session, target_datetime=TARGET)

    assert snapshot == rows
    # The first four half-hours of delivery days 17 and 18 December.
    assert len(rows) == 8
    # A delivery day starts at 23:00 UTC of the day before in winter.
    assert rows[0]["datetime"] == datetime(2026, 12, 16, 23, tzinfo=UTC)
    assert rows[0]["price"] == 174.11
    for row in rows:
        assert row["end_datetime"] - row["datetime"] == timedelta(minutes=30)
        assert row["auction"] == DayAheadAuction.SEMOPX_DA
        assert row["currency"] == "EUR"


def test_fetch_price(requests_mock, session):
    _register_fixtures(requests_mock)

    rows = fetch_price(ZoneKey("IE"), session, target_datetime=TARGET)
    day_ahead_rows = fetch_price_day_ahead(
        ZoneKey("IE"), session, target_datetime=TARGET
    )

    def key(row):
        return row["datetime"], row["end_datetime"], row["price"]

    assert [key(row) for row in rows] == [key(row) for row in day_ahead_rows]
    for row in rows:
        assert row["currency"] == "EUR"
        assert row["source"] == "semopx.com"
        assert "auction" not in row


@pytest.mark.parametrize(
    ("zone_key", "expected_prices"),
    [
        ("IE", [100.0, 101.0]),
        ("IE-SEM", [100.0, 101.0]),
        ("GB-NIR", [200.0, 201.0]),
    ],
)
def test_zone_reads_its_own_market(requests_mock, session, zone_key, expected_prices):
    _register_document(
        requests_mock,
        _document({"NI-DA": [200.0, 201.0], "ROI-DA": [100.0, 101.0]}),
    )

    rows = fetch_price_day_ahead(ZoneKey(zone_key), session, target_datetime=TARGET)

    assert [row["price"] for row in rows] == expected_prices
    assert {row["zoneKey"] for row in rows} == {zone_key}


def test_end_datetime_follows_the_resolution_of_the_file():
    # The resolution is read from the block header, not assumed to be 30 minutes.
    prices = parse_market_result(
        _document({"ROI-DA": [100.0, 101.0, 102.0]}, resolution=15), "ROI-DA"
    )

    start = datetime(2026, 12, 17, 23, tzinfo=UTC)
    quarter = timedelta(minutes=15)
    assert prices == [
        (start, start + quarter, 100.0),
        (start + quarter, start + 2 * quarter, 101.0),
        (start + 2 * quarter, start + 3 * quarter, 102.0),
    ]


def test_reads_only_the_latest_day_ahead_file_of_each_delivery_day(
    requests_mock, session
):
    _register_fixtures(requests_mock)

    fetch_price_day_ahead(ZoneKey("IE"), session, target_datetime=TARGET)

    documents = [
        request.url.removeprefix(DOCUMENT_URL)
        for request in requests_mock.request_history
        if "static-reports" not in request.url
    ]
    # Not the intraday file, nor the day-ahead file for 18 December published
    # earlier, which the listing returns after the later one.
    assert documents == [DA_17, DA_18]


@freeze_time("2026-12-18 12:00:00")
def test_live_run_lists_delivery_days_up_to_tomorrow(requests_mock, session):
    _register_fixtures(requests_mock)

    fetch_price_day_ahead(ZoneKey("IE"), session)

    query = requests_mock.request_history[0].qs
    # Bounds carry a time: a bare date as the upper bound would drop tomorrow's file.
    assert query["date"] == [">=2026-12-16t00:00:00<=2026-12-19t23:59:59"]
    assert query["dpug_id"] == ["ea-001"]
    assert query["excludedelayedpublication"] == ["0"]


def test_listing_is_read_page_by_page(requests_mock, session):
    requests_mock.register_uri(
        GET,
        LIST_URL,
        [
            {"json": _listing(DA_17, page=1, total_pages=2)},
            {"json": _listing(DA_18, page=2, total_pages=2)},
        ],
    )
    document = _document({"ROI-DA": [100.0]})
    for name in (DA_17, DA_18):
        requests_mock.register_uri(GET, DOCUMENT_URL + name, json=document)

    fetch_price_day_ahead(ZoneKey("IE"), session, target_datetime=TARGET)

    urls = [request.url for request in requests_mock.request_history]
    assert [request.qs["page"] for request in requests_mock.request_history[:2]] == [
        ["1"],
        ["2"],
    ]
    assert urls[2:] == [DOCUMENT_URL + DA_17, DOCUMENT_URL + DA_18]


def test_unsupported_zone_raises(requests_mock, session):
    with pytest.raises(ParserException, match="no market for FR"):
        fetch_price_day_ahead(ZoneKey("FR"), session, target_datetime=TARGET)
    assert not requests_mock.called


@pytest.mark.parametrize("fetch", [fetch_price, fetch_price_day_ahead])
def test_listing_without_day_ahead_file_raises(requests_mock, session, fetch):
    intraday = "MarketResult_SEM-IDA2_PWR-SEM-GB-D_20261217080000_20261217083001.csv"
    requests_mock.register_uri(GET, LIST_URL, json=_listing(intraday))

    with pytest.raises(ParserException, match="No day-ahead market result"):
        fetch(ZoneKey("IE"), session, target_datetime=TARGET)


@pytest.mark.parametrize(
    ("document", "message"),
    [
        # What the API answers, with a 200 status, for a document it does not have.
        ({"error": 404, "message": "Document not found."}, "no ROI-DA market"),
        (_document({"NI-DA": [200.0]}), "no ROI-DA market"),
        (
            {"rows": [[["Market", "ROI-DA"], ["Index volumes", 30], [], []]]},
            "no EUR index prices",
        ),
    ],
)
def test_document_without_the_prices_raises(requests_mock, session, document, message):
    _register_document(requests_mock, document)

    with pytest.raises(ParserException, match=message):
        fetch_price_day_ahead(ZoneKey("IE"), session, target_datetime=TARGET)
