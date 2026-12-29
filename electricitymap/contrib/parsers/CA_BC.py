#!/usr/bin/env python3

import re
from datetime import UTC, datetime, timedelta
from io import BytesIO
from logging import Logger, getLogger
from typing import Any
from urllib.parse import urljoin
from zoneinfo import ZoneInfo

import pandas as pd
from bs4 import BeautifulSoup
from requests import Response, Session

from electricitymap.contrib.config import ZONES_CONFIG
from electricitymap.contrib.lib.models.event_lists import (
    ExchangeList,
    TotalConsumptionList,
)
from electricitymap.contrib.parsers.lib.config import refetch_frequency
from electricitymap.contrib.parsers.lib.exceptions import ParserException
from electricitymap.contrib.types import ZoneKey

# More info:
# https://www.bchydro.com/energy-in-bc/our_system/transmission/transmission-system/actual-flow-data.html

HISTORICAL_LOAD_URL = "https://www.bchydro.com/energy-in-bc/operations/transmission/transmission-system/balancing-authority-load-data/historical-transmission-data.html"
# The folder and the exact file name change between and within years, e.g.
# "BalancingAuthorityLoad2023.xls", "BalancingAuthorityLoad 2025 1.xls" or "BalancingAuthorityLoad 2026.xls".
LOAD_REPORT_PATTERN = re.compile(r"BalancingAuthorityLoad(?: |%20)?(\d{4})[^/]*\.xls")
EXCHANGES_URL = "https://www.bchydro.com/bctc/system_cms/actual_flow/latest_values.txt"
TIMEZONE = ZoneInfo(ZONES_CONFIG.get(ZoneKey("CA-BC"), {}).get("timezone"))
SOURCE = "bchydro.com"
PUBLICATION_DELAY = timedelta(days=31)

EXCHANGE_POSITION_MULTIPLIER = {
    ZoneKey("CA-BC->US-NW-BPAT"): (1, 1),
    ZoneKey("CA-AB->CA-BC"): (2, -1),
}


def _fetch_load_report_urls(session: Session, zone_key: ZoneKey) -> dict[int, str]:
    """Returns the URLs of the yearly load reports, by year."""
    response: Response = session.get(HISTORICAL_LOAD_URL)
    if not response.ok:
        raise ParserException(
            "CA_BC.py",
            f"Could not fetch the list of load reports: {response.status_code}",
            zone_key,
        )
    soup = BeautifulSoup(response.text, "html.parser")
    report_urls = {}
    for link in soup.find_all("a", href=LOAD_REPORT_PATTERN):
        year = int(LOAD_REPORT_PATTERN.search(link["href"]).group(1))
        report_urls[year] = urljoin(HISTORICAL_LOAD_URL, link["href"])
    return report_urls


@refetch_frequency(timedelta(days=1))
def fetch_consumption(
    zone_key: ZoneKey,
    session: Session | None = None,
    target_datetime: datetime | None = None,
    logger: Logger = getLogger(__name__),
):
    r = session or Session()
    consumption_list = TotalConsumptionList(logger)
    if target_datetime is None:
        start_date = datetime.now(tz=TIMEZONE) - PUBLICATION_DELAY - timedelta(days=1)
        end_date = datetime.now(tz=TIMEZONE)
    else:
        if target_datetime.tzinfo is None:
            target_datetime = target_datetime.replace(tzinfo=UTC)
        start_date = target_datetime - timedelta(days=1)
        end_date = target_datetime
    # The reports are split by local year.
    start_date = start_date.astimezone(TIMEZONE)
    end_date = end_date.astimezone(TIMEZONE)

    report_urls = _fetch_load_report_urls(r, zone_key)
    years = range(start_date.year, end_date.year + 1)
    if not any(year in report_urls for year in years):
        raise ParserException(
            "CA_BC.py",
            f"No load report found for {start_date.date()} to {end_date.date()}",
            zone_key,
        )
    # If the range spans multiple years, we need to fetch each year separately.
    for year in years:
        if year not in report_urls:
            # In January the report for the new year is not published yet.
            logger.warning(f"No load report found for year {year}")
            continue
        response: Response = r.get(report_urls[year])
        if not response.ok:
            raise ParserException(
                "CA_BC.py",
                f"Could not fetch load report for year {year}: {response.status_code}",
                zone_key,
            )
        try:
            df = pd.read_excel(BytesIO(response.content), skiprows=3)
        except ValueError as e:
            # Missing files redirect to an HTML error page with a 200 status code.
            raise ParserException(
                "CA_BC.py",
                f"The load report for year {year} is not an Excel file",
                zone_key,
            ) from e
        # The date column is named "Date ?" or "Date " depending on the year.
        df = df.rename(columns={"Date ?": "Date", "Date ": "Date"})
        # HE is the hour ending, from 1 to 24, so we need to subtract 1 to get the start of the hour.
        # When clocks go back the repeated hour is marked as "2*", in some years it is listed before "2".
        # When clocks go forward there is no HE 2 and HE 3 is the hour starting at 01:00.
        hour_ending = df["HE"].astype("str")
        hour = hour_ending.str.rstrip("*").astype("int") - 1
        local_datetime = pd.to_datetime(
            df["Date"] + " " + hour.astype("str"), format="%m/%d/%Y %H"
        ).dt.tz_localize(
            TIMEZONE,
            ambiguous=~hour_ending.str.endswith("*").to_numpy(),
            nonexistent=timedelta(hours=-1),
        )
        # In local time both repeated hours compare as equal and one of them would be dropped as a duplicate.
        df["datetime"] = local_datetime.dt.tz_convert(UTC)
        df = df.set_index("datetime").sort_index()
        selected_times = df[start_date:end_date]
        for row in selected_times.iterrows():
            consumption_list.append(
                zoneKey=zone_key,
                datetime=row[0].to_pydatetime(),
                source=SOURCE,
                consumption=row[1]["Control Area Load"],
            )
    return consumption_list.to_list()


def fetch_exchange(
    zone_key1: str,
    zone_key2: str,
    session: Session | None = None,
    target_datetime: datetime | None = None,
    logger: Logger = getLogger(__name__),
) -> list[dict[str, Any]]:
    """Requests the last known power exchange (in MW) between two countries."""
    if target_datetime:
        raise NotImplementedError("This parser is not yet able to parse past dates")

    r = session or Session()
    response = r.get(EXCHANGES_URL)
    obj = response.text.split("\r\n")[1].replace("\r", "").split(",")

    parsed_datetime = datetime.strptime(obj[0], "%d-%b-%y %H:%M:%S").replace(
        tzinfo=TIMEZONE
    )

    sortedZoneKeys = ZoneKey("->".join(sorted([zone_key1, zone_key2])))
    if sortedZoneKeys not in EXCHANGE_POSITION_MULTIPLIER:
        raise NotImplementedError("This exchange pair is not implemented")
    position, multiplier = EXCHANGE_POSITION_MULTIPLIER[sortedZoneKeys]

    exchanges = ExchangeList(logger)
    exchanges.append(
        sortedZoneKeys,
        parsed_datetime,
        SOURCE,
        float(obj[position]) * multiplier,
    )
    return exchanges.to_list()


if __name__ == "__main__":
    """Main method, never used by the Electricity Map backend, but handy for testing."""
    print("fetch_exchange(CA-AB, CA-BC) ->")
    print(fetch_exchange("CA-AB", "CA-BC"))
    print("fetch_consumption(CA-BC) ->")
    print(
        fetch_consumption(
            ZoneKey("CA-BC"), target_datetime=datetime(2023, 3, 1, 0, 0, 0, 0, TIMEZONE)
        )
    )
