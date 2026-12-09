from datetime import datetime
from importlib import resources
from json import loads
from urllib.parse import parse_qs, urlparse

import freezegun
import pytest
from requests_mock import ANY, POST

from electricitymap.contrib.parsers.CO import (
    CO_DEMAND_URL,
    SIMEM_DEMAND,
    SIMEM_FUELS,
    SIMEM_GENERATION,
    SIMEM_PLANTS,
    SIMEM_PRICE,
    SIMEM_URL,
    fetch_consumption,
    fetch_price,
    fetch_production,
)
from electricitymap.contrib.parsers.lib.exceptions import ParserException

mock_files = resources.files("electricitymap.contrib.parsers.tests.mocks.CO")


def test_fetch_consumption_live(requests_mock, session, snapshot):
    requests_mock.register_uri(
        ANY,
        CO_DEMAND_URL,
        json=loads(mock_files.joinpath("cons_live.json").read_text()),
    )
    assert snapshot == fetch_consumption(session=session)


DAY = "2026-12-05"


def load(name):
    return loads(mock_files.joinpath(name).read_text())


def mock_simem(requests_mock, generation=None, price=None):
    """Serves trimmed real SIMEM responses: generation (one plant per type and fuel)
    and price of 2026-12-05, demand (3 retailers) of 2026-12-04."""
    generation = (
        load("simem_generation_20261205.json") if generation is None else generation
    )
    price = load("simem_price_20261205.json") if price is None else price
    by_day = {
        SIMEM_GENERATION: (DAY, generation),
        SIMEM_PRICE: (DAY, price),
        SIMEM_DEMAND: ("2026-12-04", load("simem_demand_20261204.json")),
    }
    always = {
        SIMEM_PLANTS: load("simem_plants_20261205.json"),
        SIMEM_FUELS: load("simem_fuels_20261205.json"),
    }

    def respond(request, context):
        query = parse_qs(urlparse(request.url).query)
        dataset = query["datasetId"][0]
        if dataset in always:
            return always[dataset]
        day, rows = by_day[dataset]
        return rows if query["startDate"][0] == day else []

    requests_mock.register_uri(POST, SIMEM_URL, json=respond)
    return generation, price


def test_fetch_production_dt(requests_mock, session, snapshot):
    mock_simem(requests_mock)
    dt = datetime.fromisoformat("2026-12-05T12:00:00-05:00")
    assert snapshot == fetch_production(session=session, target_datetime=dt)


@freezegun.freeze_time("2026-12-09 12:00:00")
def test_fetch_production_live_returns_the_newest_published_day(requests_mock, session):
    mock_simem(requests_mock)
    result = fetch_production(session=session)
    assert [r["datetime"].hour for r in result] == list(range(24))
    assert {r["datetime"].date().isoformat() for r in result} == {DAY}


def test_fetch_production_maps_plants_by_type_and_fuel(requests_mock, session):
    generation, _ = mock_simem(requests_mock)
    noon = next(
        r
        for r in fetch_production(
            session=session,
            target_datetime=datetime.fromisoformat("2026-12-05T12:00:00-05:00"),
        )
        if r["datetime"].hour == 12
    )["production"]

    def mw(*plants):
        return pytest.approx(
            sum(
                row["Valor"]
                for row in generation
                if row["CodigoPlanta"] in plants
                and row["FechaHora"] == "2026-12-05T12:00:00"
            )
            / 1000,
            abs=0.01,
        )

    assert noon["hydro"] == mw("PES1")
    assert noon["gas"] == mw("TBST", "MRL1")  # GAS NI, GAS
    assert noon["coal"] == mw("GE32")
    # ACPM, and plants that also burn gas: ACPM/GAS, COMBUSTOLEO/GAS
    assert noon["oil"] == mw("TVL1", "TSR1", "CTG2")
    assert noon["solar"] == mw("GYPO")
    assert noon["wind"] == mw("3EE4")
    assert noon["biomass"] == mw("2SXQ")  # Cogenerador
    assert noon["unknown"] == mw("4YCN")  # thermal plant without a listed fuel


def test_fetch_production_keeps_the_latest_settlement_version(requests_mock, session):
    generation, _ = mock_simem(requests_mock)
    first_hour = next(
        row
        for row in generation
        if row["CodigoPlanta"] == "PES1" and row["FechaHora"] == "2026-12-05T00:00:00"
    )
    # TX3 is published after TXF.
    generation += [
        {**first_hour, "Version": "TXF", "Valor": 1_000_000.0},
        {**first_hour, "Version": "TX3", "Valor": 2_000_000.0},
    ]
    result = fetch_production(
        session=session,
        target_datetime=datetime.fromisoformat("2026-12-05T12:00:00-05:00"),
    )
    assert result[0]["production"]["hydro"] == 2000.0


def test_fetch_production_raises_without_data(requests_mock, session):
    mock_simem(requests_mock)
    with pytest.raises(ParserException):
        fetch_production(
            session=session,
            target_datetime=datetime.fromisoformat("2026-12-01T12:00:00-05:00"),
        )


def test_fetch_consumption_dt(requests_mock, session, snapshot):
    mock_simem(requests_mock)
    dt = datetime.fromisoformat("2026-12-04T12:00:00-05:00")
    result = fetch_consumption(session=session, target_datetime=dt)
    # Both markets (regulated and not) of the 3 retailers in the fixture.
    demand = load("simem_demand_20261204.json")
    assert result[12]["consumption"] == pytest.approx(
        sum(r["Valor"] for r in demand if r["FechaHora"] == "2026-12-04T12:00:00")
        / 1000,
        abs=0.01,
    )
    assert snapshot == result


def test_fetch_price_dt(requests_mock, session, snapshot):
    mock_simem(requests_mock)
    dt = datetime.fromisoformat("2026-12-05T12:00:00-05:00")
    assert snapshot == fetch_price(session=session, target_datetime=dt)


@freezegun.freeze_time("2026-12-09 12:00:00")
def test_fetch_price_live_returns_the_newest_published_day(requests_mock, session):
    mock_simem(requests_mock)
    result = fetch_price(session=session)
    assert [r["datetime"].hour for r in result] == list(range(24))
    assert {r["datetime"].date().isoformat() for r in result} == {DAY}


def test_fetch_price_keeps_the_national_price_of_the_latest_version(
    requests_mock, session
):
    _, price = mock_simem(requests_mock)
    first_hour = next(
        r
        for r in price
        if r["CodigoVariable"] == "PB_Nal" and r["FechaHora"] == "2026-12-05T00:00:00"
    )
    price += [
        {**first_hour, "Version": "TX2", "Valor": 1.0},
        {**first_hour, "Version": "TXR", "Valor": 2.0},
    ]
    result = fetch_price(
        session=session,
        target_datetime=datetime.fromisoformat("2026-12-05T12:00:00-05:00"),
    )
    assert len(result) == 24
    assert result[0]["price"] == 2.0
