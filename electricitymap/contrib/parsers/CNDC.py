#!/usr/bin/env python3

import json
from datetime import datetime, timedelta
from logging import Logger, getLogger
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
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36"
REQUEST_TIMEOUT = 30
REQUIRED_PRODUCTION_KEYS = ("TOT", "TERMO", "HIDRO", "SOLAR", "EOL", "BAGAZO")


def _check_response(response, context: str = ""):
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
    session: Session | None = None, target_datetime: datetime | None = None
) -> tuple[dict[str, list[float | None]], datetime]:
    session = session or Session()
    target_datetime = (target_datetime or datetime.now()).astimezone(tz_bo)
    formatted_dt = target_datetime.strftime("%Y-%m-%d")

    headers = {
        "User-Agent": USER_AGENT,
        "Accept": "application/json",
    }

    try:
        data_response = session.get(
            DATA_URL.format(formatted_dt), headers=headers, timeout=REQUEST_TIMEOUT
        )
        _check_response(data_response, " when fetching data")

        try:
            payload = data_response.json()
            if not isinstance(payload, list):
                raise TypeError(f"Expected list, got {type(payload).__name__}")
            series: dict[str, list[float | None]] = {}
            for item in payload:
                valores = item["valores"]
                if not isinstance(valores, list):
                    raise TypeError(
                        f"Expected list for valores, got {type(valores).__name__}"
                    )
                series[item["codigo"]] = valores
        except (json.JSONDecodeError, KeyError, TypeError) as e:
            raise ParserException(
                "CNDC.py",
                f"Failed to parse JSON response. API format may have changed: {e}",
                "BO",
            ) from e

        return series, target_datetime

    except ParserException:
        raise
    except Exception as e:
        raise ParserException(
            "CNDC.py",
            f"Unexpected error: {type(e).__name__}: {e}",
            "BO",
        ) from e


def parse_generation_forecast(
    zone_key: ZoneKey,
    date: datetime,
    raw_data: dict[str, list[float | None]],
    logger: Logger,
) -> TotalProductionList:
    result = TotalProductionList(logger)
    assert date.tzinfo == tz_bo
    day_start = datetime(year=date.year, month=date.month, day=date.day, tzinfo=tz_bo)
    for idx, forecast in enumerate(raw_data.get("PREV", [])):
        if forecast is None or forecast < 0:
            continue

        result.append(
            zoneKey=zone_key,
            datetime=day_start + timedelta(minutes=15 * idx),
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
    if not all(key in raw_data for key in REQUIRED_PRODUCTION_KEYS):
        return result

    day_start = datetime(year=date.year, month=date.month, day=date.day, tzinfo=tz_bo)
    rows = zip(*(raw_data[key] for key in REQUIRED_PRODUCTION_KEYS), strict=False)
    for idx, values in enumerate(rows):
        if any(v is None or v < 0 for v in values):
            continue

        total, thermo, hydro, solar, wind, bagasse = values
        unknown_value = round(total - thermo - hydro - solar - wind - bagasse, 3)
        unknown_value = None if abs(unknown_value) < 0.05 else unknown_value

        result.append(
            zoneKey=zone_key,
            datetime=day_start + timedelta(minutes=15 * idx),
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
    production = ProductionBreakdownList(logger)
    raw_data, query_date = fetch_data(session=session, target_datetime=target_datetime)
    production = parser_production_breakdown(zone_key, query_date, raw_data, logger)

    return production.to_list()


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
