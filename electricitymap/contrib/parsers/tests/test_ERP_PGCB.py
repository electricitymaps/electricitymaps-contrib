from datetime import datetime
from importlib import resources

import pytest
from requests_mock import ANY, GET
from syrupy.extensions.single_file import SingleFileAmberSnapshotExtension

from electricitymap.contrib.parsers.ERP_PGCB import (
    domestic_generation_mw,
    fetch_exchange,
    fetch_production,
)
from electricitymap.contrib.types import ZoneKey

historical_dt = datetime.fromisoformat("2026-11-24 00:00:00 +06:00")


def _load_mock_response(requests_mock, target_datetime):
    mock_data_file = "latest.html"
    if target_datetime:
        mock_data_file = "historical.html"

    requests_mock.register_uri(
        GET,
        ANY,
        text=resources.files("electricitymap.contrib.parsers.tests.mocks.ERP_PGCB")
        .joinpath(mock_data_file)
        .read_text(),
    )


@pytest.mark.parametrize("target_datetime", [None, historical_dt])
def test_exchanges(requests_mock, session, snapshot, target_datetime):
    _load_mock_response(requests_mock, target_datetime)
    assert snapshot(extension_class=SingleFileAmberSnapshotExtension) == fetch_exchange(
        ZoneKey("BD"),
        ZoneKey("IN-NE"),
        session=session,
        target_datetime=target_datetime,
    )


@pytest.mark.parametrize("target_datetime", [None, historical_dt])
def test_fetch_production(requests_mock, session, snapshot, target_datetime):
    _load_mock_response(requests_mock, target_datetime)
    assert snapshot(
        extension_class=SingleFileAmberSnapshotExtension
    ) == fetch_production(session=session, target_datetime=target_datetime)


def test_fetch_production_nuclear_and_midnight_row(requests_mock, session):
    _load_mock_response(requests_mock, historical_dt)
    production = {
        event["datetime"]: event["production"]
        for event in fetch_production(session=session, target_datetime=historical_dt)
    }

    # The "24-11-2026 00:00" row is the last hour of the previous day (local time).
    assert datetime.fromisoformat("2026-11-23 23:00:00 +06:00") in production
    # The "24-11-2026 23:00" row covers 22:00-23:00 local time.
    assert max(production) == datetime.fromisoformat("2026-11-24 22:00:00 +06:00")

    # Rooppur was test-running on 2026-11-24, so nuclear is reported for part of the day.
    nuclear = [mix.get("nuclear") for mix in production.values()]
    assert all(value is not None for value in nuclear)
    assert max(nuclear) > 200
    assert min(nuclear) == 0


def test_domestic_generation_subtracts_all_imports():
    row = {
        "total_generation": 1000.0,
        "bd_import_bheramara": 100.0,
        "bd_import_tripura": 50.0,
        "bd_import_adani": None,  # e.g. before Adani was connected
        "bd_import_nepal": 38.0,
    }
    assert domestic_generation_mw(row) == 812.0
    assert domestic_generation_mw({**row, "total_generation": None}) is None
