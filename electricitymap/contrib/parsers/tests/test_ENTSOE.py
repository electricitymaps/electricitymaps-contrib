import logging
import os
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest
from bs4 import BeautifulSoup
from requests_mock import ANY, GET
from syrupy.extensions.single_file import SingleFileAmberSnapshotExtension

from electricitymap.contrib.lib.models.event_lists import (
    ForecastTransferCapacityList,
)
from electricitymap.contrib.lib.models.events import EventSourceType
from electricitymap.contrib.parsers import ENTSOE
from electricitymap.contrib.parsers.ENTSOE import (
    DateTimePoint,
    _get_datetime_value_from_timeseries,
    _merge_forecast_transfer_capacities,
    fetch_production,
    parse_forecast_transfer_capacity,
    zulu_to_utc,
)
from electricitymap.contrib.parsers.lib.exceptions import ParserException
from electricitymap.contrib.types import DayAheadAuction, MarketAgreementType, ZoneKey

base_path_to_mock = Path("electricitymap/contrib/parsers/tests/mocks/ENTSOE")


@pytest.fixture(autouse=True)
def entsoe_token_env():
    os.environ["ENTSOE_TOKEN"] = "token"


def test_fetch_consumption(requests_mock, session, snapshot):
    data = base_path_to_mock / "DK-DK1_consumption.xml"
    requests_mock.register_uri(
        GET,
        ANY,
        content=data.read_bytes(),
    )

    assert snapshot == ENTSOE.fetch_consumption(ZoneKey("DK-DK1"), session)


def test_fetch_consumption_forecast(requests_mock, session, snapshot):
    data = base_path_to_mock / "DK-DK2_consumption_forecast.xml"
    requests_mock.register_uri(
        GET,
        ANY,
        content=data.read_bytes(),
    )

    assert snapshot == ENTSOE.fetch_consumption_forecast(ZoneKey("DK-DK2"), session)


def test_fetch_generation_forecast(requests_mock, session, snapshot):
    data = base_path_to_mock / "SE-SE3_generation_forecast.xml"
    requests_mock.register_uri(
        GET,
        ANY,
        content=data.read_bytes(),
    )

    assert snapshot == ENTSOE.fetch_generation_forecast(ZoneKey("SE-SE3"), session)


def test_fetch_prices_day_ahead(requests_mock, session, snapshot):
    data = base_path_to_mock / "ES_day_ahead_price.xml"
    requests_mock.register_uri(
        GET,
        ANY,
        content=data.read_bytes(),
    )

    assert snapshot == ENTSOE.fetch_price(ZoneKey("ES"), session)


def test_fetch_price_day_ahead_es(requests_mock, session, snapshot):
    data = base_path_to_mock / "ES_day_ahead_price.xml"
    requests_mock.register_uri(GET, ANY, content=data.read_bytes())

    rows = ENTSOE.fetch_price_day_ahead(ZoneKey("ES"), session)

    assert snapshot == rows
    assert {row["auction"] for row in rows} == {DayAheadAuction.SDAC}
    for row in rows:
        assert row["datetime"].utcoffset() == timedelta(0)
        assert row["end_datetime"].utcoffset() == timedelta(0)
    # Same points as the old path; only the tagging differs.
    shared_keys = ("datetime", "end_datetime", "zoneKey", "currency", "price", "source")
    assert [{key: row[key] for key in shared_keys} for row in rows] == [
        {key: row[key] for key in shared_keys}
        for row in ENTSOE.fetch_price(ZoneKey("ES"), session)
    ]


@pytest.mark.parametrize(
    "zone_key, auction",
    [
        ("CH", DayAheadAuction.EPEX_CH_DA),
        ("IE", DayAheadAuction.SEMOPX_DA),
        ("IE-SEM", DayAheadAuction.SEMOPX_DA),
        ("GB-NIR", DayAheadAuction.SEMOPX_DA),
        ("RS", DayAheadAuction.SEEPEX_DA),
        ("AL", DayAheadAuction.ALPEX_DA),
        ("XK", DayAheadAuction.ALPEX_DA),
        ("ME", DayAheadAuction.BELEN_DA),
        ("MK", DayAheadAuction.MEMO_DA),
        ("UA", DayAheadAuction.UA_MO_DA),
    ],
)
def test_fetch_price_day_ahead_non_sdac(requests_mock, session, zone_key, auction):
    # Parsing doesn't depend on the domain, so any A44 document will do.
    data = base_path_to_mock / "ES_day_ahead_price.xml"
    requests_mock.register_uri(GET, ANY, content=data.read_bytes())

    rows = ENTSOE.fetch_price_day_ahead(ZoneKey(zone_key), session)

    assert rows
    assert {row["auction"] for row in rows} == {auction}
    assert {row["zoneKey"] for row in rows} == {zone_key}


def test_fetch_price_day_ahead_unmapped_zone_raises(requests_mock, session):
    requests_mock.register_uri(GET, ANY, text="")
    with pytest.raises(ParserException, match="No day-ahead auction configured"):
        ENTSOE.fetch_price_day_ahead(ZoneKey("BA"), session)
    assert not requests_mock.called


def test_fetch_price_day_ahead_queries_utc_window(requests_mock, session):
    data = base_path_to_mock / "ES_day_ahead_price.xml"
    requests_mock.register_uri(GET, ANY, content=data.read_bytes())

    # 2026-10-01T00:30+02:00 is 2026-09-30T22:30Z; naive targets are UTC too.
    for target in (
        datetime(2026, 10, 1, 0, 30, tzinfo=timezone(timedelta(hours=2))),
        datetime(2026, 9, 30, 22, 30),
    ):
        ENTSOE.fetch_price_day_ahead(ZoneKey("ES"), session, target_datetime=target)

    for request in requests_mock.request_history:
        assert request.qs["periodstart"] == ["202609272200"]
        assert request.qs["periodend"] == ["202610012200"]


def _assert_sdac_hours_only(rows: list) -> None:
    assert len(rows) == 24
    assert all(
        row["end_datetime"] - row["datetime"] == timedelta(hours=1) for row in rows
    )
    assert rows[0]["datetime"] == datetime(2024, 1, 5, 23, tzinfo=UTC)
    assert (rows[0]["price"], rows[-1]["price"]) == (82.25, 79.87)


def test_fetch_price_ignores_the_second_auction(requests_mock, session):
    """DE's A44 document holds SDAC (sequence 1, hourly here) and a second auction
    (sequence 2, quarter-hourly), listed first. Only SDAC is the zone's
    day-ahead price."""
    data = base_path_to_mock / "DE_prices_two_auctions.xml"
    requests_mock.register_uri(GET, ANY, content=data.read_bytes())

    _assert_sdac_hours_only(ENTSOE.fetch_price(ZoneKey("DE"), session))


def test_parse_prices_day_ahead_ignores_the_second_auction():
    data = base_path_to_mock / "DE_prices_two_auctions.xml"

    rows = ENTSOE.parse_prices_day_ahead(
        data.read_text(), ZoneKey("DE"), DayAheadAuction.SDAC, logging.getLogger()
    ).to_list()

    _assert_sdac_hours_only(rows)


def test_auction_timeseries_selects_by_classification_sequence():
    two_auctions = (base_path_to_mock / "DE_prices_two_auctions.xml").read_text()
    unlabelled = (base_path_to_mock / "ES_day_ahead_price.xml").read_text()

    def resolutions(xml_text: str, sequence: int) -> list[str]:
        return [
            timeseries.find("resolution").text
            for timeseries in ENTSOE._auction_timeseries(xml_text, sequence)
        ]

    assert resolutions(two_auctions, 1) == ["PT60M"]
    assert resolutions(two_auctions, 2) == ["PT15M"]
    assert resolutions(two_auctions, 3) == []
    # Unlabelled series are the zone's only auction.
    assert resolutions(unlabelled, 1)
    assert resolutions(unlabelled, 2) == []


def test_fetch_prices_integrated_zone(requests_mock, session, snapshot):
    data = base_path_to_mock / "FR_prices.xml"
    requests_mock.register_uri(
        GET,
        ANY,
        content=data.read_bytes(),
    )
    assert snapshot == ENTSOE.fetch_price(ZoneKey("DE"), session)


def test_fetch_with_negative_values(requests_mock, session, snapshot):
    data = base_path_to_mock / "NO-NO5_production-negatives.xml"
    requests_mock.register_uri(
        GET,
        ANY,
        content=data.read_bytes(),
    )
    logger = logging.Logger("test")
    assert snapshot == ENTSOE.fetch_production(
        ZoneKey("NO-NO5"), session, logger=logger
    )


@pytest.mark.parametrize("zone", ["DK-DK2", "FI", "LU", "NO-NO5", "SE-SE4"])
def test_production_with_snapshot(requests_mock, session, snapshot, zone):
    raw_data = base_path_to_mock / f"{zone}_production.xml"
    requests_mock.register_uri(
        GET,
        ANY,
        content=raw_data.read_bytes(),
    )
    assert snapshot(
        extension_class=SingleFileAmberSnapshotExtension
    ) == ENTSOE.fetch_production(ZoneKey(zone), session)


def test_production_keeps_types_omitted_by_entsoe(requests_mock, session):
    """On 2026-03-10 ENTSO-E leaves DK2 solar out at night and hard coal out at midday."""
    raw_data = base_path_to_mock / "DK-DK2_production.xml"
    requests_mock.register_uri(GET, ANY, content=raw_data.read_bytes())

    production_by_datetime = {
        event["datetime"]: event["production"]
        for event in fetch_production(ZoneKey("DK-DK2"), session)
    }

    night = production_by_datetime[datetime(2026, 3, 10, 2, tzinfo=UTC)]
    assert night["solar"] == 0
    assert night["coal"] is not None
    midday = production_by_datetime[datetime(2026, 3, 10, 12, tzinfo=UTC)]
    assert midday.get("coal") is None
    assert midday["solar"] > 0


def test_production_discards_outage_with_omitted_types(requests_mock, session):
    """On 2026-03-14 at 03:15 and 03:30 DK1 misses wind among other types: a real gap."""
    raw_data = base_path_to_mock / "DK-DK1_production_outage.xml"
    requests_mock.register_uri(GET, ANY, content=raw_data.read_bytes())

    datetimes = {
        event["datetime"] for event in fetch_production(ZoneKey("DK-DK1"), session)
    }

    assert datetime(2026, 3, 14, 3, 15, tzinfo=UTC) not in datetimes
    assert datetime(2026, 3, 14, 3, 30, tzinfo=UTC) not in datetimes
    assert datetime(2026, 3, 14, 3, 0, tzinfo=UTC) in datetimes
    assert datetime(2026, 3, 14, 3, 45, tzinfo=UTC) in datetimes


def test_fetch_exchange(requests_mock, session, snapshot):
    imports = base_path_to_mock / "DK-DK1_GB_exchange_imports.xml"
    exports = base_path_to_mock / "DK-DK1_GB_exchange_exports.xml"

    requests_mock.register_uri(
        GET,
        "?documentType=A11&in_Domain=10YDK-1--------W&out_Domain=10YGB----------A",
        content=imports.read_bytes(),
    )
    requests_mock.register_uri(
        GET,
        "?documentType=A11&in_Domain=10YGB----------A&out_Domain=10YDK-1--------W",
        content=exports.read_bytes(),
    )
    assert snapshot == ENTSOE.fetch_exchange(
        zone_key1=ZoneKey("DK-DK1"), zone_key2=ZoneKey("GB"), session=session
    )


def test_fetch_exchange_with_aggregated_exchanges(requests_mock, session, snapshot):
    imports_AC = base_path_to_mock / "FR-COR_IT-SAR_AC_exchange_imports.xml"
    exports_AC = base_path_to_mock / "FR-COR_IT-SAR_AC_exchange_exports.xml"
    imports_DC = base_path_to_mock / "FR-COR_IT-SAR_DC_exchange_imports.xml"
    exports_DC = base_path_to_mock / "FR-COR_IT-SAR_DC_exchange_exports.xml"

    requests_mock.register_uri(
        GET,
        "?documentType=A11&in_Domain=10Y1001A1001A885&out_Domain=10Y1001A1001A74G",
        content=imports_AC.read_bytes(),
    )
    requests_mock.register_uri(
        GET,
        "?documentType=A11&in_Domain=10Y1001A1001A74G&out_Domain=10Y1001A1001A885",
        content=exports_AC.read_bytes(),
    )
    requests_mock.register_uri(
        GET,
        "?documentType=A11&in_Domain=10Y1001A1001A893&out_Domain=10Y1001A1001A74G",
        content=imports_DC.read_bytes(),
    )
    requests_mock.register_uri(
        GET,
        "?documentType=A11&in_Domain=10Y1001A1001A74G&out_Domain=10Y1001A1001A893",
        content=exports_DC.read_bytes(),
    )

    assert snapshot == ENTSOE.fetch_exchange(
        zone_key1=ZoneKey("FR-COR"),
        zone_key2=ZoneKey("IT-SAR"),
        session=session,
    )


_LAST_HOUR_BEFORE_CALABRIA = datetime(2020, 12, 31, 22, 59, tzinfo=UTC)
_FIRST_HOUR_OF_CALABRIA = datetime(2020, 12, 31, 23, tzinfo=UTC)


@pytest.mark.parametrize(
    "zone_key1, zone_key2, target_datetime, expected",
    [
        ("IT-SIC", "IT-SO", _LAST_HOUR_BEFORE_CALABRIA, [["IT-SIC", "IT-RO"]]),
        ("IT-SO", "IT-SIC", _LAST_HOUR_BEFORE_CALABRIA, [["IT-SIC", "IT-RO"]]),
        ("IT-SIC", "IT-SO", _FIRST_HOUR_OF_CALABRIA, []),
        (
            "IT-SIC",
            "IT-SO",
            _LAST_HOUR_BEFORE_CALABRIA.replace(tzinfo=None),
            [["IT-SIC", "IT-RO"]],
        ),
        ("IT-CA", "IT-SIC", _LAST_HOUR_BEFORE_CALABRIA, []),
        ("IT-CA", "IT-SIC", _FIRST_HOUR_OF_CALABRIA, [["IT-CA", "IT-SIC"]]),
        ("IT-CA", "IT-SO", _LAST_HOUR_BEFORE_CALABRIA, []),
        ("IT-CA", "IT-SO", _FIRST_HOUR_OF_CALABRIA, [["IT-CA", "IT-SO"]]),
    ],
)
def test_resolve_exchange_domain_pairs_calabria_split(
    zone_key1, zone_key2, target_datetime, expected
):
    domains = ENTSOE.ENTSOE_DOMAIN_MAPPINGS
    assert ENTSOE._resolve_exchange_domain_pairs(
        ZoneKey(zone_key1), ZoneKey(zone_key2), target_datetime
    ) == [[domains[a], domains[b]] for a, b in expected]


@pytest.mark.parametrize(
    "fetcher",
    [
        ENTSOE.fetch_exchange,
        ENTSOE.fetch_exchange_forecast,
        ENTSOE.fetch_scheduled_exchanges_day_ahead,
        ENTSOE.fetch_scheduled_exchanges_total,
        ENTSOE.fetch_exchange_capacity_forecasts_day_ahead,
    ],
)
def test_exchange_outside_its_period_returns_nothing_without_querying(
    requests_mock, session, fetcher
):
    assert (
        fetcher(
            ZoneKey("IT-SIC"),
            ZoneKey("IT-SO"),
            session=session,
            target_datetime=_FIRST_HOUR_OF_CALABRIA,
        )
        == []
    )
    assert requests_mock.call_count == 0


def test_fetch_exchange_forecast(requests_mock, session, snapshot):
    imports = base_path_to_mock / "DK-DK2_SE-SE4_exchange_forecast_imports.xml"
    exports = base_path_to_mock / "DK-DK2_SE-SE4_exchange_forecast_exports.xml"

    requests_mock.register_uri(
        GET,
        "?documentType=A09&in_Domain=10YDK-2--------M&out_Domain=10Y1001A1001A47J",
        content=imports.read_bytes(),
    )
    requests_mock.register_uri(
        GET,
        "?documentType=A09&in_Domain=10Y1001A1001A47J&out_Domain=10YDK-2--------M",
        content=exports.read_bytes(),
    )
    assert snapshot == ENTSOE.fetch_exchange_forecast(
        zone_key1=ZoneKey("DK-DK2"),
        zone_key2=ZoneKey("SE-SE4"),
        session=session,
    )


def test_fetch_scheduled_exchanges_day_ahead(requests_mock, session, snapshot):
    """A09 / contract A01 — cleared day-ahead schedule. Events must be
    tagged sourceType=published per the EXCHANGE_PUBLICATION_DATA_TYPES
    contract."""
    imports = base_path_to_mock / "DK-DK2_SE-SE4_exchange_forecast_imports.xml"
    exports = base_path_to_mock / "DK-DK2_SE-SE4_exchange_forecast_exports.xml"

    requests_mock.register_uri(
        GET,
        "?documentType=A09&in_Domain=10YDK-2--------M&out_Domain=10Y1001A1001A47J",
        content=imports.read_bytes(),
    )
    requests_mock.register_uri(
        GET,
        "?documentType=A09&in_Domain=10Y1001A1001A47J&out_Domain=10YDK-2--------M",
        content=exports.read_bytes(),
    )
    result = ENTSOE.fetch_scheduled_exchanges_day_ahead(
        zone_key1=ZoneKey("DK-DK2"),
        zone_key2=ZoneKey("SE-SE4"),
        session=session,
    )
    assert result, "fetch_scheduled_exchanges_day_ahead returned no events"
    assert all(event["sourceType"] == EventSourceType.published for event in result), (
        "every event must be sourceType=published"
    )
    assert snapshot == result


def test_get_scheduled_exchanges_total(requests_mock, session, snapshot):
    """A09 / contract A05 — finalised aggregate schedule (includes intraday
    adjustments). Distinct view from day-ahead; events still tagged
    sourceType=published."""
    imports = base_path_to_mock / "DK-DK2_SE-SE4_exchange_forecast_imports.xml"
    exports = base_path_to_mock / "DK-DK2_SE-SE4_exchange_forecast_exports.xml"

    requests_mock.register_uri(
        GET,
        "?documentType=A09&in_Domain=10YDK-2--------M&out_Domain=10Y1001A1001A47J",
        content=imports.read_bytes(),
    )
    requests_mock.register_uri(
        GET,
        "?documentType=A09&in_Domain=10Y1001A1001A47J&out_Domain=10YDK-2--------M",
        content=exports.read_bytes(),
    )
    result = ENTSOE.fetch_scheduled_exchanges_total(
        zone_key1=ZoneKey("DK-DK2"),
        zone_key2=ZoneKey("SE-SE4"),
        session=session,
    )
    assert result, "get_scheduled_exchanges_total returned no events"
    assert all(event["sourceType"] == EventSourceType.published for event in result), (
        "every event must be sourceType=published"
    )
    assert snapshot == result


def test_fetch_exchange_forecast_15_min(requests_mock, session, snapshot):
    imports = base_path_to_mock / "BE_NL_exchange_forecast_imports.xml"
    exports = base_path_to_mock / "BE_NL_exchange_forecast_exports.xml"

    requests_mock.register_uri(
        GET,
        "?documentType=A09&in_Domain=10YBE----------2&out_Domain=10YNL----------L",
        content=imports.read_bytes(),
    )

    requests_mock.register_uri(
        GET,
        "?documentType=A09&in_Domain=10YNL----------L&out_Domain=10YBE----------2",
        content=exports.read_bytes(),
    )

    assert snapshot == ENTSOE.fetch_exchange_forecast(
        zone_key1=ZoneKey("BE"), zone_key2=ZoneKey("NL"), session=session
    )


def test_fetch_exchange_forecast_with_longer_day_ahead_than_total(
    requests_mock, session, snapshot
):
    imports = base_path_to_mock / "EE_FI_exchange_forecast_imports.xml"
    exports = base_path_to_mock / "EE_FI_exchange_forecast_exports.xml"

    requests_mock.register_uri(
        GET,
        "?documentType=A09&in_Domain=10Y1001A1001A39I&out_Domain=10YFI-1--------U",
        content=imports.read_bytes(),
    )

    requests_mock.register_uri(
        GET,
        "?documentType=A09&in_Domain=10YFI-1--------U&out_Domain=10Y1001A1001A39I",
        content=exports.read_bytes(),
    )

    assert snapshot == ENTSOE.fetch_exchange_forecast(
        zone_key1=ZoneKey("EE"), zone_key2=ZoneKey("FI"), session=session
    )


def test_fetch_exchange_forecast_with_aggregated_exchanges(
    requests_mock, session, snapshot
):
    imports_AC = base_path_to_mock / "FR-COR_IT-SAR_AC_exchange_forecast_imports.xml"
    exports_AC = base_path_to_mock / "FR-COR_IT-SAR_AC_exchange_forecast_exports.xml"
    imports_DC = base_path_to_mock / "FR-COR_IT-SAR_DC_exchange_forecast_imports.xml"
    exports_DC = base_path_to_mock / "FR-COR_IT-SAR_DC_exchange_forecast_exports.xml"

    requests_mock.register_uri(
        GET,
        "?documentType=A09&in_Domain=10Y1001A1001A885&out_Domain=10Y1001A1001A74G",
        content=imports_AC.read_bytes(),
    )
    requests_mock.register_uri(
        GET,
        "?documentType=A09&in_Domain=10Y1001A1001A74G&out_Domain=10Y1001A1001A885",
        content=exports_AC.read_bytes(),
    )
    requests_mock.register_uri(
        GET,
        "?documentType=A09&in_Domain=10Y1001A1001A893&out_Domain=10Y1001A1001A74G",
        content=imports_DC.read_bytes(),
    )
    requests_mock.register_uri(
        GET,
        "?documentType=A09&in_Domain=10Y1001A1001A74G&out_Domain=10Y1001A1001A893",
        content=exports_DC.read_bytes(),
    )

    assert snapshot == ENTSOE.fetch_exchange_forecast(
        zone_key1=ZoneKey("FR-COR"),
        zone_key2=ZoneKey("IT-SAR"),
        session=session,
    )


def test_wind_and_solar_forecasts(requests_mock, session, snapshot):
    day_ahead = base_path_to_mock / "wind_solar_forecast_FI_DAY_AHEAD.xml"
    intraday = base_path_to_mock / "wind_solar_forecast_FI_INTRADAY.xml"
    current = base_path_to_mock / "wind_solar_forecast_FI_CURRENT.xml"

    requests_mock.register_uri(
        GET,
        "?documentType=A69&processType=A01",
        content=day_ahead.read_bytes(),
    )
    requests_mock.register_uri(
        GET,
        "?documentType=A69&processType=A40",
        content=intraday.read_bytes(),
    )
    requests_mock.register_uri(
        GET,
        "?documentType=A69&processType=A18",
        content=current.read_bytes(),
    )

    assert snapshot == ENTSOE.fetch_wind_solar_forecasts(ZoneKey("FI"), session)


@pytest.mark.parametrize(
    ("fetcher", "mock_filename"),
    [
        (
            ENTSOE.fetch_wind_solar_forecasts_day_ahead,
            "wind_solar_forecast_FI_DAY_AHEAD.xml",
        ),
        (
            ENTSOE.fetch_wind_solar_forecasts_intraday,
            "wind_solar_forecast_FI_INTRADAY.xml",
        ),
        (
            ENTSOE.fetch_wind_solar_forecasts_current,
            "wind_solar_forecast_FI_CURRENT.xml",
        ),
    ],
    ids=["day_ahead", "intraday", "current"],
)
def test_wind_and_solar_forecasts_by_type(
    requests_mock, session, snapshot, fetcher, mock_filename
):
    data = base_path_to_mock / mock_filename
    requests_mock.register_uri(GET, ANY, content=data.read_bytes())
    assert snapshot(extension_class=SingleFileAmberSnapshotExtension) == fetcher(
        ZoneKey("FI"), session
    )


def test_fetch_uses_normal_url(requests_mock, session):
    os.environ["ENTSOE_TOKEN"] = "proxy"
    with open(
        "electricitymap/contrib/parsers/tests/mocks/ENTSOE/FR_prices.xml", "rb"
    ) as price_fr_data:
        requests_mock.register_uri(
            GET,
            ENTSOE.ENTSOE_URL,
            content=price_fr_data.read(),
        )
    ENTSOE.fetch_price(ZoneKey("DE"), session)


def test_refetch_frequency():
    func = fetch_production

    assert func.__name__ == "fetch_production"


# Below are tests for the time series parsing functions.


def _make_soup(xml: str):
    return BeautifulSoup(xml, "html.parser")


def test_a01_timeseries_parsing_production_and_consumption():
    """A01 curve: simple per-position points. Check datetimes and sign handling for production_parsing."""
    xml = """
    <timeseries>
      <curvetype>A01</curvetype>
      <inbiddingzone_domain.mrid>TEST</inbiddingzone_domain.mrid>
      <period>
        <start>2023-01-01T00:00:00Z</start>
        <end>2023-01-01T02:00:00Z</end>
        <resolution>PT60M</resolution>
        <point>
          <position>1</position>
          <quantity>10</quantity>
        </point>
        <point>
          <position>2</position>
          <quantity>20</quantity>
        </point>
      </period>
    </timeseries>
    """

    soup = _make_soup(xml)
    ts = soup.find("timeseries")

    results = list(
        _get_datetime_value_from_timeseries(ts, "quantity", production_parsing=True)
    )

    assert len(results) == 2

    dt0_expected = datetime.fromisoformat(zulu_to_utc("2023-01-01T00:00:00Z"))
    dt1_expected = dt0_expected + timedelta(hours=1)

    assert results[0] == DateTimePoint(
        dt0_expected, dt0_expected + timedelta(hours=1), 10.0
    )
    assert results[1] == DateTimePoint(
        dt1_expected, dt1_expected + timedelta(hours=1), 20.0
    )

    # Now test consumption (no inbidding tag) becomes negative when production_parsing=True
    xml_consumption = xml.replace(
        "<inbiddingzone_domain.mrid>TEST</inbiddingzone_domain.mrid>", ""
    )
    soup2 = _make_soup(xml_consumption)
    ts2 = soup2.find("timeseries")
    results2 = list(
        _get_datetime_value_from_timeseries(ts2, "quantity", production_parsing=True)
    )
    assert results2[0][2] == -10.0
    assert results2[1][2] == -20.0


def test_a03_curve_compression_expands_segments_correctly():
    """A03 curve: compressed segments. Frame start positions indicate start of a constant segment up to next frame start."""
    # We'll create two frames: frame at position 1 value 10, frame at position 3 value 20
    # With resolution PT60M and start 2023-01-01T00:00:00Z this should yield:
    # pos1 -> 00:00 value 10
    # pos2 -> 01:00 value 10 (filled from frame 1)
    # pos3 -> 02:00 value 20 (last frame)
    xml = """
    <timeseries>
      <curvetype>A03</curvetype>
      <period>
        <start>2023-01-01T00:00:00Z</start>
        <end>2023-01-01T03:00:00Z</end>
        <resolution>PT60M</resolution>
        <point>
          <position>1</position>
          <quantity>10</quantity>
        </point>
        <point>
          <position>3</position>
          <quantity>20</quantity>
        </point>
      </period>
    </timeseries>
    """

    soup = _make_soup(xml)
    ts = soup.find("timeseries")
    results = list(
        _get_datetime_value_from_timeseries(ts, "quantity", production_parsing=False)
    )

    # Expect three datapoints as explained above
    assert len(results) == 3

    dt0 = datetime.fromisoformat(zulu_to_utc("2023-01-01T00:00:00Z"))
    assert results[0] == DateTimePoint(dt0, dt0 + timedelta(hours=1), 10.0)
    assert results[1] == DateTimePoint(
        dt0 + timedelta(hours=1), dt0 + timedelta(hours=2), 10.0
    )
    assert results[2] == DateTimePoint(
        dt0 + timedelta(hours=2), dt0 + timedelta(hours=3), 20.0
    )


def test_a03_curve_compression_expands_1_datapoint_correctly():
    """A03 curve: compressed segments. Frame start positions indicate start of a constant segment up to next frame start."""
    # We'll create two frames: frame at position 1 value 10, frame at position 3 value 20
    # With resolution PT60M and start 2023-01-01T00:00:00Z this should yield:
    # pos1 -> 00:00 value 10
    # pos2 -> 01:00 value 10 (filled from frame 1)
    # pos3 -> 02:00 value 20 (last frame)
    xml = """
    <timeseries>
      <curvetype>A03</curvetype>
      <period>
        <start>2023-01-01T00:00:00Z</start>
        <end>2023-01-01T03:00:00Z</end>
        <resolution>PT60M</resolution>
        <point>
          <position>1</position>
          <quantity>10</quantity>
        </point>
      </period>
    </timeseries>
    """

    soup = _make_soup(xml)
    ts = soup.find("timeseries")
    results = list(
        _get_datetime_value_from_timeseries(ts, "quantity", production_parsing=False)
    )

    # Expect three datapoints as explained above
    assert len(results) == 3

    dt0 = datetime.fromisoformat(zulu_to_utc("2023-01-01T00:00:00Z"))
    assert results[0] == DateTimePoint(dt0, dt0 + timedelta(hours=1), 10.0)
    assert results[1] == DateTimePoint(
        dt0 + timedelta(hours=1), dt0 + timedelta(hours=2), 10.0
    )
    assert results[2] == DateTimePoint(
        dt0 + timedelta(hours=2), dt0 + timedelta(hours=3), 10.0
    )


@pytest.mark.parametrize(
    "fixture",
    [
        "fake_time_series.xml",
        "fake_time_series_all_0.xml",
    ],
)
def test_a03_curve_decompression(fixture, snapshot):
    """A03 curve: compressed segments. Full example from ENTSOE with production data."""
    soup = _make_soup(Path(base_path_to_mock, fixture).read_text())
    ts = soup.find("timeseries")
    results = list(
        _get_datetime_value_from_timeseries(ts, "quantity", production_parsing=True)
    )

    assert snapshot(extension_class=SingleFileAmberSnapshotExtension) == results


# ─── parse_forecast_transfer_capacity ────────────────────────────────────────


def test_parse_forecast_transfer_capacity_week_ahead_export_direction():
    """export direction populates capacityExport, leaves capacityImport None."""
    xml = (
        base_path_to_mock / "DK-DK1_DK-DK2_capacity_week_ahead_export.xml"
    ).read_text()
    logger = logging.getLogger("test")
    result = parse_forecast_transfer_capacity(
        xml,
        ZoneKey("DK-DK1->DK-DK2"),
        MarketAgreementType.WEEK_AHEAD,
        logger,
        direction="export",
    )
    events = result.events
    assert len(events) == 40
    dt0 = datetime(2026, 2, 16, 23, 0, tzinfo=UTC)
    assert events[0].datetime == dt0
    assert events[0].capacityExport == 600.0
    assert events[0].capacityImport is None
    assert events[1].datetime == dt0 + timedelta(days=1)
    assert events[1].capacityExport == 600.0
    assert events[1].capacityImport is None
    assert events[0].sourceType == EventSourceType.published
    assert all(e.marketAgreementType == MarketAgreementType.WEEK_AHEAD for e in events)


def test_parse_forecast_transfer_capacity_week_ahead_import_direction():
    """Import direction populates capacityImport, leaves capacityExport None."""
    xml = (
        base_path_to_mock / "DK-DK1_DK-DK2_capacity_week_ahead_import.xml"
    ).read_text()
    logger = logging.getLogger("test")
    result = parse_forecast_transfer_capacity(
        xml,
        ZoneKey("DK-DK1->DK-DK2"),
        MarketAgreementType.WEEK_AHEAD,
        logger,
        direction="import",
    )
    events = result.events
    assert len(events) == 40
    assert events[0].capacityImport == 450.0
    assert events[0].capacityExport is None
    assert events[1].capacityImport == 450.0
    assert events[1].capacityExport is None


def test_parse_forecast_transfer_capacity_day_ahead_export_direction():
    """export direction populates capacityExport, leaves capacityImport None."""
    xml = (base_path_to_mock / "ES_FR_capacity_day_ahead_export.xml").read_text()
    logger = logging.getLogger("test")
    result = parse_forecast_transfer_capacity(
        xml,
        ZoneKey("ES->FR"),
        MarketAgreementType.DAY_AHEAD,
        logger,
        direction="export",
    )
    events = result.events
    assert len(events) == 41
    dt0 = datetime(2026, 3, 19, 6, 0, tzinfo=UTC)
    assert events[0].datetime == dt0
    assert events[0].capacityExport == 3006.0
    assert events[0].capacityImport is None
    assert events[1].datetime == dt0 + timedelta(hours=1)
    assert events[1].capacityExport == 3006.0
    assert events[1].capacityImport is None
    assert events[4].capacityExport == 2914.0
    assert events[-1].capacityExport == 3607.0
    assert events[0].sourceType == EventSourceType.published


def test_parse_forecast_transfer_capacity_month_ahead_import_direction():
    """import direction populates capacityImport, leaves capacityExport None."""
    xml = (base_path_to_mock / "ES_FR_capacity_month_ahead_import.xml").read_text()
    logger = logging.getLogger("test")
    result = parse_forecast_transfer_capacity(
        xml,
        ZoneKey("ES->FR"),
        MarketAgreementType.MONTH_AHEAD,
        logger,
        direction="import",
    )
    events = result.events
    assert len(events) == 62
    dt0 = datetime(2026, 3, 16, 23, 0, tzinfo=UTC)
    assert events[0].datetime == dt0
    assert events[0].capacityExport is None
    assert events[0].capacityImport == 2150.0
    assert events[1].datetime == dt0 + timedelta(days=1)
    assert events[1].capacityExport is None
    assert events[1].capacityImport == 2150.0
    assert events[2].capacityImport == 2400.0
    assert events[0].sourceType == EventSourceType.published


def test_parse_forecast_transfer_capacity_empty_xml():
    """Empty XML (no TimeSeries) returns an empty list."""
    logger = logging.getLogger("test")
    result = parse_forecast_transfer_capacity(
        "<root></root>",
        ZoneKey("AT->DE"),
        MarketAgreementType.DAY_AHEAD,
        logger,
        direction="export",
    )
    assert result.events == []


def test_parse_forecast_transfer_capacity_multiple_timeseries():
    """Multiple TimeSeries blocks are all parsed."""
    xml = """
    <root>
      <TimeSeries>
        <curveType>A03</curveType>
        <Period>
          <start>2023-01-01T00:00Z</start>
          <end>2023-01-01T01:00Z</end>
          <resolution>PT60M</resolution>
          <Point><position>1</position><quantity>100</quantity></Point>
        </Period>
      </TimeSeries>
      <TimeSeries>
        <curveType>A03</curveType>
        <Period>
          <start>2023-01-01T01:00Z</start>
          <end>2023-01-01T02:00Z</end>
          <resolution>PT60M</resolution>
          <Point><position>1</position><quantity>200</quantity></Point>
        </Period>
      </TimeSeries>
    </root>
    """
    logger = logging.getLogger("test")
    result = parse_forecast_transfer_capacity(
        xml,
        ZoneKey("AT->DE"),
        MarketAgreementType.DAY_AHEAD,
        logger,
        direction="export",
    )
    assert len(result.events) == 2
    assert result.events[0].capacityExport == 100.0
    assert result.events[1].capacityExport == 200.0


# ─── _merge_forecast_transfer_capacities ──────────────────────────────────────


def _make_capacity_list(
    zone_key: ZoneKey,
    datetimes: list[datetime],
    forward: list[float | None],
    reverse: list[float | None],
    market_agreement_type: MarketAgreementType = MarketAgreementType.DAY_AHEAD,
) -> ForecastTransferCapacityList:
    logger = logging.getLogger("test")
    lst = ForecastTransferCapacityList(logger)
    for dt, fwd, rev in zip(datetimes, forward, reverse, strict=True):
        lst.append(
            zoneKey=zone_key,
            datetime=dt,
            source="entsoe.eu",
            capacityExport=fwd,
            capacityImport=rev,
            marketAgreementType=market_agreement_type,
        )
    return lst


def test_merge_forecast_transfer_capacities_carries_market_agreement_type():
    """The contract type travels onto every merged event, not just the inputs."""
    logger = logging.getLogger("test")
    dt = datetime(2023, 1, 1, 0, 0, tzinfo=UTC)
    zone = ZoneKey("AT->DE")
    forward = _make_capacity_list(
        zone, [dt], [100.0], [None], MarketAgreementType.MONTH_AHEAD
    )
    reverse = _make_capacity_list(
        zone, [dt], [None], [200.0], MarketAgreementType.MONTH_AHEAD
    )

    merged = _merge_forecast_transfer_capacities(
        forward, reverse, MarketAgreementType.MONTH_AHEAD, logger
    )

    assert len(merged.events) == 1
    assert merged.events[0].marketAgreementType == MarketAgreementType.MONTH_AHEAD
    assert merged.events[0].capacityExport == 100.0
    assert merged.events[0].capacityImport == 200.0


def test_merge_forecast_transfer_capacities_both_directions():
    """Both directions present for same datetimes → merged event has both capacities."""
    logger = logging.getLogger("test")
    dt1 = datetime(2023, 1, 1, 0, 0, tzinfo=UTC)
    dt2 = datetime(2023, 1, 1, 1, 0, tzinfo=UTC)
    zone_key = ZoneKey("AT->DE")

    forward = _make_capacity_list(zone_key, [dt1, dt2], [600.0, 500.0], [None, None])
    reverse = _make_capacity_list(zone_key, [dt1, dt2], [None, None], [400.0, 350.0])

    merged = _merge_forecast_transfer_capacities(
        forward, reverse, MarketAgreementType.DAY_AHEAD, logger
    )
    events = merged.events

    assert len(events) == 2
    assert events[0].datetime == dt1
    assert events[0].capacityExport == 600.0
    assert events[0].capacityImport == 400.0
    assert events[1].datetime == dt2
    assert events[1].capacityExport == 500.0
    assert events[1].capacityImport == 350.0


# ─── _fetch_forecast_transfer_capacity domain resolution ─────────────────────

DE_LU_DOMAIN = "10Y1001A1001A82H"
DE_COUNTRY_DOMAIN = "10Y1001A1001A83F"
DK_DK1_DOMAIN = "10YDK-1--------W"


def _register_de_dk1_week_ahead(requests_mock):
    """Serve A61 week-ahead only on the DE-LU domain, as ENTSO-E does."""
    export = base_path_to_mock / "DK-DK1_DK-DK2_capacity_week_ahead_export.xml"
    imprt = base_path_to_mock / "DK-DK1_DK-DK2_capacity_week_ahead_import.xml"
    requests_mock.register_uri(
        GET,
        f"?documentType=A61&Contract_MarketAgreement.Type=A02"
        f"&in_Domain={DK_DK1_DOMAIN}&out_Domain={DE_LU_DOMAIN}",
        content=export.read_bytes(),
    )
    requests_mock.register_uri(
        GET,
        f"?documentType=A61&Contract_MarketAgreement.Type=A02"
        f"&in_Domain={DE_LU_DOMAIN}&out_Domain={DK_DK1_DOMAIN}",
        content=imprt.read_bytes(),
    )


def test_fetch_forecast_transfer_capacity_uses_domain_override(requests_mock, session):
    """DE->DK-DK1 must be queried on the DE-LU bidding zone, not the DE country
    domain. ENTSO-E publishes A61 per bidding zone, so resolving `DE` straight
    through ENTSOE_DOMAIN_MAPPINGS yields "No matching data found" and the
    border silently reports nothing.
    """
    _register_de_dk1_week_ahead(requests_mock)

    result = ENTSOE.fetch_exchange_capacity_forecasts_week_ahead(
        zone_key1=ZoneKey("DE"),
        zone_key2=ZoneKey("DK-DK1"),
        session=session,
    )

    assert result, "expected capacity forecasts for DE->DK-DK1"
    assert all(e["sortedZoneKeys"] == "DE->DK-DK1" for e in result)
    queried = [r.qs for r in requests_mock.request_history]
    assert queried, "no request was made"
    for qs in queried:
        domains = set(qs["in_domain"]) | set(qs["out_domain"])
        assert DE_COUNTRY_DOMAIN.lower() not in domains
        assert DE_LU_DOMAIN.lower() in domains


def test_fetch_forecast_transfer_capacity_is_argument_order_independent(
    requests_mock, session
):
    """Swapping the two zones must not flip export/import.

    The domain pair is resolved from the *sorted* zones, so ("DK-DK1", "DE")
    has to produce byte-identical events to ("DE", "DK-DK1").
    """
    _register_de_dk1_week_ahead(requests_mock)

    forward = ENTSOE.fetch_exchange_capacity_forecasts_week_ahead(
        zone_key1=ZoneKey("DE"), zone_key2=ZoneKey("DK-DK1"), session=session
    )
    reversed_args = ENTSOE.fetch_exchange_capacity_forecasts_week_ahead(
        zone_key1=ZoneKey("DK-DK1"), zone_key2=ZoneKey("DE"), session=session
    )

    assert forward == reversed_args


def test_fetch_forecast_transfer_capacity_sums_aggregated_border(
    requests_mock, session
):
    """FR-COR->IT-SAR is served by two links (SACOAC + SACODC), each published
    as its own A61 document. The border's capacity is their sum.
    """
    export = base_path_to_mock / "DK-DK1_DK-DK2_capacity_week_ahead_export.xml"
    imprt = base_path_to_mock / "DK-DK1_DK-DK2_capacity_week_ahead_import.xml"
    # Same payload on both links, so the summed result must be exactly doubled.
    # FR-COR is the first sorted zone and is represented by the converter
    # domains, so `in_Domain=IT-SAR` is the FR-COR->IT-SAR (export) direction.
    for ac_dc in ("10Y1001A1001A885", "10Y1001A1001A893"):
        requests_mock.register_uri(
            GET,
            f"?documentType=A61&Contract_MarketAgreement.Type=A02"
            f"&in_Domain=10Y1001A1001A74G&out_Domain={ac_dc}",
            content=export.read_bytes(),
        )
        requests_mock.register_uri(
            GET,
            f"?documentType=A61&Contract_MarketAgreement.Type=A02"
            f"&in_Domain={ac_dc}&out_Domain=10Y1001A1001A74G",
            content=imprt.read_bytes(),
        )

    # DE->DK-DK1 resolves to a single domain pair fed the same payload, giving
    # the un-summed baseline to compare against.
    _register_de_dk1_week_ahead(requests_mock)

    single = ENTSOE.fetch_exchange_capacity_forecasts_week_ahead(
        zone_key1=ZoneKey("DE"), zone_key2=ZoneKey("DK-DK1"), session=session
    )
    aggregated = ENTSOE.fetch_exchange_capacity_forecasts_week_ahead(
        zone_key1=ZoneKey("FR-COR"), zone_key2=ZoneKey("IT-SAR"), session=session
    )

    assert len(aggregated) == len(single)
    for agg, one in zip(aggregated, single, strict=True):
        assert agg["capacityExport"] == pytest.approx(one["capacityExport"] * 2)
        assert agg["capacityImport"] == pytest.approx(one["capacityImport"] * 2)


def test_fetch_forecast_transfer_capacity_resolves_zones_absent_from_mappings(
    requests_mock, session
):
    """Zones that only exist in the override table (RU-1, FR-COR) must resolve.

    Indexing ENTSOE_DOMAIN_MAPPINGS directly raised KeyError for these.
    """
    requests_mock.register_uri(GET, ANY, content=b"<empty/>")

    for zone_1, zone_2 in (("EE", "RU-1"), ("FR-COR", "IT-CNO")):
        ENTSOE.fetch_exchange_capacity_forecasts_week_ahead(
            zone_key1=ZoneKey(zone_1), zone_key2=ZoneKey(zone_2), session=session
        )


def test_merge_forecast_transfer_capacities_only_forward():
    """Only forward data → merged events have capacityImport=None."""
    logger = logging.getLogger("test")
    dt = datetime(2023, 1, 1, 0, 0, tzinfo=UTC)
    zone_key = ZoneKey("AT->DE")

    forward = _make_capacity_list(zone_key, [dt], [600.0], [None])
    reverse = ForecastTransferCapacityList(logger)

    merged = _merge_forecast_transfer_capacities(
        forward, reverse, MarketAgreementType.DAY_AHEAD, logger
    )
    events = merged.events

    assert len(events) == 1
    assert events[0].capacityExport == 600.0
    assert events[0].capacityImport is None


def test_merge_forecast_transfer_capacities_only_reverse():
    """Only reverse data → merged events have capacityExport=None."""
    logger = logging.getLogger("test")
    dt = datetime(2023, 1, 1, 0, 0, tzinfo=UTC)
    zone_key = ZoneKey("AT->DE")

    forward = ForecastTransferCapacityList(logger)
    reverse = _make_capacity_list(zone_key, [dt], [None], [400.0])

    merged = _merge_forecast_transfer_capacities(
        forward, reverse, MarketAgreementType.DAY_AHEAD, logger
    )
    events = merged.events

    assert len(events) == 1
    assert events[0].capacityExport is None
    assert events[0].capacityImport == 400.0


def test_merge_forecast_transfer_capacities_non_overlapping_datetimes():
    """Non-overlapping datetime sets → all datetimes present in merged result."""
    logger = logging.getLogger("test")
    dt1 = datetime(2023, 1, 1, 0, 0, tzinfo=UTC)
    dt2 = datetime(2023, 1, 1, 1, 0, tzinfo=UTC)
    zone_key = ZoneKey("AT->DE")

    forward = _make_capacity_list(zone_key, [dt1], [600.0], [None])
    reverse = _make_capacity_list(zone_key, [dt2], [None], [400.0])

    merged = _merge_forecast_transfer_capacities(
        forward, reverse, MarketAgreementType.DAY_AHEAD, logger
    )
    events = merged.events

    assert len(events) == 2
    assert events[0].datetime == dt1
    assert events[0].capacityExport == 600.0
    assert events[0].capacityImport is None
    assert events[1].datetime == dt2
    assert events[1].capacityExport is None
    assert events[1].capacityImport == 400.0


def test_merge_forecast_transfer_capacities_prefers_forward_zone_key():
    """When both directions exist, zone key and source are taken from the forward event."""
    logger = logging.getLogger("test")
    dt = datetime(2023, 1, 1, 0, 0, tzinfo=UTC)
    zone_key = ZoneKey("AT->DE")

    forward = _make_capacity_list(zone_key, [dt], [600.0], [None])
    reverse = _make_capacity_list(zone_key, [dt], [None], [400.0])

    merged = _merge_forecast_transfer_capacities(
        forward, reverse, MarketAgreementType.DAY_AHEAD, logger
    )
    assert merged.events[0].zoneKey == zone_key
    assert merged.events[0].source == "entsoe.eu"


def test_fetch_exchange_capacity_forecasts_day_ahead(requests_mock, session, snapshot):
    export_data = base_path_to_mock / "ES_FR_capacity_day_ahead_export.xml"
    import_data = base_path_to_mock / "ES_FR_capacity_day_ahead_import.xml"

    requests_mock.register_uri(
        GET,
        "?documentType=A61&Contract_MarketAgreement.Type=A01&in_Domain=10YES-REE------0&out_Domain=10YFR-RTE------C",
        content=export_data.read_bytes(),
    )
    requests_mock.register_uri(
        GET,
        "?documentType=A61&Contract_MarketAgreement.Type=A01&in_Domain=10YFR-RTE------C&out_Domain=10YES-REE------0",
        content=import_data.read_bytes(),
    )

    assert snapshot == ENTSOE.fetch_exchange_capacity_forecasts_day_ahead(
        zone_key1=ZoneKey("ES"),
        zone_key2=ZoneKey("FR"),
        session=session,
    )


def test_fetch_exchange_capacity_forecasts_week_ahead(requests_mock, session, snapshot):
    export_data = base_path_to_mock / "DK-DK1_DK-DK2_capacity_week_ahead_export.xml"
    import_data = base_path_to_mock / "DK-DK1_DK-DK2_capacity_week_ahead_import.xml"

    requests_mock.register_uri(
        GET,
        "?documentType=A61&Contract_MarketAgreement.Type=A02&in_Domain=10YDK-1--------W&out_Domain=10YDK-2--------M",
        content=export_data.read_bytes(),
    )
    requests_mock.register_uri(
        GET,
        "?documentType=A61&Contract_MarketAgreement.Type=A02&in_Domain=10YDK-2--------M&out_Domain=10YDK-1--------W",
        content=import_data.read_bytes(),
    )

    assert snapshot == ENTSOE.fetch_exchange_capacity_forecasts_week_ahead(
        zone_key1=ZoneKey("DK-DK1"),
        zone_key2=ZoneKey("DK-DK2"),
        session=session,
    )


def test_fetch_exchange_capacity_forecasts_month_ahead(
    requests_mock, session, snapshot
):
    export_data = base_path_to_mock / "ES_FR_capacity_month_ahead_export.xml"
    import_data = base_path_to_mock / "ES_FR_capacity_month_ahead_import.xml"

    requests_mock.register_uri(
        GET,
        "?documentType=A61&Contract_MarketAgreement.Type=A03&in_Domain=10YES-REE------0&out_Domain=10YFR-RTE------C",
        content=export_data.read_bytes(),
    )
    requests_mock.register_uri(
        GET,
        "?documentType=A61&Contract_MarketAgreement.Type=A03&in_Domain=10YFR-RTE------C&out_Domain=10YES-REE------0",
        content=import_data.read_bytes(),
    )

    assert snapshot == ENTSOE.fetch_exchange_capacity_forecasts_month_ahead(
        zone_key1=ZoneKey("ES"),
        zone_key2=ZoneKey("FR"),
        session=session,
    )
