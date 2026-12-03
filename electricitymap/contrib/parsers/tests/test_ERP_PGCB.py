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


def test_fetch_production_uses_label_time_and_parses_nuclear(requests_mock, session):
    _load_mock_response(requests_mock, historical_dt)
    production = {
        event["datetime"]: event["production"]
        for event in fetch_production(session=session, target_datetime=historical_dt)
    }

    # The rows are readings at the labelled time, so a day's page covers
    # 00:00-23:00 local time of that day.
    assert min(production) == datetime.fromisoformat("2026-11-24 00:00:00 +06:00")
    assert max(production) == datetime.fromisoformat("2026-11-24 23:00:00 +06:00")
    assert any(mix.get("nuclear") for mix in production.values())


def test_domestic_generation_subtracts_all_imports():
    row = {
        "time": datetime.fromisoformat("2025-01-01 12:00:00 +06:00"),
        "total_generation": 1000.0,
        "bd_import_bheramara": 100.0,
        "bd_import_tripura": 50.0,
        "bd_import_adani": 700.0,
        "bd_import_nepal": 38.0,
    }
    assert domestic_generation_mw(row) == 112.0
    assert domestic_generation_mw({**row, "total_generation": None}) is None
    # Once a column exists, an empty cell is missing data, not zero.
    assert domestic_generation_mw({**row, "bd_import_nepal": None}) is None

    # Before the Adani and Nepal columns existed, their empty cells are skipped.
    before = {
        **row,
        "time": datetime.fromisoformat("2024-08-27 12:00:00 +06:00"),
        "bd_import_adani": None,
        "bd_import_nepal": None,
    }
    assert domestic_generation_mw(before) == 850.0
