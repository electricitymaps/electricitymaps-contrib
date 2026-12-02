#!/usr/bin/env python3

from datetime import date, datetime, timedelta
from logging import Logger, getLogger
from typing import Any
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup, Tag
from requests import Response, Session

from electricitymap.contrib.lib.models.event_lists import (
    ExchangeList,
    ProductionBreakdownList,
)
from electricitymap.contrib.lib.models.events import ProductionMix
from electricitymap.contrib.parsers.lib.config import refetch_frequency
from electricitymap.contrib.parsers.lib.exceptions import ParserException
from electricitymap.contrib.types import ZoneKey

# Power Grid Company of Bangladesh: erp.powergrid.gov.bd
# Has table (also historical) of production and imports.
# This table gets updated batch-wise every few hours, so most of the time, the delay will be >2h.

TIMEZONE = ZoneInfo("Asia/Dhaka")
LATEST_URL = "https://erp.powergrid.gov.bd/w/generations/view_generations"
HISTORICAL_URL = f"{LATEST_URL}?search="  # DD-MM-YYYY
SOURCE = "erp.powergrid.gov.bd"
TABLE_HEADERS = [
    "Date",
    "Time",
    "Generation(MW)",  # Total supply, including imports
    "Gas",
    "Liquid Fuel",
    "Coal",
    "Hydro",
    "Solar",
    "Wind",
    "Nuclear",
    "India",  # Visual grouping of India imports
    "Nepal",  # Import
    "Remarks",
    "Bheramara HVDC",  # Import
    "Tripura",  # Import
    "Adani",  # Import
]
PARSER = "ERP_PGCB.py"
# Import columns per neighbouring zone.
EXCHANGE_IMPORT_COLUMNS: dict[str, tuple[str, ...]] = {
    "IN-NE": ("bd_import_tripura",),
    "IN-EA": ("bd_import_bheramara", "bd_import_adani"),  # Adani: Jharkhand plant
    "NP": ("bd_import_nepal",),
}
IMPORT_COLUMNS = [
    column for columns in EXCHANGE_IMPORT_COLUMNS.values() for column in columns
]
# First row in which these import columns are filled. Before that they're empty
# because the import wasn't reported separately: Adani was counted in the Coal
# column, and there were no Nepal imports yet. After it, an empty cell is
# missing data.
IMPORT_COLUMN_START = {
    "bd_import_adani": datetime(2024, 8, 28, tzinfo=TIMEZONE),
    "bd_import_nepal": datetime(2024, 11, 14, 18, tzinfo=TIMEZONE),
}


def table_entry_to_float(entry: str):
    """
    Helper function to handle empty cells in table.
    """
    if entry == "":
        return None
    try:
        return float(entry)
    except ValueError as e:
        raise ParserException(
            parser=PARSER,
            message=(f'Failed to parse entry: "{entry}" to float in table.'),
        ) from e


def parse_table_body(table_body: Tag) -> list[dict]:
    """
    Parse the table body returned by the URL.
    Returns a list of rows represented by dicts.
    """

    rows = table_body.find_all("tr")
    row_data = []

    for row in rows:
        row_items = row.find_all("td")
        row_items = [item.text.strip() for item in row_items]

        # date and time in [0]; [1] are DD-MM-YYYY; HH:MM:SS
        parsed_day = datetime.strptime(row_items[0], "%d-%m-%Y")
        hour, minute, second = (int(part) for part in row_items[1].split(":"))
        # The time label is backwards looking: the 01:00 row covers 00:00-01:00,
        # and the 00:00 row is the last hour of the previous day.
        row_datetime = parsed_day.replace(tzinfo=TIMEZONE) + timedelta(
            hours=hour - 1, minutes=minute, seconds=second
        )

        row_data.append(
            {
                "time": row_datetime,
                "total_generation": table_entry_to_float(row_items[2]),  # MW
                "gas": table_entry_to_float(row_items[3]),
                "oil": table_entry_to_float(row_items[4]),
                "coal": table_entry_to_float(row_items[5]),
                "hydro": table_entry_to_float(row_items[6]),
                "solar": table_entry_to_float(row_items[7]),
                "wind": table_entry_to_float(row_items[8]),
                "nuclear": table_entry_to_float(row_items[9]),
                "bd_import_bheramara": table_entry_to_float(row_items[10]),
                "bd_import_tripura": table_entry_to_float(row_items[11]),
                "bd_import_adani": table_entry_to_float(row_items[12]),
                "bd_import_nepal": table_entry_to_float(row_items[13]),
            }
        )

    return row_data


def verify_table_header(table_header: Tag):
    """
    Validate the table headers, that it looks like expected.
    Don't parse if the table has changed.
    """
    header_items = table_header.find_all("th")
    header_items = [item.text.strip() for item in header_items]

    if header_items != TABLE_HEADERS:
        raise ParserException(
            parser=PARSER,
            message=(
                f"Table headers mismatch with expected ones.\n"
                f"Expected: {TABLE_HEADERS}\n"
                f"Parsed: {header_items}"
            ),
        )


def query(
    session: Session, target_datetime: datetime | None, logger: Logger
) -> list[dict[str, Any]]:
    """
    Query the table and read it into list.
    """

    if target_datetime is not None and target_datetime.date() < date(2015, 5, 1):
        raise ParserException(
            parser=PARSER,
            message="Data before 2015-05-01 is not reliable and will not be parsed.",
            zone_key="BD",
        )

    # build URL to call
    if target_datetime is None:
        target_url = LATEST_URL
    else:
        # Convert timezone of target_datetime, and build URL from day
        target_datetime_bd = target_datetime.astimezone(TIMEZONE)
        target_dt_str = target_datetime_bd.strftime("%d-%m-%Y")
        target_url = HISTORICAL_URL + target_dt_str

    target_response: Response = session.get(target_url, verify=False)
    # SSL verification is disabled because the server doesn't send the
    # intermediate certificate, so the chain can't be verified.

    if not target_response.ok:
        raise ParserException(
            parser=PARSER,
            message=f"Data request did not succeed: {target_response.status_code}",
        )

    response_soup = BeautifulSoup(target_response.text, "html.parser")

    # Find the table, there is only one, and verify its headers.
    table = response_soup.find("table")
    if table is None:
        raise ParserException(
            parser=PARSER,
            message="Could not find table in returned HTML.",
        )

    table_head = table.find("thead")
    if table_head is None:
        raise ParserException(
            parser=PARSER,
            message=("Could not find table header in returned HTML."),
        )
    verify_table_header(table_head)

    # Table valid as we expect, parse the rows.
    table_body = table.find("tbody")
    if table_body is None:
        raise ParserException(
            parser=PARSER,
            message=("Could not find table body in returned HTML."),
        )
    row_data = parse_table_body(table_body)

    return row_data


def reported_imports(row: dict[str, Any], columns: tuple[str, ...] | list[str]):
    """
    The row's values for the import columns that existed at the row's time.
    A value is None if the cell is empty, i.e. the data is missing.
    """
    return [
        row[column]
        for column in columns
        if column not in IMPORT_COLUMN_START
        or row["time"] >= IMPORT_COLUMN_START[column]
    ]


def domestic_generation_mw(row: dict[str, Any]) -> float | None:
    """
    The table's total generation includes all imports, so subtract them to get
    the generation within Bangladesh. None if the total or an import is missing.
    """
    imports = reported_imports(row, IMPORT_COLUMNS)
    if row["total_generation"] is None or None in imports:
        return None
    return row["total_generation"] - sum(imports)


@refetch_frequency(timedelta(days=1))
def fetch_production(
    zone_key: ZoneKey = ZoneKey("BD"),
    session: Session | None = None,
    target_datetime: datetime | None = None,
    logger: Logger = getLogger(__name__),
) -> list[dict[str, Any]]:
    session = session or Session()

    row_data = query(session, target_datetime, logger)
    production_data_list = ProductionBreakdownList(logger)
    for row in row_data:
        # Create data with empty production
        production = ProductionMix()

        # And add sources if they are present in the table z
        known_sources_sum_mw = 0.0
        for source_type in ["coal", "gas", "hydro", "nuclear", "oil", "solar", "wind"]:
            if row[source_type] is not None:
                # also accumulate the sources to infer 'unknown'
                known_sources_sum_mw += row[source_type]
                production.add_value(source_type, row[source_type])

        # infer 'unknown' as the part of the domestic generation not covered
        # by the reported sources
        domestic_mw = domestic_generation_mw(row)
        if domestic_mw is not None:
            production.add_value(
                "unknown",
                domestic_mw - known_sources_sum_mw,
                correct_negative_with_zero=True,
            )

        production_data_list.append(
            zoneKey=zone_key,
            datetime=row["time"],
            production=production,
            source=SOURCE,
        )

    return production_data_list.to_list()


@refetch_frequency(timedelta(days=1))
def fetch_exchange(
    zone_key1: ZoneKey,
    zone_key2: ZoneKey,
    session: Session | None = None,
    target_datetime: datetime | None = None,
    logger: Logger = getLogger(__name__),
) -> list[dict[str, Any]]:
    session = session or Session()

    sortedZoneKeys = ZoneKey("->".join(sorted([zone_key1, zone_key2])))
    import_columns = EXCHANGE_IMPORT_COLUMNS.get(zone_key2)
    if import_columns is None:
        raise ParserException(
            parser=PARSER,
            message=f"Exchange pair {sortedZoneKeys} is not implemented.",
        )

    row_data = query(session, target_datetime, logger)

    exchange_list = ExchangeList(logger)
    for row in row_data:
        imports = reported_imports(row, import_columns)
        if not imports or None in imports:
            continue  # not reported yet, or missing data

        exchange_list.append(
            zoneKey=sortedZoneKeys,
            datetime=row["time"],
            netFlow=-sum(imports),  # BD only imports
            source=SOURCE,
        )

    return exchange_list.to_list()


if __name__ == "__main__":
    print("fetch_production() ->")
    print(fetch_production())
    print("fetch_exchange('BD', 'IN-NE') ->")
    print(fetch_exchange(ZoneKey("BD"), ZoneKey("IN-NE")))
    print("fetch_exchange('BD', 'IN-EA') ->")
    print(fetch_exchange(ZoneKey("BD"), ZoneKey("IN-EA")))
