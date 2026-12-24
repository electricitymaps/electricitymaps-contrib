#!/usr/bin/env python3

import json
from logging import getLogger
from unittest.mock import patch

import pytest
from freezegun import freeze_time

from electricitymap.contrib.parsers import ajenti
from electricitymap.contrib.parsers.lib.exceptions import ParserException
from electricitymap.contrib.types import ZoneKey


def test_parsing_payload():
    filename = "electricitymap/contrib/parsers/tests/mocks/AU/AU_TAS_KI_payload1.json"
    with open(filename) as f:
        fake_data = json.load(f)
    with patch("electricitymap.contrib.parsers.ajenti.SignalR.get_value") as f:
        f.return_value = fake_data
        data = ajenti.fetch_production()[0]

    assert data["production"] is not None
    assert data["production"]["wind"] == 1.024
    assert data["production"]["solar"] == 0

    assert data["production"]["oil"] == 0.779
    assert data["production"]["biomass"] == 0

    assert data["storage"]["battery"] == 0.149


def _biodiesel_payload(**technologies):
    return {
        "technologies": [
            {"id": tech, "unit": "kW", "value": value}
            for tech, value in technologies.items()
        ],
        "biodiesel": {"percent": 20},
    }


def test_biodiesel_share_is_split_from_oil():
    parsed = ajenti.parse_payload(getLogger(__name__), _biodiesel_payload(diesel=1000))
    assert parsed["biomass"] == pytest.approx(0.2)
    assert parsed["oil"] == pytest.approx(0.8)


def test_biodiesel_split_allows_zero_oil():
    parsed = ajenti.parse_payload(getLogger(__name__), _biodiesel_payload(diesel=0))
    assert parsed["biomass"] == 0
    assert parsed["oil"] == 0


def test_biodiesel_split_raises_when_biomass_is_already_reported():
    with pytest.raises(ParserException):
        ajenti.parse_payload(
            getLogger(__name__), _biodiesel_payload(diesel=1000, biomass=500)
        )


@freeze_time("2024-01-01 12:00:00")
def test_snapshot_fetch_production(snapshot):
    filename = "electricitymap/contrib/parsers/tests/mocks/AU/AU_TAS_KI_payload1.json"
    with open(filename) as f:
        fake_data = json.load(f)
    with patch("electricitymap.contrib.parsers.ajenti.SignalR.get_value") as f:
        f.return_value = fake_data
        assert snapshot == ajenti.fetch_production(ZoneKey("AU-TAS-KI"))


# This test will fetch the payload from the webservice
# def test_parsing_payload_real():
#     data = AU_TAS_KI.fetch_production()
#
#     assert data['production'] is not None
#     assert data['production']['wind'] is not None
#     assert data['production']['solar'] is not None
