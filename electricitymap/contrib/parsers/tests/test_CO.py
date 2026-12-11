from datetime import datetime
from importlib import resources
from json import loads
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

import freezegun
import pandas as pd
import pytest
from requests_mock import ANY, POST

from electricitymap.contrib.parsers.CO import (
    CO_DEMAND_URL,
    SIMEM_FUELS,
    SIMEM_GENERATION,
    SIMEM_PLANTS,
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


@patch("pydataxm.pydataxm.ReadDB")
def test_fetch_consumption_dt(mock_readdb, snapshot):
    readdb = mock_readdb.return_value
    readdb.request_data.side_effect = [
        pd.read_json(mock_files.joinpath("cons_dt.json")),
    ]
    dt = datetime.fromisoformat("2025-01-01T00:00:00-05:00")
    assert snapshot == fetch_consumption(target_datetime=dt)


DAY = "2026-12-05"


def mock_simem(requests_mock, generation=None):
    """Serves trimmed SIMEM responses of 2026-12-05: one plant per type and fuel."""
    if generation is None:
        generation = loads(
            mock_files.joinpath("simem_generation_20261205.json").read_text()
        )
    datasets = {
        SIMEM_PLANTS: loads(
            mock_files.joinpath("simem_plants_20261205.json").read_text()
        ),
        SIMEM_FUELS: loads(
            mock_files.joinpath("simem_fuels_20261205.json").read_text()
        ),
    }

    def respond(request, context):
        query = parse_qs(urlparse(request.url).query)
        if query["datasetId"][0] == SIMEM_GENERATION:
            return generation if query["startDate"][0] == DAY else []
        return datasets[query["datasetId"][0]]

    requests_mock.register_uri(POST, SIMEM_URL, json=respond)
    return generation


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
    generation = mock_simem(requests_mock)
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
    generation = mock_simem(requests_mock)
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


@patch("pydataxm.pydataxm.ReadDB")
def test_fetch_price_live(mock_readdb, snapshot):
    readdb = mock_readdb.return_value
    readdb.request_data.side_effect = [
        pd.read_json(mock_files.joinpath("price_live.json")),
    ]
    assert snapshot == fetch_price()


@patch("pydataxm.pydataxm.ReadDB")
def test_fetch_price_dt(mock_readdb, snapshot):
    readdb = mock_readdb.return_value
    readdb.request_data.side_effect = [
        pd.read_json(mock_files.joinpath("price_dt.json")),
    ]
    dt = datetime.fromisoformat("2025-01-01T00:00:00-05:00")
    assert snapshot == fetch_price(target_datetime=dt)
