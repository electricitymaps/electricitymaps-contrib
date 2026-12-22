import re
from datetime import datetime
from pathlib import Path

import pytest
from requests_mock import ANY, GET, POST
from syrupy.extensions.single_file import SingleFileAmberSnapshotExtension

from electricitymap.contrib.parsers.US_NEISO import (
    fetch_consumption_forecast,
    fetch_exchange,
    fetch_production,
    fetch_wind_solar_forecasts,
)
from electricitymap.contrib.types import ZoneKey

base_path_to_mock = Path("electricitymap/contrib/parsers/tests/mocks/US_NEISO")


def register_wsclient_mock(requests_mock, request_type: str, mock_file: str):
    requests_mock.register_uri(
        POST,
        "https://www.iso-ne.com/ws/wsclient",
        text=Path(base_path_to_mock, mock_file).read_text(),
        additional_matcher=lambda request: (
            f"_nstmp_requestType={request_type}" in request.text
        ),
    )


def test_fetch_production(requests_mock, session, caplog):
    # Rows from 2026-05-14, the day ISO-NE moved batteries out of "Other" and
    # into their own "Batteries" key (first row at 10:25 EDT)
    register_wsclient_mock(requests_mock, "genfuelmix", "production_20260514.json")
    # Behind-the-meter solar slots for every row but the 21:54 one
    register_wsclient_mock(requests_mock, "systemload", "systemload_20260514.json")

    production = fetch_production(
        zone_key=ZoneKey("US-NE-ISNE"),
        session=session,
        target_datetime=datetime.fromisoformat("2026-05-14T12:00-04:00"),
    )
    battery_and_unknown = {
        event["datetime"].strftime("%H:%M"): (
            event["storage"]["battery"],
            event["production"].get("unknown"),
        )
        for event in production
    }

    assert battery_and_unknown == {
        # Before the switch, "Other" is battery discharge (negative in storage)
        "06:54": (-145.0, None),
        "10:21": (-2.0, None),
        # From the switch, "Batteries" is battery discharge and "Other" is unknown
        "10:25": (-39.0, 3.0),
        # A row can come without "Batteries", without "Other" or without both
        "11:00": (0.0, 3.0),
        "20:05": (-484.0, None),
        "21:54": (0.0, None),
    }
    assert "Batteries" not in caplog.text

    solar = {
        event["datetime"].strftime("%H:%M"): event["production"]["solar"]
        for event in production
    }
    # Metered solar plus the behind-the-meter solar of the row's 5-minute slot
    assert solar == {
        "06:54": 73.0 + 344.0,
        "10:21": 318.0 + 1743.0,
        "10:25": 308.0 + 1749.0,
        "11:00": 293.0 + 1835.0,
        "20:05": 0.0,
        "21:54": 0.0,
    }
    assert "1 US-NE-ISNE datapoints have no behind-the-meter solar" in caplog.text


def test_fetch_consumption_forecast(requests_mock, session, snapshot):
    # Mock url request
    data = Path(base_path_to_mock, "day_ahead_load_forecast_20250317.xml")
    requests_mock.register_uri(
        POST,
        "https://www.iso-ne.com/ws/wsclient",
        text=data.read_text(),
    )

    # Run function under test
    assert snapshot == fetch_consumption_forecast(
        zone_key=ZoneKey("US-NE-ISNE"),
        session=session,
    )


def test_fetch_wind_solar_forecasts(requests_mock, session, snapshot):
    # Mock the initial page requests that set cookies
    requests_mock.register_uri(
        GET,
        "https://www.iso-ne.com/isoexpress/web/reports/operations/-/tree/seven-day-solar-power-forecast",
        text="mock response",
    )

    requests_mock.register_uri(
        GET,
        "https://www.iso-ne.com/isoexpress/web/reports/operations/-/tree/seven-day-wind-power-forecast",
        text="mock response",
    )

    # Mock wind forecast request
    data_wind = Path(base_path_to_mock, "seven_day_wind_power_forecast_20250225.csv")
    requests_mock.register_uri(
        GET,
        re.compile(r"https://www\.iso-ne\.com/transform/csv/wphf\?start=\d+"),
        text=data_wind.read_text(),
    )

    # Mock solar forecast request
    data_solar = Path(base_path_to_mock, "seven_day_solar_power_forecast_20250225.csv")
    requests_mock.register_uri(
        GET,
        re.compile(r"https://www\.iso-ne\.com/transform/csv/sphf\?start=\d+"),
        text=data_solar.read_text(),
    )

    # Run function under test
    assert snapshot == fetch_wind_solar_forecasts(
        zone_key=ZoneKey("US-NE-ISNE"),
        session=session,
    )


@pytest.mark.parametrize(
    ("zone_key1, zone_key2"),
    [
        (ZoneKey("CA-NB"), ZoneKey("US-NE-ISNE")),
        (ZoneKey("CA-QC"), ZoneKey("US-NE-ISNE")),
        (ZoneKey("US-NE-ISNE"), ZoneKey("US-NY-NYIS")),
    ],
)
def test_fetch_exchange(requests_mock, session, snapshot, zone_key1, zone_key2):
    data = Path(base_path_to_mock, f"exchange_{zone_key1}_{zone_key2}.json")
    requests_mock.register_uri(
        POST,
        ANY,
        text=data.read_text(),
    )

    # Run function under test
    assert snapshot(extension_class=SingleFileAmberSnapshotExtension) == fetch_exchange(
        zone_key1=zone_key1,
        zone_key2=zone_key2,
        session=session,
    )
