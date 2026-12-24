import re
from datetime import datetime
from pathlib import Path

import pytest
from requests_mock import GET
from syrupy.extensions.single_file import SingleFileAmberSnapshotExtension

from electricitymap.contrib.parsers import UY
from electricitymap.contrib.parsers.UY import (
    fetch_consumption,
    fetch_exchange,
    fetch_production,
)
from electricitymap.contrib.types import ZoneKey


@pytest.fixture(autouse=True)
def register_mock_uris(requests_mock):
    html = Path("electricitymap/contrib/parsers/tests/mocks/UY/html.html")
    requests_mock.register_uri(
        GET,
        "https://pronos.adme.com.uy/gpf.php",
        text=html.read_text(),
    )
    data = Path("electricitymap/contrib/parsers/tests/mocks/UY/data.ods")
    requests_mock.register_uri(
        GET,
        re.compile(r"https://pronos\.adme\.com\.uy.*cache.*"),
        content=data.read_bytes(),
    )
    # The executed dispatch of the month in the mock data is not published yet
    requests_mock.register_uri(
        GET,
        re.compile(r"https://www\.adme\.com\.uy/detalleejecucionhoraria/.*"),
        status_code=404,
    )


def test_fetch_production(session, snapshot):
    assert snapshot == fetch_production(
        zone_key=ZoneKey("UY"),
        session=session,
    )


def test_fetch_data_rejects_empty_sheet_name(session):
    with pytest.raises(AssertionError):
        UY.fetch_data(
            session=session,
            target_datetime=datetime(2025, 2, 5, tzinfo=UY.UY_TZ),
            sheet_name="",
        )


def test_fetch_production_skips_blank_rows(session, monkeypatch):
    fetch_data = UY.fetch_data

    def fetch_data_with_blank_row(**kwargs):
        data = fetch_data(**kwargs)
        data.iloc[5] = None
        return data

    monkeypatch.setattr(UY, "fetch_data", fetch_data_with_blank_row)
    production = fetch_production(zone_key=ZoneKey("UY"), session=session)
    assert datetime(2025, 2, 5, 0, 50, tzinfo=UY.UY_TZ) not in [
        event["datetime"] for event in production
    ]


def test_fetch_consumption(session, snapshot):
    assert snapshot == fetch_consumption(
        zone_key=ZoneKey("UY"),
        session=session,
    )


@pytest.mark.parametrize("zone_key", [ZoneKey("AR"), ZoneKey("BR-S")])
def test_fetch_exchange(session, snapshot, zone_key):
    assert snapshot(extension_class=SingleFileAmberSnapshotExtension) == fetch_exchange(
        zone_key1=ZoneKey("UY"),
        zone_key2=zone_key,
        session=session,
    )
