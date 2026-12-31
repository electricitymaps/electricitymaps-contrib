from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from requests_mock import GET

from electricitymap.contrib.parsers.CA_NL import (
    SUPPLY_AND_DEMAND_URL,
    fetch_consumption,
)
from electricitymap.contrib.parsers.lib.exceptions import ParserException
from electricitymap.contrib.types import ZoneKey

MOCKS = Path(__file__).parent / "mocks" / "CA_NL"


def test_fetch_consumption(requests_mock, session):
    requests_mock.register_uri(
        GET,
        SUPPLY_AND_DEMAND_URL,
        content=MOCKS.joinpath("supply_and_demand.html").read_bytes(),
    )

    result = fetch_consumption(session=session)

    assert len(result) == 1
    # Island System demand only: not Muskrat Falls (510 MW) or
    # Churchill Falls (4936 MW) generation from the same page.
    assert result[0]["consumption"] == 876.0
    assert result[0]["datetime"] == datetime(
        2026, 12, 30, 22, 59, tzinfo=ZoneInfo("America/St_Johns")
    )
    assert result[0]["source"] == "nlhydro.com"
    assert result[0]["zoneKey"] == "CA-NL"


def test_fetch_consumption_raises_on_http_error(requests_mock, session):
    requests_mock.register_uri(GET, SUPPLY_AND_DEMAND_URL, status_code=404, text="")

    with pytest.raises(ParserException, match="404"):
        fetch_consumption(session=session)


def test_fetch_consumption_raises_on_wrong_zone(session):
    with pytest.raises(ParserException, match="Cannot parse zone"):
        fetch_consumption(zone_key=ZoneKey("CA-NS"), session=session)


def test_fetch_consumption_raises_on_historical(session):
    with pytest.raises(ParserException, match="historical"):
        fetch_consumption(
            session=session,
            target_datetime=datetime(2026, 12, 30, tzinfo=ZoneInfo("America/St_Johns")),
        )
