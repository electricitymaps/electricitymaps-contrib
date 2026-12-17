from collections import Counter
from datetime import UTC, datetime
from importlib import resources
from json import loads

import pytest
from freezegun import freeze_time
from requests import Session
from requests_mock import GET

from electricitymap.contrib.parsers import CL
from electricitymap.contrib.parsers.lib.exceptions import ParserException
from electricitymap.contrib.types import ZoneKey

MOCKS = resources.files("electricitymap.contrib.parsers.tests.mocks.CL")


@pytest.fixture(autouse=True)
def mock_response(requests_mock, monkeypatch):
    # One plant per technology. 2026-11-08 is complete, 2026-11-09 was still being
    # published when fetched on 2026-11-10 (no 23:00, few plants in the evening).
    monkeypatch.setenv("CL_SEN_SIP_API_KEY", "token")
    # Other days have no data (later registrations take precedence).
    requests_mock.register_uri(GET, CL.API_URL, json={"data": [], "totalPages": 0})
    for day, page in (("2026-11-08", 1), ("2026-11-08", 2), ("2026-11-09", 1)):
        requests_mock.register_uri(
            GET,
            f"{CL.API_URL}?startDate={day}&endDate={day}&pageSize=10000&page={page}",
            json=loads(
                MOCKS.joinpath(
                    f"generacion_real_{day.replace('-', '')}_p{page}.json"
                ).read_text()
            ),
        )


def test_snapshot_historical_data(session, snapshot):
    assert snapshot == CL.fetch_production(
        ZoneKey("CL-SEN"),
        session=session,
        target_datetime=datetime(2026, 11, 8, 12, tzinfo=UTC),
    )


@freeze_time("2026-11-09 12:00:00")
def test_live_fetches_yesterday_and_today(session):
    production = CL.fetch_production(ZoneKey("CL-SEN"), session=session)

    hours_per_day = Counter(
        event["datetime"].date().isoformat() for event in production
    )
    assert hours_per_day == {"2026-11-08": 24, "2026-11-09": 23}


def test_returns_a_partially_published_day_as_it_is(session):
    production = CL.fetch_production(
        ZoneKey("CL-SEN"),
        session=session,
        target_datetime=datetime(2026, 11, 9, 12, tzinfo=UTC),
    )

    # 2026-11-09's 23:00 is not published yet, so it is missing rather than zero.
    hours_per_day = Counter(
        event["datetime"].date().isoformat() for event in production
    )
    assert hours_per_day == {"2026-11-08": 24, "2026-11-09": 23}
    assert max(event["datetime"] for event in production).hour == 22


def test_refetch_fetches_the_week_up_to_the_target_day_one_day_at_a_time(
    session, requests_mock
):
    CL.fetch_production(
        ZoneKey("CL-SEN"),
        session=session,
        target_datetime=datetime(2026, 11, 8, 12, tzinfo=UTC),
    )

    days = [request.qs["startdate"][0] for request in requests_mock.request_history]
    assert list(dict.fromkeys(days)) == [f"2026-11-0{day}" for day in range(2, 9)]


def test_retries_on_429():
    # requests_mock bypasses the HTTP adapter, so check the retry config it would use.
    session = CL.mount_retry(Session(), CL.RETRY)
    retry = session.adapters["https://"].max_retries
    assert 429 in retry.status_forcelist
    assert retry.backoff_jitter > 0


def test_skips_the_hour_that_does_not_exist_when_clocks_go_forward(
    session, requests_mock
):
    # On 2026-09-06 clocks go from 00:00 to 01:00, but the API still reports a 00:00.
    def row(hour, mw):
        return {
            "id_opreal": 1,
            "fecha_hora": f"2026-09-06 {hour}:00:00",
            "gen_real_mw": mw,
            "tipo_tecnologia": "Solar",
            "subtipo_tecnologia": None,
        }

    requests_mock.register_uri(
        GET,
        f"{CL.API_URL}?startDate=2026-09-06&endDate=2026-09-06&pageSize=10000&page=1",
        json={"data": [row("00", 1.0), row("01", 2.0)], "totalPages": 1},
    )

    production = CL.fetch_production(
        ZoneKey("CL-SEN"),
        session=session,
        target_datetime=datetime(2026, 9, 6, 12, tzinfo=UTC),
    )

    assert [
        (event["datetime"], event["production"]["solar"]) for event in production
    ] == [(datetime(2026, 9, 6, 4, tzinfo=UTC), 2.0)]


def test_errors_do_not_leak_the_api_key(session, requests_mock):
    requests_mock.register_uri(GET, CL.API_URL, status_code=403)

    with pytest.raises(ParserException) as error:
        CL.fetch_production(
            ZoneKey("CL-SEN"),
            session=session,
            target_datetime=datetime(2026, 11, 8, 12, tzinfo=UTC),
        )

    assert "token" not in str(error.value)
    assert error.value.__cause__ is None and error.value.__suppress_context__


def test_cogeneration_is_biomass_when_it_counts_as_renewable(session, requests_mock):
    def row(plant, factor_ernc, mw):
        return {
            "id_opreal": plant,
            "fecha_hora": "2026-11-04 12:00:00",
            "gen_real_mw": mw,
            "tipo_tecnologia": "Térmica",
            "subtipo_tecnologia": "Cogeneración",
            "factor_ernc": factor_ernc,
        }

    requests_mock.register_uri(
        GET,
        f"{CL.API_URL}?startDate=2026-11-04&endDate=2026-11-04&pageSize=10000&page=1",
        json={"data": [row(1, 1.0, 40.0), row(2, 0.0, 20.0)], "totalPages": 1},
    )

    production = CL.fetch_production(
        ZoneKey("CL-SEN"),
        session=session,
        target_datetime=datetime(2026, 11, 4, 18, tzinfo=UTC),
    )

    assert production[0]["production"] == {"biomass": 40.0, "unknown": 20.0}


def test_rows_lost_at_a_page_boundary_are_fetched_with_another_page_size(
    session, requests_mock
):
    def row(plant):
        return {
            "id_opreal": plant,
            "fecha_hora": "2026-11-04 12:00:00",
            "gen_real_mw": float(plant),
            "tipo_tecnologia": "Solar",
            "subtipo_tecnologia": None,
        }

    def pages(*pages):
        return [{"json": {"data": data, "totalPages": len(pages)}} for data in pages]

    url = f"{CL.API_URL}?startDate=2026-11-04&endDate=2026-11-04"
    requests_mock.register_uri(GET, f"{url}&pageSize=1&page=1", json={"totalPages": 3})
    # Plant 2 comes on both 10k pages and plant 3 on none.
    for page, response in enumerate(pages([row(1), row(2)], [row(2)]), start=1):
        requests_mock.register_uri(GET, f"{url}&pageSize=10000&page={page}", **response)
    for page, response in enumerate(pages([row(1), row(3)], [row(2)]), start=1):
        requests_mock.register_uri(GET, f"{url}&pageSize=9000&page={page}", **response)

    production = CL.fetch_production(
        ZoneKey("CL-SEN"),
        session=session,
        target_datetime=datetime(2026, 11, 4, 18, tzinfo=UTC),
    )

    # Not 1 + 2 + 2 (duplicate counted) or 1 + 2 (row lost).
    assert production[0]["production"]["solar"] == 1 + 2 + 3
