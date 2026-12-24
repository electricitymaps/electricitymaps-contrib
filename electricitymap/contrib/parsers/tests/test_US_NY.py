#!/usr/bin/env python3

"""Tests for US_NY.py"""

import datetime as dt
from pathlib import Path
from unittest.mock import patch

import pytest
from freezegun import freeze_time
from requests.exceptions import HTTPError

from electricitymap.contrib.parsers import US_NY
from electricitymap.contrib.types import ZoneKey


def test_snapshot_fetch_consumption_forecast(requests_mock, session, snapshot):
    requests_mock.register_uri(
        "GET",
        "http://mis.nyiso.com/public/csv/isolf/20250219isolf.csv",
        content=Path(
            "electricitymap/contrib/parsers/tests/mocks/US_NY/20250219isolf.csv"
        ).read_bytes(),
    )

    with freeze_time("2025-02-20 00:00:00"):
        result = US_NY.fetch_consumption_forecast(
            zone_key=ZoneKey("US-NY-NYIS"),
            session=session,
        )

    assert snapshot == result


def test_snapshot_fetch_production_more_than_9_days_in_past(
    requests_mock, session, snapshot
):
    requests_mock.register_uri(
        "GET",
        "http://mis.nyiso.com/public/csv/rtfuelmix/20250201rtfuelmix_csv.zip",
        content=Path(
            "electricitymap/contrib/parsers/tests/mocks/US_NY/20250201rtfuelmix_csv.zip"
        ).read_bytes(),
    )

    result = US_NY.fetch_production(
        zone_key=ZoneKey("US-NY-NYIS"),
        session=session,
        target_datetime=dt.datetime.fromisoformat("2025-02-20 00:00:00"),
    )

    assert snapshot == result


def test_fetch_exchange_ca_qc_includes_chpe(requests_mock, session):
    # Three interfaces connect Quebec and New York in the NYISO file: SCH - HQ - NY,
    # SCH - HQ_CEDARS and SCH - HQ_CHPE. SCH - HQ_IMPORT_EXPORT is listed too but
    # does not include CHPE, so it is not part of the sum.
    requests_mock.register_uri(
        "GET",
        "http://mis.nyiso.com/public/csv/ExternalLimitsFlows/20261208ExternalLimitsFlows.csv",
        content=Path(
            "electricitymap/contrib/parsers/tests/mocks/US_NY/20261208ExternalLimitsFlows.csv"
        ).read_bytes(),
    )

    result = US_NY.fetch_exchange(
        zone_key1=ZoneKey("CA-QC"),
        zone_key2=ZoneKey("US-NY-NYIS"),
        session=session,
        target_datetime=dt.datetime(2026, 12, 8, 12, tzinfo=US_NY.TIMEZONE),
    )

    assert [(e["datetime"], e["netFlow"]) for e in result] == [
        # SCH - HQ - NY -1000, SCH - HQ_CEDARS 0, SCH - HQ_CHPE 1250
        (dt.datetime(2026, 12, 8, 0, 0, tzinfo=US_NY.TIMEZONE), 250.0),
        (dt.datetime(2026, 12, 8, 12, 0, tzinfo=US_NY.TIMEZONE), 250.0),
        # SCH - HQ - NY -327, SCH - HQ_CEDARS 0, SCH - HQ_CHPE 1250
        (dt.datetime(2026, 12, 8, 18, 30, tzinfo=US_NY.TIMEZONE), 923.0),
    ]
    assert {e["sortedZoneKeys"] for e in result} == {"CA-QC->US-NY-NYIS"}


@pytest.mark.parametrize(
    "target, local_date",
    [
        (dt.datetime(2025, 1, 1, 4, 30, tzinfo=dt.UTC), "20241231"),
        (dt.datetime(2025, 7, 1, 3, 30, tzinfo=dt.UTC), "20250630"),
        (dt.datetime(2025, 7, 1, 4, 30, tzinfo=dt.UTC), "20250701"),
        (dt.datetime(2025, 1, 1, 0, 30), "20250101"),
    ],
)
def test_production_archive_uses_new_york_date(session, target, local_date):
    with patch.object(US_NY, "read_zip_data", side_effect=HTTPError) as read_zip:
        US_NY.fetch_production(session=session, target_datetime=target)

    read_zip.assert_called_once_with(
        session,
        f"http://mis.nyiso.com/public/csv/rtfuelmix/{local_date[:6]}01rtfuelmix_csv.zip",
        f"{local_date}rtfuelmix.csv",
    )
