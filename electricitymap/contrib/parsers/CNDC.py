#!/usr/bin/env python3

from datetime import datetime, timedelta
from logging import Logger, getLogger
from statistics import fmean
from zoneinfo import ZoneInfo

from requests import Session

from electricitymap.contrib.config import CONFIG_DIR
from electricitymap.contrib.config.reading import read_zones_config
from electricitymap.contrib.lib.models.event_lists import (
    EventSourceType,
    ProductionBreakdownList,
    ProductionMix,
    TotalProductionList,
)
from electricitymap.contrib.parsers.lib.config import use_proxy
from electricitymap.contrib.parsers.lib.exceptions import ParserException
from electricitymap.contrib.types import ZoneKey

tz_bo = ZoneInfo("America/La_Paz")

ZONES_CONFIG = read_zones_config(config_dir=CONFIG_DIR)
gas_oil_ratio = ZONES_CONFIG["BO"]["capacity"]["gas"][-1]["value"] / (
    ZONES_CONFIG["BO"]["capacity"]["gas"][-1]["value"]
    + ZONES_CONFIG["BO"]["capacity"]["oil"][-1]["value"]
)
DATA_URL = "https://www.cndc.bo/wp-json/cndc/v1/rt/generacion?fecha={0}"
SOURCE = "cndc.bo"
REQUEST_TIMEOUT = 30  # seconds
SERIES = ("PREV", "TOT", "TERMO", "HIDRO", "SOLAR", "EOL", "BAGAZO")
SLOTS_PER_DAY = 96


def get_datetime(query_date: datetime, hour: int) -> datetime:
    return datetime(
        year=query_date.year,
        month=query_date.month,
        day=query_date.day,
        hour=hour,
        tzinfo=tz_bo,
    )


def _check_response(response, context: str = ""):
    """Check HTTP response and raise appropriate ParserException if needed."""
    if response.status_code == 403:
        raise ParserException(
            "CNDC.py",
            f"Access forbidden (403){context}. The server may be blocking requests.",
            "BO",
        )
    elif response.status_code == 429:
        raise ParserException("CNDC.py", f"Rate limit exceeded (429){context}.", "BO")
    elif response.status_code >= 500:
        raise ParserException(
            "CNDC.py",
            f"Server error ({response.status_code}){context}. The CNDC server may be down.",
            "BO",
        )
    elif not response.ok:
        raise ParserException("CNDC.py", f"HTTP {response.status_code}{context}", "BO")


def fetch_data(
    session: Session | None = None,
    target_datetime: datetime | None = None,
    allow_empty: bool = False,
) -> tuple[dict[str, list[float | None]], datetime]:
    """Returns the 96 quarter-hourly values of each series for the target day.
    Slot i is the reading at (i + 1) * 15 minutes after midnight; -1 means no data.
    """
    session = session or Session()
    target_datetime = (target_datetime or datetime.now()).astimezone(tz_bo)
    formatted_dt = target_datetime.strftime("%Y-%m-%d")

    try:
        response = session.get(DATA_URL.format(formatted_dt), timeout=REQUEST_TIMEOUT)
        _check_response(response, " when fetching data")
        series = {item["codigo"]: item["valores"] for item in response.json()}
    except ParserException:
        raise
    except Exception as e:
        raise ParserException(
            "CNDC.py",
            f"Unexpected error: {type(e).__name__}: {e}",
            "BO",
        ) from e

    # The API returns 200 with [] for days without data.
    if not series:
        if allow_empty:
            return series, target_datetime
        raise ParserException("CNDC.py", f"No data for {formatted_dt}", "BO")
    for code in SERIES:
        values = series.get(code)
        if not isinstance(values, list) or len(values) != SLOTS_PER_DAY:
            raise ParserException(
                "CNDC.py",
                f"Series {code} for {formatted_dt} is missing or doesn't have {SLOTS_PER_DAY} values",
                "BO",
            )

    return series, target_datetime


def parse_generation_forecast(
    zone_key: ZoneKey,
    date: datetime,
    raw_data: dict[str, list[float | None]],
    logger: Logger,
) -> TotalProductionList:
    result = TotalProductionList(logger)
    assert date.tzinfo == tz_bo
    for hour in range(24):
        # PREV is hourly and labelled by the end of the hour: the value of hour h
        # first appears at h+1:00, in slot 4h + 3.
        forecast = raw_data["PREV"][4 * hour + 3]
        if forecast is None or forecast < 0:
            continue

        result.append(
            zoneKey=zone_key,
            datetime=get_datetime(query_date=date, hour=hour),
            value=forecast,
            source=SOURCE,
            sourceType=EventSourceType.forecasted,
        )

    return result


def parser_production_breakdown(
    zone_key: ZoneKey,
    date: datetime,
    raw_data: dict[str, list[float | None]],
    logger: Logger,
) -> ProductionBreakdownList:
    result = ProductionBreakdownList(logger)
    assert date.tzinfo == tz_bo
    slots = list(zip(*(raw_data[code] for code in SERIES[1:]), strict=True))
    # Readings are published about 20 minutes late, so a day is final one hour after
    # it ends. Until then an hour needs all 4 readings, so the hour in progress is
    # skipped. On a final day a -1 is permanent, so average the valid readings.
    final = date.date() < (datetime.now(tz_bo) - timedelta(hours=1)).date()
    for hour in range(24):
        # Hour h (h:00 to h+1:00) is the mean of the readings in slots 4h..4h+3.
        valid = [
            slot
            for slot in slots[4 * hour : 4 * hour + 4]
            if all(v is not None and v >= 0 for v in slot)
        ]
        if len(valid) < (2 if final else 4):
            continue
        # fmean sums exactly, so means on a rounding tie round the same way on
        # every Python version; sum() changed its float summation in 3.12.
        total, thermo, hydro, solar, wind, bagasse = (
            round(fmean(values), 3) for values in zip(*valid, strict=True)
        )

        unknown_value = round(total - thermo - hydro - solar - wind - bagasse, 3)
        unknown_value = None if abs(unknown_value) < 0.05 else unknown_value

        result.append(
            zoneKey=zone_key,
            datetime=get_datetime(query_date=date, hour=hour),
            production=ProductionMix(
                hydro=hydro,
                solar=solar,
                wind=wind,
                biomass=bagasse,
                gas=round(thermo * gas_oil_ratio, 3),
                oil=round(thermo * (1 - gas_oil_ratio), 3),
                unknown=unknown_value,
            ),
            source=SOURCE,
        )

    return result


@use_proxy(country_code="BO")
def fetch_production(
    zone_key: ZoneKey = ZoneKey("BO"),
    session: Session | None = None,
    target_datetime: datetime | None = None,
    logger: Logger = getLogger(__name__),
) -> list:
    """Requests the last known production mix (in MW) of a given country."""
    if target_datetime is not None:
        raw_data, query_date = fetch_data(session, target_datetime)
        return parser_production_breakdown(
            zone_key, query_date, raw_data, logger
        ).to_list()

    # Live run: also fetch yesterday, as CA_ON.py does, since its last hour is only
    # complete after midnight. Today may have no data yet right after midnight.
    now = datetime.now(tz_bo)
    production = []
    for day, allow_empty in ((now - timedelta(days=1), False), (now, True)):
        raw_data, query_date = fetch_data(session, day, allow_empty)
        if raw_data:
            production += parser_production_breakdown(
                zone_key, query_date, raw_data, logger
            ).to_list()
    return production


def fetch_generation_forecast(
    zone_key: ZoneKey = ZoneKey("BO"),
    session: Session | None = None,
    target_datetime: datetime | None = None,
    logger: Logger = getLogger(__name__),
) -> list:
    raw_data, query_date = fetch_data(session=session, target_datetime=target_datetime)
    generation_forecast = parse_generation_forecast(
        zone_key, query_date, raw_data, logger
    )
    return generation_forecast.to_list()


if __name__ == "__main__":
    """Main method, never used by the Electricity Map backend, but handy for testing."""
    print(fetch_production())
    print("fetch_production() ->")

    # print("fetch_generation_forecast() ->")
    # print(fetch_generation_forecast())
