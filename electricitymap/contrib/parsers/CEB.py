#!/usr/bin/env python3

"""Quarter-hourly data parser for Sri Lanka
Fetches data for a local calendar day in 15-minute increments
Data is from the backend for the load curve graph on https://edlcare.edl.lk/gensum/details
"""

from datetime import datetime, timedelta
from logging import Logger, getLogger
from zoneinfo import ZoneInfo

# The request library is used to fetch content through HTTP
from requests import Session

from electricitymap.contrib.lib.models.event_lists import ProductionBreakdownList
from electricitymap.contrib.lib.models.events import ProductionMix, StorageMix
from electricitymap.contrib.parsers.lib.config import refetch_frequency
from electricitymap.contrib.parsers.lib.exceptions import ParserException
from electricitymap.contrib.parsers.lib.utils import to_utc
from electricitymap.contrib.types import ZoneKey

TIMEZONE = ZoneInfo("Asia/Colombo")
GENERATION_BREAKDOWN_URL = "https://edlcare.edl.lk/api/gensum/load-curve"
SOURCE_NAME = "edl.lk"

PRODUCTION_MAPPING = {
    "SPP Biomass": "biomass",
    "Coal": "coal",
    "Thermal-Oil": "oil",
    "SPP Minihydro": "hydro",
    "Major Hydro": "hydro",
    "Solar": "solar",
    "Wind": "wind",
}


@refetch_frequency(timedelta(hours=24))
def fetch_production(
    zone_key: ZoneKey = ZoneKey("LK"),
    session: Session | None = None,
    target_datetime: datetime | None = None,
    logger: Logger = getLogger(__name__),
):
    """Request Sri Lanka's quarter-hourly production mix (in MW) for the local date."""
    if session is None:
        session = Session()

    local_date = to_utc(target_datetime).astimezone(TIMEZONE).date()
    params = {"date": local_date.isoformat()}

    response = session.get(GENERATION_BREAKDOWN_URL, params=params)

    if not response.ok:
        raise ParserException(
            "CEB.py",
            f"Failed to fetch production data. Response Code: {response.status_code}\nError:\n{response.text}",
            zone_key,
        )

    source_data = response.json()

    production_data = ProductionBreakdownList(logger)

    for quarter_hourly_source_data in source_data:
        production = ProductionMix()
        storage = StorageMix()

        for generation_type, outputInMW in quarter_hourly_source_data.items():
            if generation_type == "DateTime":
                continue
            elif generation_type == "BESS":
                # The source reports discharge as positive, we use positive for charging
                storage.add_value("battery", -outputInMW)
            elif generation_type in PRODUCTION_MAPPING:
                production.add_value(PRODUCTION_MAPPING[generation_type], outputInMW)
            else:
                logger.warning(
                    f"Unknown generation type {generation_type}",
                    extra={"zone_key": zone_key},
                )

        production_data.append(
            zoneKey=zone_key,
            datetime=datetime.fromisoformat(
                quarter_hourly_source_data["DateTime"]
            ).replace(tzinfo=TIMEZONE),
            production=production,
            storage=storage,
            source=SOURCE_NAME,
        )

    return production_data.to_list()


if __name__ == "__main__":
    """Main method, never used by the Electricity Map backend, but handy for testing."""

    print("fetch_production() ->")
    print(fetch_production())
