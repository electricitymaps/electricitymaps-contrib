#!/usr/bin/env python3
import re
from datetime import datetime
from logging import Logger, getLogger
from typing import Any
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup
from requests import Session

from electricitymap.contrib.config import ZoneKey
from electricitymap.contrib.lib.models.event_lists import TotalConsumptionList
from electricitymap.contrib.parsers.lib.exceptions import ParserException

SUPPLY_AND_DEMAND_URL = (
    "https://nlhydro.com/about-us/our-electricity-system/supply-and-demand/"
)
PARSER = "CA_NL.py"
SOURCE = "nlhydro.com"
ZONE_KEY = ZoneKey("CA-NL")


def fetch_consumption(
    zone_key: ZoneKey = ZONE_KEY,
    session: Session | None = None,
    target_datetime: datetime | None = None,
    logger: Logger = getLogger(__name__),
) -> list[dict[str, Any]]:
    """
    Requests the last known Island Interconnected System demand (in MW) from
    NL Hydro's supply and demand page. Only the latest value is available.

    Scope note: this is the demand of the Island of Newfoundland only. NL
    Hydro states that the figure excludes what is generated to supply
    customers in Labrador and the Maritime Link / Hydro-Québec export
    commitments, so it understates province-wide CA-NL consumption. The
    page publishes no Labrador demand and no generation breakdown by fuel,
    so neither is reported here.
    """
    if target_datetime:
        raise ParserException(PARSER, "Unable to fetch historical data", zone_key)

    if zone_key != ZONE_KEY:
        raise ParserException(PARSER, f"Cannot parse zone '{zone_key}'", zone_key)

    response = (session or Session()).get(SUPPLY_AND_DEMAND_URL)
    if not response.ok:
        raise ParserException(
            PARSER,
            f"Exception when fetching supply and demand page error code: "
            f"{response.status_code}",
            zone_key,
        )
    soup = BeautifulSoup(response.text, "html.parser")

    try:
        block = soup.find(
            string=re.compile(r"^\s*Current Island System Demand\s*$")
        ).find_parent("div")
        demand = float(
            re.search(r"([\d,]+(?:\.\d+)?)\s*MW", block.find("button").string)
            .group(1)
            .replace(",", "")
        )
        timestamp = datetime.strptime(
            block.find("strong").string.strip(), "%m/%d/%Y %I:%M %p"
        ).replace(tzinfo=ZoneInfo("America/St_Johns"))
    except (AttributeError, TypeError, ValueError) as error:
        raise ParserException(
            PARSER, "unable to extract Island System demand", zone_key
        ) from error

    if not 100 <= demand <= 3000:
        raise ParserException(
            PARSER, f"implausible Island System demand: {demand} MW", zone_key
        )

    consumption = TotalConsumptionList(logger)
    consumption.append(
        zoneKey=zone_key,
        datetime=timestamp,
        consumption=demand,
        source=SOURCE,
    )
    return consumption.to_list()


if __name__ == "__main__":
    # Never used by the Electricity Map backend, but handy for testing.
    from pprint import pprint

    print("fetch_consumption() ->")
    pprint(fetch_consumption())
