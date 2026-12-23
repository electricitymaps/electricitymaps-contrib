import json
from datetime import UTC, datetime, timedelta
from importlib import resources
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

import pytest
from requests import ConnectionError as RequestsConnectionError
from requests import Timeout
from requests_mock import ANY, GET

from electricitymap.contrib.lib.models.events import EventSourceType
from electricitymap.contrib.parsers import EIA
from electricitymap.contrib.parsers.lib.exceptions import ParserException
from electricitymap.contrib.types import ZoneKey


@pytest.fixture(autouse=True)
def eia_env(monkeypatch):
    monkeypatch.setenv("EIA_KEY", "token")
    monkeypatch.setattr(EIA, "RATE_LIMITER", EIA.RateLimiter(timedelta(0)))


@pytest.fixture(autouse=True)
def retry_waits(monkeypatch):
    """The waits between attempts, recorded instead of slept."""
    waits = []
    monkeypatch.setattr(EIA._get.retry, "sleep", waits.append)
    return waits


def mock_production_mix(requests_mock, files=None, default=None):
    """Answer production requests with the rows of every respondent they ask for.

    `files` maps a respondent and fuel to the mock file with its rows, and `default`
    is the file of all the others, which have no rows without it.
    """

    def respond(request, context):
        rows = []
        for respondent in parse_qs(urlparse(request.url).query)["facets[respondent][]"]:
            for fuel in EIA.TYPES.values():
                file = (files or {}).get((respondent, fuel), default)
                if file is None:
                    continue
                mock = json.loads(
                    resources.files("electricitymap.contrib.parsers.tests.mocks.EIA")
                    .joinpath(file)
                    .read_text()
                )
                rows += [
                    {**row, "respondent": respondent, "fueltype": fuel}
                    for row in mock["response"]["data"]
                ]
        return {"response": {"data": rows}}

    requests_mock.get(ANY, json=respond)


def test_parse_hourly_interval():
    """
    We add a 'frequency=hourly' parameter to our EIA API requests; this
    requests results grouped by hourly intervals in UTC time.

    Each time window in the response indicates the _end_ of that hourly
    interval; ElectricityMaps stores intervals using start hour instead.
    """
    fixtures = [
        ("2022-02-28T23", datetime(2022, 2, 28, 22, 0, 0, tzinfo=UTC)),
        ("2022-03-01T00", datetime(2022, 2, 28, 23, 0, 0, tzinfo=UTC)),
        ("2022-03-01T01", datetime(2022, 3, 1, 0, 0, 0, tzinfo=UTC)),
    ]

    for period, expected in fixtures:
        result = EIA._parse_hourly_interval(period)
        assert result == expected


def test_fetch_production_mix(requests_mock, session, snapshot):
    mock_production_mix(requests_mock, default="US_NW_AVRN-wind.json")
    data_list = EIA.fetch_production_mix(ZoneKey("US-NW-PGE"), session)

    assert data_list == snapshot


def test_fetch_production_mix_sends_one_request(requests_mock, session):
    mock_production_mix(requests_mock, default="US_SMTH-coal.json")
    EIA.fetch_production_mix(ZoneKey("US-SW-SRP"), session)

    assert requests_mock.call_count == 1
    query = parse_qs(urlparse(requests_mock.last_request.url).query)
    assert query["facets[respondent][]"] == ["SRP", "DEAA", "HGMA"]


def test_US_NW_AVRN_rerouting(requests_mock, session, snapshot):
    mock_production_mix(
        requests_mock,
        {
            ("AVRN", "WND"): "US_NW_AVRN-wind.json",
            ("PACW", "NG"): "US_NW_PACW-gas.json",
            ("PACW", "WAT"): "US_SMTH-coal.json",
            ("PACW", "SUN"): "US_SMTH-coal.json",
            ("PACW", "WND"): "US_SMTH-coal.json",
            ("BPAT", "WND"): "US_NW_BPAT-wind.json",
            ("BPAT", "NG"): "US_SMTH-coal.json",
            ("BPAT", "WAT"): "US_SMTH-coal.json",
            ("BPAT", "NUC"): "US_SMTH-coal.json",
            ("BPAT", "SUN"): "US_SMTH-coal.json",
            ("AVRN", "NG"): "US_NW_AVRN-gas.json",
        },
    )

    data_list = EIA.fetch_production_mix(ZoneKey("US-NW-PACW"), session)
    assert data_list == snapshot
    data_list = EIA.fetch_production_mix(ZoneKey("US-NW-BPAT"), session)
    assert data_list == snapshot


def test_US_CAR_SC_nuclear_split(requests_mock, session, snapshot):
    mock_production_mix(
        requests_mock,
        {
            ("SC", "COL"): "US_SMTH-coal.json",
            ("SC", "NG"): "US_SMTH-coal.json",
            ("SC", "WAT"): "US_SMTH-coal.json",
            ("SC", "OIL"): "US_SMTH-coal.json",
            ("SC", "SUN"): "US_SMTH-coal.json",
            ("SC", "NUC"): "US_CAR_SC-nuclear.json",
            ("SCEG", "NUC"): "US_CAR_SCEG-nuclear.json",
            ("SCEG", "COL"): "US_SMTH-coal.json",
            ("SCEG", "NG"): "US_SMTH-coal.json",
            ("SCEG", "WAT"): "US_SMTH-coal.json",
            ("SCEG", "OIL"): "US_SMTH-coal.json",
            ("SCEG", "SUN"): "US_SMTH-coal.json",
        },
    )

    data_list = EIA.fetch_production_mix(ZoneKey("US-CAR-SC"), session)
    assert data_list == snapshot
    data_list = EIA.fetch_production_mix(ZoneKey("US-CAR-SCEG"), session)
    assert data_list == snapshot


def test_check_transfer_mixes():
    for production in EIA.PRODUCTION_ZONES_TRANSFERS.values():
        all_production = production.get("all", {})
        for production_type, supplying_zones in production.items():
            if production_type == "all":
                continue
            for zone in supplying_zones:
                if zone in all_production:
                    raise Exception(
                        f"{zone} is both in the all production export\
                        and exporting its {production_type} production. \
                        This is not possible please fix this ambiguity."
                    )


def test_hydro_transfer_mix(requests_mock, session, snapshot):
    """
    Make sure that with zones that integrate production only zones
    the hydro production events are properly handled and the storage
    is accounted for on a zone by zone basis.
    """
    mock_production_mix(
        requests_mock,
        {
            ("SRP", "COL"): "US_SMTH-coal.json",
            ("SRP", "NG"): "US_SMTH-coal.json",
            ("SRP", "NUC"): "US_SMTH-coal.json",
            ("SRP", "SUN"): "US_SMTH-coal.json",
            ("SRP", "WND"): "US_SMTH-coal.json",
            ("DEAA", "WAT"): "US_SW_DEAA-hydro.json",
            ("HGMA", "WAT"): "US_SW_HGMA-hydro.json",
            ("SRP", "WAT"): "US_SW_SRP-hydro.json",
        },
    )

    data = EIA.fetch_production_mix(ZoneKey("US-SW-SRP"), session)
    assert data == snapshot


def test_exchange_transfer(requests_mock, session):
    exchange_key = "US-FLA-FPC->US-FLA-FPL"
    remapped_exchange_key = "US-FLA-FPC->US-FLA-NSB"
    # target_datetime = (
    #     "2020-01-07T05:00:00+00:00"  # Last datapoint before decommissioning of NSB
    # )
    # 1. Get data directly from EIA for both
    fpl_exchange_data = json.loads(
        resources.files("electricitymap.contrib.parsers.tests.mocks.EIA")
        .joinpath("US-FLA-FPC_US-FLA-FPL_exchange.json")
        .read_text()
    )
    requests_mock.register_uri(
        GET,
        # For example:
        # https://api.eia.gov/v2/electricity/rto/interchange-data/data/?data[]=value&facets[fromba][]=FPC&facets[toba][]=FPL&frequency=hourly&api_key=token&sort[0][column]=period&sort[0][direction]=desc&length=24
        EIA.EXCHANGE.format(EIA.EXCHANGES[exchange_key]),
        json=fpl_exchange_data,
    )
    nsb_exchange_data = json.loads(
        resources.files("electricitymap.contrib.parsers.tests.mocks.EIA")
        .joinpath("US-FLA-FPC_US-FLA-NSB_exchange.json")
        .read_text()
    )
    requests_mock.register_uri(
        GET,
        # For example:
        # https://api.eia.gov/v2/electricity/rto/interchange-data/data/?data[]=value&facets[fromba][]=FPC&facets[toba][]=NSB&frequency=hourly&api_key=token&sort[0][column]=period&sort[0][direction]=desc&length=24
        EIA.EXCHANGE.format(EIA.EXCHANGES[remapped_exchange_key]),
        json=nsb_exchange_data,
    )

    # 2. Get data from the EIA parser fetch_exchange for
    # US-FLA-FPC->US-FLA-FPL
    z_k_1, z_k_2 = exchange_key.split("->")
    data_list = EIA.fetch_exchange(ZoneKey(z_k_1), ZoneKey(z_k_2), session)

    # Verify that the sum of the data directly fetched matches the data
    # from the parser.
    for fpl, nsb, parser in zip(
        fpl_exchange_data["response"]["data"],
        nsb_exchange_data["response"]["data"],
        data_list,
        strict=True,
    ):
        assert fpl["value"] + nsb["value"] == parser["netFlow"]


def test_fetch_production_mix_discards_null(requests_mock, session, snapshot):
    mock_production_mix(requests_mock, default="US-NW-PGE-with-nulls.json")

    data_list = EIA.fetch_production_mix(ZoneKey("US-NW-PGE"), session)

    assert data_list == snapshot

    assert datetime(2022, 10, 31, 11, 0, tzinfo=UTC) == data_list[0]["datetime"]


def test_fetch_exchange(requests_mock, session):
    requests_mock.register_uri(
        GET,
        ANY,
        json=json.loads(
            resources.files("electricitymap.contrib.parsers.tests.mocks.EIA")
            .joinpath("US-NW-BPAT-US-NW-NWMT-exchange.json")
            .read_text()
        ),
    )
    data_list = EIA.fetch_exchange(
        ZoneKey("US-NW-BPAT"), ZoneKey("US-NW-NWMT"), session
    )
    expected = [
        {
            "source": "eia.gov",
            "datetime": datetime(2022, 2, 28, 22, 0, tzinfo=UTC),
            "sortedZoneKeys": "US-NW-BPAT->US-NW-NWMT",
            "netFlow": -12,
        },
        {
            "source": "eia.gov",
            "datetime": datetime(2022, 2, 28, 23, 0, tzinfo=UTC),
            "sortedZoneKeys": "US-NW-BPAT->US-NW-NWMT",
            "netFlow": -11,
        },
        {
            "source": "eia.gov",
            "datetime": datetime(2022, 3, 1, 0, 0, tzinfo=UTC),
            "sortedZoneKeys": "US-NW-BPAT->US-NW-NWMT",
            "netFlow": -2,
        },
    ]
    assert len(data_list) == len(expected)
    for i, data in enumerate(data_list):
        assert data["source"] == expected[i]["source"]
        assert data["datetime"] == expected[i]["datetime"]
        assert data["sortedZoneKeys"] == expected[i]["sortedZoneKeys"]
        assert data["netFlow"] == expected[i]["netFlow"]


def test_fetch_consumption(requests_mock, session):
    requests_mock.register_uri(
        GET,
        ANY,
        json=json.loads(
            resources.files("electricitymap.contrib.parsers.tests.mocks.EIA")
            .joinpath("US_NW_BPAT-consumption.json")
            .read_text()
        ),
    )
    data_list = EIA.fetch_consumption(ZoneKey("US-NW-BPAT"), session)
    expected = [
        {
            "source": "eia.gov",
            "datetime": datetime(2023, 5, 1, 9, 0, tzinfo=UTC),
            "consumption": 4792,
        },
        {
            "source": "eia.gov",
            "datetime": datetime(2023, 5, 1, 10, 0, tzinfo=UTC),
            "consumption": 6215,
        },
    ]
    assert len(data_list) == len(expected)
    for i, data in enumerate(data_list):
        assert data["source"] == expected[i]["source"]
        assert data["datetime"] == expected[i]["datetime"]
        assert data["consumption"] == expected[i]["consumption"]


def test_fetch_forecasted_consumption(requests_mock, session):
    requests_mock.register_uri(
        GET,
        ANY,
        json=json.loads(
            resources.files("electricitymap.contrib.parsers.tests.mocks.EIA")
            .joinpath("US_NW_BPAT-consumption.json")
            .read_text()
        ),
    )
    data_list = EIA.fetch_consumption_forecast(ZoneKey("US-NW-BPAT"), session)
    expected = [
        {
            "source": "eia.gov",
            "datetime": datetime(2023, 5, 1, 9, 0, tzinfo=UTC),
            "consumption": 4792,
        },
        {
            "source": "eia.gov",
            "datetime": datetime(2023, 5, 1, 10, 0, tzinfo=UTC),
            "consumption": 6215,
        },
    ]
    assert len(data_list) == len(expected)
    for i, data in enumerate(data_list):
        assert data["source"] == expected[i]["source"]
        assert data["datetime"] == expected[i]["datetime"]
        assert data["consumption"] == expected[i]["consumption"]
        assert data["sourceType"] == EventSourceType.forecasted


def test_fetch_returns_storage(requests_mock, session, snapshot):
    mock_production_mix(requests_mock, default="US_CAL_IID-battery_storage.json")

    data_list = EIA.fetch_production_mix(ZoneKey("US-CAL-IID"), session)

    assert data_list == snapshot


@pytest.mark.parametrize(
    "response",
    [
        {"status_code": 429, "json": {"error": {"code": "OVER_RATE_LIMIT"}}},
        {"status_code": 200, "json": {"error": "unexpected"}},
        {"status_code": 502, "text": "<html></html>"},
    ],
)
def test_raises_when_eia_does_not_return_data(requests_mock, session, response):
    requests_mock.get(ANY, **response)

    with pytest.raises(ParserException, match=f"status={response['status_code']}"):
        EIA.fetch_production_mix(ZoneKey("US-CAL-BANC"), session)


@pytest.mark.parametrize(
    "failure, expected_wait",
    [
        ({"status_code": 429, "headers": {"Retry-After": "5"}}, 5),
        ({"status_code": 503}, 2),
        ({"exc": RequestsConnectionError}, 2),
        ({"exc": Timeout}, 2),
    ],
)
def test_recovers_from_a_transient_error(
    requests_mock, session, retry_waits, failure, expected_wait
):
    requests_mock.get(ANY, [failure, {"json": {"response": {"data": []}}}])

    assert EIA.fetch_production_mix(ZoneKey("US-CAL-BANC"), session) == []
    assert retry_waits == [expected_wait]


def test_gives_up_after_the_last_attempt(requests_mock, session, retry_waits):
    requests_mock.get(ANY, status_code=503)

    with pytest.raises(ParserException, match="status=503"):
        EIA.fetch_production_mix(ZoneKey("US-CAL-BANC"), session)
    assert requests_mock.call_count == EIA.MAX_ATTEMPTS
    assert retry_waits == [2, 4, 8]


def test_gives_up_at_once_on_a_long_retry_after(requests_mock, session):
    requests_mock.get(ANY, status_code=429, headers={"Retry-After": "52717"})

    with pytest.raises(ParserException, match="retry-after=52717"):
        EIA.fetch_production_mix(ZoneKey("US-CAL-BANC"), session)
    assert requests_mock.call_count == 1


def test_no_data_is_not_an_error(requests_mock, session):
    requests_mock.get(ANY, json={"response": {"data": []}})

    assert EIA.fetch_production_mix(ZoneKey("US-CAL-BANC"), session) == []


def test_raises_when_the_response_is_cut(requests_mock, session):
    row = {"period": "2024-05-01T00", "value": "1"}
    requests_mock.get(ANY, json={"response": {"data": [row] * EIA.MAX_ROWS}})

    with pytest.raises(ParserException, match="cut at 5000 rows"):
        EIA.fetch_consumption(ZoneKey("US-CAL-BANC"), session)


def test_api_key_is_not_in_the_url(requests_mock, session):
    requests_mock.get(ANY, json={"response": {"data": []}})
    EIA.fetch_consumption(ZoneKey("US-CAL-BANC"), session)

    assert requests_mock.last_request.headers["X-Api-Key"] == "token"
    assert "token" not in requests_mock.last_request.url


def test_rate_limiter_spaces_out_calls():
    limiter = EIA.RateLimiter(timedelta(seconds=2))
    with (
        patch("time.sleep") as sleep,
        patch("time.monotonic", return_value=100.0),
    ):
        for _ in range(3):
            limiter.wait()

    assert [call.args[0] for call in sleep.call_args_list] == [0, 2, 4]
