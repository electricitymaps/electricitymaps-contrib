from datetime import datetime

import pytest
from requests_mock import GET
from syrupy.extensions.single_file import SingleFileAmberSnapshotExtension

from electricitymap.contrib.parsers import ES
from electricitymap.contrib.types import ZoneKey

MOCKS_DIR = "electricitymap/contrib/parsers/tests/mocks/ES"

# (zone_key, mock_filename, target_date) — one row per upstream system response.
ZONE_FIXTURES = [
    (ZoneKey("ES"), "demandaGeneracionPeninsula.json", "2024-10-26"),
    (ZoneKey("ES-IB-MA"), "demandaGeneracionBaleares.json", "2024-10-26"),
    (ZoneKey("ES-CN-TE"), "demandaGeneracionCanarias.json", "2024-10-26"),
    (ZoneKey("ES-CN-LZ"), "demandaGeneracionCanariasLanzarote.json", "2026-04-28"),
    (ZoneKey("ES-CE"), "demandaGeneracionPeninsulaCeuta.json", "2026-04-21"),
]


@pytest.fixture(autouse=True)
def mock_response(requests_mock):
    # The upstream payloads are JSONP-wrapped, not strictly valid JSON.
    for zone_key, filename, target_date in ZONE_FIXTURES:
        with open(f"{MOCKS_DIR}/{filename}", "rb") as data:
            requests_mock.register_uri(
                GET,
                ES.get_url(zone_key, target_date),
                content=data.read(),
            )

    with open(f"{MOCKS_DIR}/demandaGeneracionCanariasLaGomera.json", "rb") as data:
        requests_mock.register_uri(
            GET,
            ES.get_url(ZoneKey("ES-CN-IG"), "2026-08-01"),
            content=data.read(),
        )

    with open(f"{MOCKS_DIR}/demandaGeneracionPeninsulaCeutaEnlace.json", "rb") as data:
        requests_mock.register_uri(
            GET,
            ES.get_url(ZoneKey("ES-CE"), "2026-12-03"),
            content=data.read(),
        )


@pytest.mark.parametrize(
    "zone_key,target_date",
    [(z, d) for z, _, d in ZONE_FIXTURES],
    ids=[z for z, _, _ in ZONE_FIXTURES],
)
def test_fetch_consumption(requests_mock, session, snapshot, zone_key, target_date):
    assert snapshot(
        extension_class=SingleFileAmberSnapshotExtension
    ) == ES.fetch_consumption(zone_key, session, datetime.fromisoformat(target_date))


@pytest.mark.parametrize(
    "zone_key,target_date",
    [(z, d) for z, _, d in ZONE_FIXTURES],
    ids=[z for z, _, _ in ZONE_FIXTURES],
)
def test_fetch_production(requests_mock, session, snapshot, zone_key, target_date):
    assert snapshot(
        extension_class=SingleFileAmberSnapshotExtension
    ) == ES.fetch_production(zone_key, session, datetime.fromisoformat(target_date))


@pytest.mark.parametrize(
    "zone_key1,zone_key2,target_date",
    [
        (ZoneKey("ES"), ZoneKey("PT"), "2024-10-26"),
        (ZoneKey("ES-IB-IZ"), ZoneKey("ES-IB-MA"), "2024-10-26"),
        (ZoneKey("ES-CN-FV"), ZoneKey("ES-CN-LZ"), "2026-04-28"),
        (ZoneKey("ES-CN-IG"), ZoneKey("ES-CN-TE"), "2026-08-01"),
        (ZoneKey("ES"), ZoneKey("ES-CE"), "2026-12-03"),
    ],
    ids=[
        "ES->PT",
        "ES-IB-IZ->ES-IB-MA",
        "ES-CN-FV->ES-CN-LZ",
        "ES-CN-IG->ES-CN-TE",
        "ES->ES-CE",
    ],
)
def test_fetch_exchange(
    requests_mock, session, snapshot, zone_key1, zone_key2, target_date
):
    assert snapshot(
        extension_class=SingleFileAmberSnapshotExtension
    ) == ES.fetch_exchange(
        zone_key1, zone_key2, session, datetime.fromisoformat(target_date)
    )
