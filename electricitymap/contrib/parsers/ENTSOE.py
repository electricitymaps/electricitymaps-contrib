#!/usr/bin/env python3

"""
Parser that uses the ENTSOE API to return the following data types.

Consumption
Production
Exchanges
Exchange Forecast
Day-ahead Price
Generation Forecast
Consumption Forecast

Link to the API documentation:
https://documenter.getpostman.com/view/7009892/2s93JtP3F6
"""

from collections.abc import Generator, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from functools import cache, lru_cache
from itertools import chain, groupby, pairwise
from logging import Logger, getLogger
from operator import attrgetter, itemgetter
from re import fullmatch
from typing import Any, Literal, NamedTuple
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup, SoupStrainer
from requests import Response, Session

from electricitymap.contrib.config import ZoneKey
from electricitymap.contrib.lib.models.event_lists import (
    DayAheadPriceList,
    ExchangeList,
    ForecastTransferCapacityList,
    PriceList,
    ProductionBreakdownList,
    TotalConsumptionList,
    TotalProductionList,
)
from electricitymap.contrib.lib.models.events import (
    EventSourceType,
    ProductionMix,
    ScheduledExchange,
    StorageMix,
)
from electricitymap.contrib.parsers.lib.config import (
    ProductionModes,
    StorageModes,
    refetch_frequency,
)
from electricitymap.contrib.parsers.lib.exceptions import ParserException
from electricitymap.contrib.parsers.lib.utils import get_token, to_utc
from electricitymap.contrib.types import DayAheadAuction, MarketAgreementType

SOURCE = "entsoe.eu"

ENTSOE_URL = "https://entsoe-proxy-jfnx5klx2a-ew.a.run.app"

DEFAULT_LOOKBACK_HOURS_REALTIME = timedelta(hours=72)
DEFAULT_TARGET_HOURS_REALTIME = (-DEFAULT_LOOKBACK_HOURS_REALTIME, timedelta(hours=0))
DEFAULT_TARGET_HOURS_FORECAST = (-timedelta(hours=24), timedelta(hours=48))
EXCHANGE_CAPACITY_TARGET_DAYS_FORECAST_DAY_AHEAD = (
    -timedelta(days=2),
    timedelta(days=7),
)
EXCHANGE_CAPACITY_TARGET_DAYS_FORECAST_WEEK_AND_MONTH_AHEAD = (
    -timedelta(days=7),
    timedelta(days=30),
)

# SoupStrainer instances for efficient XML parsing
# Only parse the elements we care about in each context
STRAINER_TIMESERIES = SoupStrainer("timeseries")
STRAINER_TEXT = SoupStrainer("text")


class EntsoeTypeEnum(StrEnum):
    DAY_AHEAD = "A01"
    WEEK_AHEAD = "A02"
    MONTH_AHEAD = "A03"
    YEAR_AHEAD = "A04"
    TOTAL = "A05"
    INTRADAY = "A40"
    CURRENT = "A18"


class EntsoeDocumentTypeEnum(StrEnum):
    ESTIMATED_NET_TRANSFER_CAPACITY = "A61"


ENTSOE_PARAMETER_DESC = {
    "B01": "Biomass",
    "B02": "Fossil Brown coal/Lignite",
    "B03": "Fossil Coal-derived gas",
    "B04": "Fossil Gas",
    "B05": "Fossil Hard coal",
    "B06": "Fossil Oil",
    "B07": "Fossil Oil shale",
    "B08": "Fossil Peat",
    "B09": "Geothermal",
    "B10": "Hydro Pumped Storage",
    "B11": "Hydro Run-of-river and poundage",
    "B12": "Hydro Water Reservoir",
    "B13": "Marine",
    "B14": "Nuclear",
    "B15": "Other renewable",
    "B16": "Solar",
    "B17": "Waste",
    "B18": "Wind Offshore",
    "B19": "Wind Onshore",
    "B20": "Other",
    "B25": "Energy Storage",
}
ENTSOE_PARAMETER_BY_DESC = {v: k for k, v in ENTSOE_PARAMETER_DESC.items()}
ENTSOE_PARAMETER_GROUPS = {
    "production": {
        ProductionModes.BIOMASS: ["B01", "B17"],
        ProductionModes.COAL: ["B02", "B05", "B07", "B08"],
        ProductionModes.GAS: ["B03", "B04"],
        ProductionModes.GEOTHERMAL: ["B09"],
        ProductionModes.HYDRO: ["B11", "B12"],
        ProductionModes.NUCLEAR: ["B14"],
        ProductionModes.OIL: ["B06"],
        ProductionModes.SOLAR: ["B16"],
        ProductionModes.WIND: ["B18", "B19"],
        ProductionModes.UNKNOWN: ["B20", "B13", "B15"],
    },
    "storage": {StorageModes.HYDRO: ["B10"], StorageModes.BATTERY: ["B25"]},
}
# ENTSOE production type codes mapped to their Electricity Maps production type.
ENTSOE_PARAMETER_BY_GROUP = {
    ENTSOE_key: data_type
    for key in ["production", "storage"]
    for data_type, groups in ENTSOE_PARAMETER_GROUPS[key].items()
    for ENTSOE_key in groups
}

# Get all the individual storage parameters in one list
ENTSOE_STORAGE_PARAMETERS = list(
    chain.from_iterable(ENTSOE_PARAMETER_GROUPS["storage"].values())
)
# TODO: A longer term fix would be to fix the quality validation rather than inventing a fake
# zero. Clean up once the quality validation can handle solar missing at night.
# Production types that ENTSO-E leaves out instead of reporting a value close to
# zero: solar at night, and DK2 hard coal while the plant is offline. A datapoint
# missing one of them is kept instead of being discarded.
# Solar is reported as 0, as the quality validation expects a solar value for DK.
ENTSOE_OMITTED_ZERO_TYPES: dict[ZoneKey, frozenset[str]] = {
    ZoneKey("DK-DK1"): frozenset({"B16"}),
    ZoneKey("DK-DK2"): frozenset({"B16"}),
}
# Coal is left null rather than set to 0, B05 being DK2's only coal type.
ENTSOE_OMITTED_NULL_TYPES: dict[ZoneKey, frozenset[str]] = {
    ZoneKey("DK-DK2"): frozenset({"B05"}),
}
# Above this value, a missing type is considered not published yet rather than zero.
OMITTED_ZERO_THRESHOLD_MW = 5

# Define all ENTSOE zone_key <-> domain mapping
# see https://transparency.entsoe.eu/content/static_content/Static%20content/web%20api/Guide.html
ENTSOE_DOMAIN_MAPPINGS: dict[str, str] = {
    "AL": "10YAL-KESH-----5",
    "AM": "10Y1001A1001B004",
    "AT": "10YAT-APG------L",
    "AZ": "10Y1001A1001B05V",
    "BA": "10YBA-JPCC-----D",
    "BE": "10YBE----------2",
    "BG": "10YCA-BULGARIA-R",
    "BY": "10Y1001A1001A51S",
    "CH": "10YCH-SWISSGRIDZ",
    "CY": "10YCY-1001A0003J",
    "CZ": "10YCZ-CEPS-----N",
    "DE": "10Y1001A1001A83F",
    "DE-LU": "10Y1001A1001A82H",
    "DK": "10Y1001A1001A65H",
    "DK-DK1": "10YDK-1--------W",
    "DK-DK2": "10YDK-2--------M",
    "EE": "10Y1001A1001A39I",
    "ES": "10YES-REE------0",
    "FI": "10YFI-1--------U",
    "FR": "10YFR-RTE------C",
    "GB": "10YGB----------A",
    "GB-NIR": "10Y1001A1001A016",
    "GE": "10Y1001A1001B012",
    "GR": "10YGR-HTSO-----Y",
    "HR": "10YHR-HEP------M",
    "HU": "10YHU-MAVIR----U",
    "IE": "10YIE-1001A00010",
    "IE-SEM": "10Y1001A1001A59C",
    "IS": "10Y1001A1001A958",
    "IT": "10YIT-GRTN-----B",
    "IT-BR": "10Y1001A1001A699",
    "IT-CA": "10Y1001C--00096J",
    "IT-CNO": "10Y1001A1001A70O",
    "IT-CSO": "10Y1001A1001A71M",
    "IT-FO": "10Y1001A1001A72K",
    "IT-NO": "10Y1001A1001A73I",
    "IT-PR": "10Y1001A1001A76C",
    "IT-RO": "10Y1001A1001A77A",
    "IT-SACOAC": "10Y1001A1001A885",
    "IT-SACODC": "10Y1001A1001A893",
    "IT-SAR": "10Y1001A1001A74G",
    "IT-SIC": "10Y1001A1001A75E",
    "IT-SO": "10Y1001A1001A788",
    "LT": "10YLT-1001A0008Q",
    "LU": "10YLU-CEGEDEL-NQ",
    "LV": "10YLV-1001A00074",
    "MD": "10Y1001A1001A990",
    "ME": "10YCS-CG-TSO---S",
    "MK": "10YMK-MEPSO----8",
    "MT": "10Y1001A1001A93C",
    "NL": "10YNL----------L",
    "NO": "10YNO-0--------C",
    "NO-NO1": "10YNO-1--------2",
    "NO-NO2": "10YNO-2--------T",
    "NO-NO3": "10YNO-3--------J",
    "NO-NO4": "10YNO-4--------9",
    "NO-NO5": "10Y1001A1001A48H",
    "PL": "10YPL-AREA-----S",
    "PT": "10YPT-REN------W",
    "RO": "10YRO-TEL------P",
    "RS": "10YCS-SERBIATSOV",
    "RU": "10Y1001A1001A49F",
    "RU-KGD": "10Y1001A1001A50U",
    "SE": "10YSE-1--------K",
    "SE-SE1": "10Y1001A1001A44P",
    "SE-SE2": "10Y1001A1001A45N",
    "SE-SE3": "10Y1001A1001A46L",
    "SE-SE4": "10Y1001A1001A47J",
    "SI": "10YSI-ELES-----O",
    "SK": "10YSK-SEPS-----K",
    "TR": "10YTR-TEIAS----W",
    "UA": "10YUA-WEPS-----0",
    "UA-IPS": "10Y1001C--000182",
    "XK": "10Y1001C--00100H",
}

# Some exchanges require specific domains
ENTSOE_EXCHANGE_DOMAIN_OVERRIDE: dict[str, list[str]] = {
    "AT->IT-NO": [ENTSOE_DOMAIN_MAPPINGS["AT"], ENTSOE_DOMAIN_MAPPINGS["IT"]],
    "BY->UA": [ENTSOE_DOMAIN_MAPPINGS["BY"], ENTSOE_DOMAIN_MAPPINGS["UA-IPS"]],
    "CH->DE": [ENTSOE_DOMAIN_MAPPINGS["CH"], ENTSOE_DOMAIN_MAPPINGS["DE-LU"]],
    "DE->DK-DK1": [ENTSOE_DOMAIN_MAPPINGS["DE-LU"], ENTSOE_DOMAIN_MAPPINGS["DK-DK1"]],
    "DE->DK-DK2": [ENTSOE_DOMAIN_MAPPINGS["DE-LU"], ENTSOE_DOMAIN_MAPPINGS["DK-DK2"]],
    "DE->NO-NO2": [ENTSOE_DOMAIN_MAPPINGS["DE-LU"], ENTSOE_DOMAIN_MAPPINGS["NO-NO2"]],
    "DE->SE-SE4": [ENTSOE_DOMAIN_MAPPINGS["DE"], ENTSOE_DOMAIN_MAPPINGS["SE"]],
    "DE->NL": [ENTSOE_DOMAIN_MAPPINGS["DE-LU"], ENTSOE_DOMAIN_MAPPINGS["NL"]],
    "EE->RU-1": [ENTSOE_DOMAIN_MAPPINGS["EE"], ENTSOE_DOMAIN_MAPPINGS["RU"]],
    "FI->RU-1": [ENTSOE_DOMAIN_MAPPINGS["FI"], ENTSOE_DOMAIN_MAPPINGS["RU"]],
    "FR-COR->IT-CNO": [
        ENTSOE_DOMAIN_MAPPINGS["IT-SACODC"],
        ENTSOE_DOMAIN_MAPPINGS["IT-CNO"],
    ],
    "GE->RU-1": [ENTSOE_DOMAIN_MAPPINGS["GE"], ENTSOE_DOMAIN_MAPPINGS["RU"]],
    "GR->IT-SO": [ENTSOE_DOMAIN_MAPPINGS["GR"], ENTSOE_DOMAIN_MAPPINGS["IT-SO"]],
    "HU->UA": [ENTSOE_DOMAIN_MAPPINGS["HU"], ENTSOE_DOMAIN_MAPPINGS["UA-IPS"]],
    "IT-CSO->ME": [ENTSOE_DOMAIN_MAPPINGS["IT"], ENTSOE_DOMAIN_MAPPINGS["ME"]],
    "LV->RU-1": [ENTSOE_DOMAIN_MAPPINGS["LV"], ENTSOE_DOMAIN_MAPPINGS["RU"]],
    "MD->UA": [ENTSOE_DOMAIN_MAPPINGS["MD"], ENTSOE_DOMAIN_MAPPINGS["UA-IPS"]],
    "PL->UA": [ENTSOE_DOMAIN_MAPPINGS["PL"], ENTSOE_DOMAIN_MAPPINGS["UA-IPS"]],
    "RO->UA": [ENTSOE_DOMAIN_MAPPINGS["RO"], ENTSOE_DOMAIN_MAPPINGS["UA-IPS"]],
    "RU-1->UA": [ENTSOE_DOMAIN_MAPPINGS["RU"], ENTSOE_DOMAIN_MAPPINGS["UA-IPS"]],
    "SK->UA": [ENTSOE_DOMAIN_MAPPINGS["SK"], ENTSOE_DOMAIN_MAPPINGS["UA-IPS"]],
}


class ExchangeDomainPeriod(NamedTuple):
    """ENTSO-E domain pair of a border, valid from `start` (inclusive) to `end`
    (exclusive). `None` leaves that side open."""

    start: datetime | None
    end: datetime | None
    domain_pair: list[str]


# On 2021-01-01 Calabria became a bidding zone, replacing the Rossano virtual zone
# as Sicily's mainland border. Until then Calabria was part of IT-SO.
IT_CALABRIA_BIDDING_ZONE_START = datetime(2021, 1, 1, tzinfo=ZoneInfo("Europe/Rome"))

# Borders whose ENTSO-E domains only apply over part of history. Outside every
# period the border did not exist and has no data.
# TODO: Remove this once zone and exchange configs can declare their own lifespans.
ENTSOE_EXCHANGE_DOMAIN_PERIODS: dict[str, list[ExchangeDomainPeriod]] = {
    "IT-SIC->IT-SO": [
        ExchangeDomainPeriod(
            start=None,
            end=IT_CALABRIA_BIDDING_ZONE_START,
            domain_pair=[
                ENTSOE_DOMAIN_MAPPINGS["IT-SIC"],
                ENTSOE_DOMAIN_MAPPINGS["IT-RO"],
            ],
        ),
    ],
    "IT-CA->IT-SIC": [
        ExchangeDomainPeriod(
            start=IT_CALABRIA_BIDDING_ZONE_START,
            end=None,
            domain_pair=[
                ENTSOE_DOMAIN_MAPPINGS["IT-CA"],
                ENTSOE_DOMAIN_MAPPINGS["IT-SIC"],
            ],
        ),
    ],
    "IT-CA->IT-SO": [
        ExchangeDomainPeriod(
            start=IT_CALABRIA_BIDDING_ZONE_START,
            end=None,
            domain_pair=[
                ENTSOE_DOMAIN_MAPPINGS["IT-CA"],
                ENTSOE_DOMAIN_MAPPINGS["IT-SO"],
            ],
        ),
    ],
}

EXCHANGE_AGGREGATES: dict[str, list[list]] = {
    "FR-COR->IT-SAR": [
        [ENTSOE_DOMAIN_MAPPINGS["IT-SACOAC"], ENTSOE_DOMAIN_MAPPINGS["IT-SAR"]],
        [ENTSOE_DOMAIN_MAPPINGS["IT-SACODC"], ENTSOE_DOMAIN_MAPPINGS["IT-SAR"]],
    ],
}

# Some zone_keys are part of bidding zone domains for price data
ENTSOE_PRICE_DOMAIN_MAPPINGS: dict[str, str] = {
    **ENTSOE_DOMAIN_MAPPINGS,  # Note: This has to be first so the domains are overwritten.
    "DE": ENTSOE_DOMAIN_MAPPINGS["DE-LU"],
    "IE": ENTSOE_DOMAIN_MAPPINGS["IE-SEM"],
    "GB-NIR": ENTSOE_DOMAIN_MAPPINGS["IE-SEM"],
    "UA": ENTSOE_DOMAIN_MAPPINGS["UA-IPS"],
}

# Auction behind the ENTSO-E A44 price of each zone fetched by `fetch_price_day_ahead`.
# Explicit allowlist: unmapped zones raise instead of being mislabelled.
ENTSOE_DAY_AHEAD_AUCTIONS: dict[str, DayAheadAuction] = {
    **dict.fromkeys(
        (
            "AX",
            "BG",
            "CZ",
            "ES",
            "GR",
            "HR",
            "HU",
            "IT-CA",
            "IT-CNO",
            "IT-CSO",
            "IT-NO",
            "IT-SAR",
            "IT-SIC",
            "IT-SO",
            "LU",
            "PT",
            "RO",
            "SI",
            "SK",
        ),
        DayAheadAuction.SDAC,
    ),
    "CH": DayAheadAuction.EPEX_CH_DA,
    "IE": DayAheadAuction.SEMOPX_DA,
    "IE-SEM": DayAheadAuction.SEMOPX_DA,
    "GB-NIR": DayAheadAuction.SEMOPX_DA,
    "RS": DayAheadAuction.SEEPEX_DA,
    "AL": DayAheadAuction.ALPEX_DA,
    "XK": DayAheadAuction.ALPEX_DA,
    "ME": DayAheadAuction.BELEN_DA,
    "MK": DayAheadAuction.MEMO_DA,
    "UA": DayAheadAuction.UA_MO_DA,
}


def query_ENTSOE(
    session: Session,
    params: dict[str, str],
    span: tuple[timedelta, timedelta],
    target_datetime: datetime | None = None,
) -> str:
    """
    Makes a standard query to the ENTSOE API with a modifiable set of parameters.
    Allows an existing session to be passed.
    Raises an exception if no API token is found.
    Returns a request object.
    """
    if target_datetime is None:
        target_datetime = datetime.now(UTC)

    if not isinstance(target_datetime, datetime):
        raise ParserException(
            parser="ENTSOE.py",
            message="target_datetime has to be a datetime in query_entsoe",
        )

    params["periodStart"] = (target_datetime + span[0]).strftime(
        "%Y%m%d%H00"  # YYYYMMDDHH00
    )
    params["periodEnd"] = (target_datetime + span[1]).strftime(
        "%Y%m%d%H00"  # YYYYMMDDHH00
    )

    token = get_token("ENTSOE_TOKEN")
    params["securityToken"] = token
    response: Response = session.get(ENTSOE_URL, params=params)
    if response.ok:
        return response.text

    # If we get here, the request failed to fetch valid data
    # and we will check the response for an error message
    exception_message = None
    soup = BeautifulSoup(response.text, "html.parser", parse_only=STRAINER_TEXT)
    text = soup.find_all("text")
    if len(text):
        error_text = soup.find_all("text")[0].prettify()
        if "No matching data found" in error_text:
            exception_message = "No matching data found"
        else:
            exception_message = f"Status code: [{response.status_code}]. ENTSOE error: {error_text.strip()}. URL: {response.request.url}"
    if exception_message is None:
        exception_message = f"Status code: [{response.status_code}]. Reason: {response.reason}. URL: {response.request.url}"

    raise ParserException(
        parser="ENTSOE.py",
        message=exception_message
        if exception_message
        else "An unknown error occured while querying ENTSOE.",
    )


def query_consumption(
    domain: str, session: Session, target_datetime: datetime | None = None
) -> str | None:
    params = {
        # System total load - Total load', including losses without power used
        # for energy storage, is equal to generation deducted with exports,
        # added with imports and deducted with power used for energy storage.
        "documentType": "A65",
        # Realised - The process for the treatment of realised data as opposed
        # to forecast data
        "processType": "A16",
        "outBiddingZone_Domain": domain,
    }
    return query_ENTSOE(
        session,
        params,
        target_datetime=target_datetime,
        span=DEFAULT_TARGET_HOURS_REALTIME,
    )


def query_production(
    in_domain: str, session: Session, target_datetime: datetime | None = None
) -> str | None:
    params = {
        # Actual generation per type - A document providing the actual
        # generation per generation type for a period.
        "documentType": "A75",
        # Realised - The process for the treatment of realised data as opposed
        # to forecast data
        "processType": "A16",
        "in_Domain": in_domain,
    }
    return query_ENTSOE(
        session,
        params,
        target_datetime=target_datetime,
        span=DEFAULT_TARGET_HOURS_REALTIME,
    )


def query_exchange(
    in_domain: str,
    out_domain: str,
    session: Session,
    target_datetime: datetime | None = None,
) -> str | None:
    params = {
        # Aggregated energy data report - A compilation of the time series of
        # all the meter readings or their equivalent for a given period.
        "documentType": "A11",
        "in_Domain": in_domain,
        "out_Domain": out_domain,
    }
    return query_ENTSOE(
        session,
        params,
        target_datetime=target_datetime,
        span=DEFAULT_TARGET_HOURS_REALTIME,
    )


def query_scheduled_exchanges(
    in_domain: str,
    out_domain: str,
    session: Session,
    target_datetime: datetime | None = None,
) -> str | None:
    """Query A09 ("Finalised Schedule") for one direction of a border.

    Returns the cleared commercial schedule (DAY_AHEAD + TOTAL contract
    types) over the standard forecast window — 24 h prior + 48 h ahead of
    `target_datetime`. The caller is responsible for filtering the
    resulting timeseries by `contract_marketagreement.type`.
    """
    params = {
        # Finalised schedule - A compilation of a set of schedules that have
        # been finalized after a given cutoff.
        "documentType": "A09",
        "in_Domain": in_domain,
        "out_Domain": out_domain,
    }
    return query_ENTSOE(
        session,
        params,
        target_datetime=target_datetime,
        span=DEFAULT_TARGET_HOURS_FORECAST,
    )


def query_forecast_transfer_capacity(
    in_domain: str,
    out_domain: str,
    session: Session,
    forecast_type: EntsoeTypeEnum,
    target_datetime: datetime | None = None,
    logger: Logger = getLogger(__name__),
) -> str | None:
    """Queries exchange capacity forecast for a given pair of domains and forecast type."""
    params = {
        "documentType": EntsoeDocumentTypeEnum.ESTIMATED_NET_TRANSFER_CAPACITY,
        "Contract_MarketAgreement.Type": forecast_type,
        "in_Domain": in_domain,
        "out_Domain": out_domain,
    }
    try:
        return query_ENTSOE(
            session,
            params,
            target_datetime=target_datetime,
            span=EXCHANGE_CAPACITY_TARGET_DAYS_FORECAST_DAY_AHEAD
            if forecast_type == EntsoeTypeEnum.DAY_AHEAD
            else EXCHANGE_CAPACITY_TARGET_DAYS_FORECAST_WEEK_AND_MONTH_AHEAD,
        )
    except ParserException as e:
        logger.warning(
            f"ENTSOE exchange capacity {forecast_type} query failed: {e}",
            exc_info=True,
        )
        return None


def query_price(
    domain: str,
    session: Session,
    target_datetime: datetime | None = None,
) -> str | None:
    """Gets day-ahead price for 24 hours ahead and previous 72 hours."""

    params = {
        # Price Document - The document is used to provide market spot price
        # information.
        "documentType": "A44",
        "in_Domain": domain,
        "out_Domain": domain,
        "contract_MarketAgreement.type": EntsoeTypeEnum.DAY_AHEAD,
    }
    return query_ENTSOE(
        session,
        params,
        target_datetime=target_datetime,
        span=(-DEFAULT_LOOKBACK_HOURS_REALTIME, timedelta(hours=24)),
    )


def query_generation_forecast(
    in_domain: str, session: Session, target_datetime: datetime | None = None
) -> str | None:
    """Gets generation forecast for 48 hours ahead and previous 24 hours."""

    # Note: this does not give a breakdown of the production
    params = {
        # Generation forecast - A document providing the generation forecast for
        # a period.
        "documentType": "A71",
        # Day ahead - The information provided concerns a day ahead schedule
        "processType": "A01",
        "in_Domain": in_domain,
    }
    return query_ENTSOE(
        session,
        params,
        target_datetime=target_datetime,
        span=DEFAULT_TARGET_HOURS_FORECAST,
    )


def query_consumption_forecast(
    in_domain: str, session: Session, target_datetime: datetime | None = None
) -> str | None:
    """Gets consumption forecast for 48 hours ahead and previous 24 hours."""

    params = {
        # System total load - Total load', including losses without power used
        # for energy storage, is equal to generation deducted with exports,
        # added with imports and deducted with power used for energy storage.
        "documentType": "A65",
        # Day ahead - The information provided concerns a day ahead schedule
        "processType": "A01",
        "outBiddingZone_Domain": in_domain,
    }
    return query_ENTSOE(
        session,
        params,
        target_datetime=target_datetime,
        span=DEFAULT_TARGET_HOURS_FORECAST,
    )


def query_wind_solar_production_forecast(
    in_domain: str,
    session: Session,
    process_type: EntsoeTypeEnum,
    target_datetime: datetime | None = None,
) -> str | None:
    """Gets consumption forecast for 48 hours ahead and previous 24 hours."""

    allowed_types = {
        EntsoeTypeEnum.DAY_AHEAD,
        EntsoeTypeEnum.INTRADAY,
        EntsoeTypeEnum.CURRENT,
    }
    if process_type not in allowed_types:
        raise ValueError(
            f"Invalid process type: {process_type}. Must be one of {allowed_types}."
        )

    params = {
        # Wind and solar forecast - A document providing the forecast of wind
        # and solar generation.
        "documentType": "A69",
        "processType": EntsoeTypeEnum(process_type),
        "in_Domain": in_domain,
    }
    return query_ENTSOE(
        session,
        params,
        target_datetime=target_datetime,
        span=DEFAULT_TARGET_HOURS_FORECAST,
    )


# TODO: Remove this when we run on Python 3.11 or above
@lru_cache(maxsize=8)
def zulu_to_utc(datetime_string: str) -> str:
    """Converts a zulu time string to a UTC time string."""
    return datetime_string.replace("Z", "+00:00")


class StartEndDatetime(NamedTuple):
    start: datetime
    end: datetime


@lru_cache(maxsize=1024)
def datetime_from_position(
    start: datetime, position: int, resolution: timedelta
) -> StartEndDatetime:
    """Calculates the datetime from a given start datetime, position, and resolution."""
    return StartEndDatetime(
        start=start + (position - 1) * resolution,
        end=start + position * resolution,
    )


def parse_scalar(
    xml_text: str,
    only_inBiddingZone_Domain: bool = False,
    only_outBiddingZone_Domain: bool = False,
) -> Generator[tuple[datetime, datetime, float], None, None]:
    if not xml_text:
        return None
    soup = BeautifulSoup(xml_text, "html.parser", parse_only=STRAINER_TIMESERIES)
    # Get all points
    for timeseries in soup.find_all("timeseries"):
        if (
            only_inBiddingZone_Domain
            and not timeseries.find("inBiddingZone_Domain.mRID".lower())
        ) or (
            only_outBiddingZone_Domain
            and not timeseries.find("outBiddingZone_Domain.mRID".lower())
        ):
            continue
        yield from _get_datetime_value_from_timeseries(timeseries, "quantity")


def parse_production(
    xml: str,
    logger: Logger,
    zoneKey: ZoneKey,
    forecasted: bool = False,
) -> ProductionBreakdownList:
    production_breakdowns = ProductionBreakdownList(logger)
    source_type = EventSourceType.forecasted if forecasted else EventSourceType.measured
    if not xml:
        return production_breakdowns
    soup = BeautifulSoup(xml, "html.parser", parse_only=STRAINER_TIMESERIES)
    list_of_raw_data = _get_raw_production_events(soup)

    grouped_data = _group_production_data_by_datetime(list_of_raw_data)

    expected_length = _get_expected_production_group_length(grouped_data)
    values_by_type = _group_production_values_by_type(list_of_raw_data)

    # Loop over the grouped data and create production and storage mixes for each datetime.
    for datetimes, values in grouped_data.items():
        production, storage = _create_production_and_storage_mixes(
            zoneKey, datetimes.start, values, expected_length, values_by_type, logger
        )
        # If production and storage are None, the datapoint is considered invalid and is skipped
        # in order to not crash the parser.
        if production is None and storage is None:
            continue

        production_breakdowns.append(
            zoneKey=zoneKey,
            datetime=datetimes.start,
            end_datetime=datetimes.end,
            source=SOURCE,
            sourceType=source_type,
            production=production,
            storage=storage,
        )

    return production_breakdowns


def _get_raw_production_events(soup: BeautifulSoup) -> list[dict[str, Any]]:
    """
    Extracts the raw production events from the soup object and returns a list of dictionaries containing the raw production events.
    """
    list_of_raw_data = []
    # Each timeserie is dedicated to a different fuel type.
    for timeseries in soup.find_all("timeseries"):
        # The fuel code is the ENTSOE code for the fuel type.
        fuel_code = str(timeseries.find("mktpsrtype").find("psrtype").contents[0])
        points = _get_datetime_value_from_timeseries(
            timeseries, "quantity", production_parsing=True
        )

        # Loop over all the points in the timeseries.
        for dt, dt_end, quantity in points:
            # Appends the raw data to a master list so it later can be sorted and grouped by datetime.
            list_of_raw_data.append(
                {
                    "datetime": dt,
                    "end_datetime": dt_end,
                    "fuel_code": fuel_code,
                    "quantity": quantity,
                }
            )

    return list_of_raw_data


def _create_production_and_storage_mixes(
    zoneKey: ZoneKey,
    dt: datetime,
    values: list[dict[str, Any]],
    expected_length: int,
    values_by_type: dict[str, dict[datetime, float]],
    logger: Logger,
) -> tuple[ProductionMix, StorageMix] | tuple[None, None]:
    """
    Creates a populated ProductionMix and StorageMix object from a list of production values and ensures that the expected length is met.
    If the expected length is not met, the datapoint is discarded. And the function returns (None, None).

    Zones listed in ENTSOE_OMITTED_ZERO_TYPES or ENTSOE_OMITTED_NULL_TYPES are checked
    per type instead: a datapoint is kept when every missing type is one ENTSO-E is
    known to leave out for that zone, see `_get_omitted_zero_types`.
    """
    value_length = len(values)
    omitted_zero_types: frozenset[str] = frozenset()
    if zoneKey in ENTSOE_OMITTED_ZERO_TYPES or zoneKey in ENTSOE_OMITTED_NULL_TYPES:
        present_types = {value["fuel_code"] for value in values}
        accepted_zero_types = _get_omitted_zero_types(
            zoneKey, dt, present_types, values_by_type
        )
        if accepted_zero_types is None:
            logger.warning(
                f"Missing production types {sorted(values_by_type.keys() - present_types)} for {dt} are not known to be omitted by ENTSO-E for {zoneKey}. Discarding datapoint..."
            )
            return None, None
        omitted_zero_types = accepted_zero_types
    # Checks that the number of values have the expected length and skips the datapoint if not.
    elif value_length < expected_length:
        if zoneKey == "BE" and value_length == expected_length - 1:
            logger.warning(
                f"BE only has {value_length} production values for {dt}, but should have {expected_length}. BE doesn't report 0 values for storage so we will continue."
            )
        else:
            logger.warning(
                f"Expected {expected_length} production values for {dt}, received {value_length} instead. Discarding datapoint..."
            )
            return None, None
    production = ProductionMix()
    storage = StorageMix()
    for production_mode in values:
        _datetime, _end_datetime, fuel_code, quantity = production_mode.values()
        fuel_em_type = ENTSOE_PARAMETER_BY_GROUP[fuel_code]
        if fuel_code in ENTSOE_STORAGE_PARAMETERS:
            storage.add_value(fuel_em_type, -quantity)
        else:
            production.add_value(
                fuel_em_type, quantity, correct_negative_with_zero=True
            )
    for fuel_code in omitted_zero_types:
        production.add_value(ENTSOE_PARAMETER_BY_GROUP[fuel_code], 0)

    return production, storage


def _get_omitted_zero_types(
    zoneKey: ZoneKey,
    dt: datetime,
    present_types: set[str],
    values_by_type: dict[str, dict[datetime, float]],
) -> frozenset[str] | None:
    """
    Returns the production types to report as 0 at `dt`, or None if the datapoint
    misses a type that ENTSO-E is not known to leave out for the zone.

    The expected types are all the types reported in the response. A missing type
    in ENTSOE_OMITTED_NULL_TYPES is accepted and left null. A missing type in
    ENTSOE_OMITTED_ZERO_TYPES is accepted only if it is close to zero around `dt`,
    so a type published later than the others is not mistaken for a zero.
    """
    missing_types = values_by_type.keys() - present_types
    zero_types = missing_types & ENTSOE_OMITTED_ZERO_TYPES.get(zoneKey, frozenset())
    null_types = missing_types & ENTSOE_OMITTED_NULL_TYPES.get(zoneKey, frozenset())
    if missing_types - zero_types - null_types:
        return None
    if not all(_is_omitted_zero(values_by_type[t], dt) for t in zero_types):
        return None
    return frozenset(zero_types)


def _is_omitted_zero(series: dict[datetime, float], dt: datetime) -> bool:
    """
    Tells whether a value missing at `dt` is a zero left out by ENTSO-E, i.e. the
    closest earlier reported value is below OMITTED_ZERO_THRESHOLD_MW. The closest
    later value is used when there is no earlier one, at the start of a response.
    """
    earlier = [t for t in series if t < dt]
    closest = max(earlier) if earlier else min(series)
    return series[closest] < OMITTED_ZERO_THRESHOLD_MW


def _group_production_values_by_type(
    list_of_raw_data: list[dict[str, Any]],
) -> dict[str, dict[datetime, float]]:
    """Returns the reported quantities keyed by ENTSO-E production type, then datetime."""
    values_by_type: dict[str, dict[datetime, float]] = {}
    for event in list_of_raw_data:
        values_by_type.setdefault(event["fuel_code"], {})[event["datetime"]] = event[
            "quantity"
        ]
    return values_by_type


def _get_expected_production_group_length(
    grouped_data: dict[StartEndDatetime, list[dict[str, Any]]],
) -> int:
    """
    Returns the expected length of the grouped data. This is the maximum length of the grouped data values.
    """
    expected_length = 0
    if grouped_data:
        expected_length = max(len(v) for v in grouped_data.values())
    return expected_length


def _group_production_data_by_datetime(
    list_of_raw_data,
) -> dict[StartEndDatetime, list[dict[str, Any]]]:
    """
    Sorts and groups raw production objects in the format of `{datetime: datetime.datetime, fuel_code: str, quantity: float}` by the datetime key.
    And returns a dictionary keyed by the (start, end) datetime interval with a list of the grouped data as the value.
    """
    # Sort the data in place by the datetime key so we can group it by datetime.
    list_of_raw_data.sort(key=itemgetter("datetime"))
    # Group the data by the (start, end) datetime interval. It requires the data
    # to be sorted by the datetime key first.
    grouped_data = {
        StartEndDatetime(*k): list(v)
        for k, v in groupby(
            list_of_raw_data, key=itemgetter("datetime", "end_datetime")
        )
    }

    return grouped_data


class IntPoint(NamedTuple):
    """A single point in time, referenced by position."""

    position: int
    value: float


class DateTimePoint(NamedTuple):
    """The final processed point with an absolute datetime."""

    dt: datetime
    dt_end: datetime
    value: float


@dataclass(slots=True, kw_only=True)
class Period:
    """Represents one <Period> block from the XML."""

    datetime_start: datetime
    end_datetime: datetime
    resolution: timedelta
    points: Iterable[IntPoint]


@dataclass(slots=True, kw_only=True)
class TimeSeries:
    """The top-level object, representing the entire <TimeSeries> block."""

    curve_type: str
    periods: Iterable[Period]


def _iter_points(
    period_xml: Any,
    target_str: str,
    is_consumption: bool,
) -> Generator[IntPoint, None, None]:
    """
    A generator that parses and yields one <Point> object at a time
    from a single <period> XML element.
    """
    for point in period_xml.find_all("point"):
        position = int(point.find("position").contents[0])
        value = float(point.find(target_str).contents[0])

        if is_consumption:
            value *= -1

        yield IntPoint(position=position, value=value)


@cache
def _resolution_to_timedelta(resolution: str) -> timedelta:
    """
    Converts an ENTSOE resolution string (e.g., 'PT15M', 'P1D') to a timedelta object.
    """
    m = fullmatch(r"PT(\d+)([MH])", resolution)
    if m is not None:
        digits = int(m.group(1))
        scale = m.group(2)
        if scale == "M":
            return timedelta(minutes=digits)
        if scale == "H":
            return timedelta(hours=digits)
    m = fullmatch(r"P(\d+)D", resolution)
    if m is not None:
        return timedelta(days=int(m.group(1)))
    raise NotImplementedError(f"Could not recognise resolution {resolution}")


def _iter_periods(
    timeseries_xml: Any,
    target_str: str,
    is_consumption: bool,
) -> Generator[Period, None, None]:
    """
    A generator that parses and yields one <Period> object at a time.
    The points *within* each period are also a generator.
    """
    for period in timeseries_xml.find_all("period"):
        datetime_start = datetime.fromisoformat(
            zulu_to_utc(period.find("start").contents[0])
        )
        end_datetime = datetime.fromisoformat(
            zulu_to_utc(period.find("end").contents[0])
        )
        resolution = _resolution_to_timedelta(
            str(period.find("resolution").contents[0])
        )

        points_generator = _iter_points(period, target_str, is_consumption)

        yield Period(
            datetime_start=datetime_start,
            end_datetime=end_datetime,
            resolution=resolution,
            points=points_generator,
        )


def _get_datetime_value_from_timeseries(
    timeseries: Any,  # BeautifulSoup object
    target_str: str,
    production_parsing: bool = False,
) -> Generator[DateTimePoint, None, None]:
    """
    Extracts DateTimePoints from a timeseries XML object
    by streaming periods one at a time.
    """

    curve_type = str(timeseries.find("curvetype").contents[0])

    is_consumption = False
    if production_parsing:
        is_consumption = not bool(timeseries.find("inBiddingZone_Domain.mRID".lower()))

    periods_generator = _iter_periods(timeseries, target_str, is_consumption)

    ts_object = TimeSeries(
        curve_type=curve_type,
        periods=periods_generator,
    )

    if ts_object.curve_type == "A01":
        for period in ts_object.periods:
            for point in period.points:
                dt, dt_end = datetime_from_position(
                    period.datetime_start, point.position, period.resolution
                )
                yield DateTimePoint(dt, dt_end, point.value)
    elif ts_object.curve_type == "A03":
        for period in ts_object.periods:
            yield from _reverse_A3_curve_compression_for_period(period)
    else:
        raise NotImplementedError(f"Curve type {ts_object.curve_type} not implemented.")


def _reverse_A3_curve_compression_for_period(
    period: Period,
) -> Generator[DateTimePoint, None, None]:
    """
    Reverses the A3 curve compression for a *single* Period object.
    Fills in missing points with the last known value.
    """

    points_list = sorted(period.points, key=attrgetter("position"))

    if not points_list:
        return

    start_time = period.datetime_start
    end_time = period.end_datetime
    resolution = period.resolution

    point_duration_sec = resolution.total_seconds()
    period_duration_sec = (end_time - start_time).total_seconds()

    expected_points = int(period_duration_sec / point_duration_sec)

    for p1, p2 in pairwise(points_list):
        for position in range(p1.position, p2.position):
            dt, dt_end = datetime_from_position(start_time, position, resolution)
            yield DateTimePoint(dt, dt_end, p1.value)

    last_point = points_list[-1]
    for position in range(last_point.position, expected_points + 1):
        dt, dt_end = datetime_from_position(start_time, position, resolution)
        yield DateTimePoint(dt, dt_end, last_point.value)


def parse_exchange(
    xml_text: str,
    is_import: bool,
    sorted_zone_keys: ZoneKey,
    logger: Logger,
) -> ExchangeList:
    exchange_list = ExchangeList(logger)
    points = parse_scalar(xml_text)
    for dt, dt_end, quantity in points:
        if is_import:
            quantity *= -1
        # Find out whether or not we should update the net production
        exchange_list.append(
            zoneKey=sorted_zone_keys,
            datetime=dt,
            end_datetime=dt_end,
            source=SOURCE,
            netFlow=quantity,
        )

    return exchange_list


def parse_exchange_forecast(
    xml_text: str,
    is_import: bool,
    sorted_zone_keys: ZoneKey,
    logger: Logger,
    market_type: EntsoeTypeEnum,
    source_type: EventSourceType = EventSourceType.forecasted,
) -> ExchangeList:
    exchange_list = ExchangeList(logger)

    soup = BeautifulSoup(xml_text, "html.parser", parse_only=STRAINER_TIMESERIES)
    # Get all points
    for timeseries in soup.find_all("timeseries"):
        marketAgreementType = timeseries.find("contract_marketagreement.type").contents[
            0
        ]
        if marketAgreementType and marketAgreementType != market_type:
            continue

        points = _get_datetime_value_from_timeseries(timeseries, "quantity")

        for dt, dt_end, quantity in points:
            if is_import:
                quantity *= -1
            # Find out whether or not we should update the net production
            exchange_list.append(
                zoneKey=sorted_zone_keys,
                datetime=dt,
                end_datetime=dt_end,
                source=SOURCE,
                netFlow=quantity,
                sourceType=source_type,
            )

    return exchange_list


def _parse_scheduled_exchange_points(
    xml_text: str,
    market_type: EntsoeTypeEnum,
) -> Generator[tuple[datetime, datetime, float], None, None]:
    """Yield raw (datetime, end_datetime, quantity) points from a single-direction
    A09 document, filtered to `market_type`.

    Unlike `parse_exchange_forecast`, this keeps the gross published quantity
    unsigned (no import negation) so callers can retain both directional flows
    separately instead of netting them into a single value.
    """
    soup = BeautifulSoup(xml_text, "html.parser", parse_only=STRAINER_TIMESERIES)
    for timeseries in soup.find_all("timeseries"):
        marketAgreementType = timeseries.find("contract_marketagreement.type").contents[
            0
        ]
        if marketAgreementType and marketAgreementType != market_type:
            continue
        yield from _get_datetime_value_from_timeseries(timeseries, "quantity")


def _merge_forecast_transfer_capacities(
    export_list: ForecastTransferCapacityList,
    import_list: ForecastTransferCapacityList,
    market_agreement_type: MarketAgreementType,
    logger: Logger,
) -> ForecastTransferCapacityList:
    """
    Merges export and import direction capacity forecasts into a single list.
    For each datetime, combines capacities from both directions into one event.
    """
    merged = ForecastTransferCapacityList(logger)

    # Create a dict of export capacities by datetime
    export_by_dt = {event.datetime: event for event in export_list.events}
    import_by_dt = {event.datetime: event for event in import_list.events}

    # Merge events by datetime
    for dt in sorted(set(export_by_dt.keys()) | set(import_by_dt.keys())):
        export_event = export_by_dt.get(dt)
        import_event = import_by_dt.get(dt)

        # Use values from whichever event exists (prefer export if both exist)
        zoneKey = export_event.zoneKey if export_event else import_event.zoneKey
        source = export_event.source if export_event else import_event.source
        end_datetime = (
            export_event.end_datetime if export_event else import_event.end_datetime
        )

        export_cap = export_event.capacityExport if export_event else None
        import_cap = import_event.capacityImport if import_event else None

        merged.append(
            zoneKey=zoneKey,
            datetime=dt,
            end_datetime=end_datetime,
            source=source,
            capacityExport=export_cap,
            capacityImport=import_cap,
            marketAgreementType=market_agreement_type,
        )

    return merged


def parse_forecast_transfer_capacity(
    xml_text: str,
    sorted_zone_keys: ZoneKey,
    market_agreement_type: MarketAgreementType,
    logger: Logger,
    direction: Literal["export", "import"] = "export",
) -> ForecastTransferCapacityList:
    """
    Parses NTC (A61) exchange capacity forecast XML for a given direction.

    Args:
        xml_text: The XML response from ENTSOE
        sorted_zone_keys: The exchange pair (sorted, format "A->B")
        market_agreement_type: The contract type this document was requested at
        logger: Logger instance
        direction: "export" for A→B, "import" for B→A

    Returns:
        ForecastTransferCapacityList with capacity populated for the specified
        direction
    """
    try:
        soup = BeautifulSoup(xml_text, "html.parser", parse_only=STRAINER_TIMESERIES)
        forecasts = ForecastTransferCapacityList(logger)
        for timeseries in soup.find_all("timeseries"):
            for dt, dt_end, quantity in _get_datetime_value_from_timeseries(
                timeseries, "quantity"
            ):
                if direction == "export":
                    forecasts.append(
                        zoneKey=sorted_zone_keys,
                        datetime=dt,
                        end_datetime=dt_end,
                        source=SOURCE,
                        capacityExport=quantity,
                        capacityImport=None,
                        marketAgreementType=market_agreement_type,
                    )
                else:
                    forecasts.append(
                        zoneKey=sorted_zone_keys,
                        datetime=dt,
                        end_datetime=dt_end,
                        source=SOURCE,
                        capacityExport=None,
                        capacityImport=quantity,
                        marketAgreementType=market_agreement_type,
                    )
        return forecasts
    except Exception as e:
        raise ParserException(
            parser="ENTSOE.py",
            message=f"Failed to parse exchange capacity forecast XML for {sorted_zone_keys} ({direction} direction): {e}",
            zone_key=sorted_zone_keys,
        ) from e


def _classification_sequence(timeseries: Any) -> int:
    """The day-ahead auction an A44 price series belongs to.

    Zones with several auctions label each series with a classification sequence
    (in DE and AT, 1 is SDAC and 2 a second auction). Unlabelled series are the
    zone's only auction, so they count as 1.
    """
    position = timeseries.find(
        "classificationsequence_attributeinstancecomponent.position"
    )
    return int(position.text) if position else 1


def _auction_timeseries(xml_text: str, sequence: int) -> list[Any]:
    """The A44 price series of one day-ahead auction, by classification sequence.

    A response lists the auctions in no fixed order, so they have to be told
    apart here. Filtering the query on a sequence instead would return nothing
    for zones whose series are unlabelled.
    """
    soup = BeautifulSoup(xml_text, "html.parser", parse_only=STRAINER_TIMESERIES)
    return [
        timeseries
        for timeseries in soup.find_all("timeseries")
        if _classification_sequence(timeseries) == sequence
    ]


def parse_prices(
    xml_text: str,
    zoneKey: ZoneKey,
    logger: Logger,
) -> PriceList:
    if not xml_text:
        return PriceList(logger)
    prices = PriceList(logger)
    for timeseries in _auction_timeseries(xml_text, sequence=1):
        currency = str(timeseries.find("currency_unit.name").contents[0])
        points = _get_datetime_value_from_timeseries(timeseries, "price.amount")
        for dt, dt_end, value in points:
            prices.append(
                zoneKey=zoneKey,
                datetime=dt,
                end_datetime=dt_end,
                price=value,
                source="entsoe.eu",
                currency=currency,
            )

    return prices


def parse_prices_day_ahead(
    xml_text: str,
    zoneKey: ZoneKey,
    auction: DayAheadAuction,
    logger: Logger,
) -> DayAheadPriceList:
    if not xml_text:
        return DayAheadPriceList(logger)
    prices = DayAheadPriceList(logger)
    for timeseries in _auction_timeseries(xml_text, sequence=1):
        currency = str(timeseries.find("currency_unit.name").contents[0])
        points = _get_datetime_value_from_timeseries(timeseries, "price.amount")
        for dt, dt_end, value in points:
            prices.append(
                zoneKey=zoneKey,
                datetime=dt,
                end_datetime=dt_end,
                price=value,
                source=SOURCE,
                currency=currency,
                auction=auction,
            )
    return prices


@refetch_frequency(DEFAULT_LOOKBACK_HOURS_REALTIME)
def fetch_production(
    zone_key: ZoneKey,
    session: Session | None = None,
    target_datetime: datetime | None = None,
    logger: Logger = getLogger(__name__),
) -> list:
    """
    Gets values and corresponding datetimes for all production types in the specified zone.
    Removes any values that are in the future or don't have a datetime associated with them.
    """
    session = session or Session()
    try:
        raw_production = query_production(
            ENTSOE_DOMAIN_MAPPINGS[zone_key], session, target_datetime=target_datetime
        )
    except Exception as e:
        raise ParserException(
            parser="ENTSOE.py",
            message=f"Failed to fetch production for {zone_key}",
            zone_key=zone_key,
        ) from e
    if raw_production is None:
        raise ParserException(
            parser="ENTSOE.py",
            message=f"No production data found for {zone_key}",
            zone_key=zone_key,
        )
    return parse_production(raw_production, logger, zone_key).to_list()


def _resolve_exchange_domain_pairs(
    zone_key1: ZoneKey,
    zone_key2: ZoneKey,
    target_datetime: datetime | None,
) -> list[list[str]]:
    """Resolve an EM zone pair to ENTSO-E EIC domain pairs.

    Walks the lookup chain `ENTSOE_EXCHANGE_DOMAIN_PERIODS` →
    `EXCHANGE_AGGREGATES` → `ENTSOE_EXCHANGE_DOMAIN_OVERRIDE` →
    `ENTSOE_DOMAIN_MAPPINGS`. Returns a list because aggregated borders (e.g.
    FR-COR↔IT-SAR via AC + DC) fan out to multiple domain pairs that must be
    queried independently.

    Time-bounded borders are routed on `target_datetime` (now when `None`, UTC
    when naive, matching how `query_ENTSOE` formats it), and resolve to no pairs
    when it falls outside every period. A query window that straddles a period
    boundary only gets the pairs valid at `target_datetime`.
    """
    sorted_zone_keys = ZoneKey("->".join(sorted([zone_key1, zone_key2])))
    if sorted_zone_keys in ENTSOE_EXCHANGE_DOMAIN_PERIODS:
        at = to_utc(target_datetime)
        return [
            period.domain_pair
            for period in ENTSOE_EXCHANGE_DOMAIN_PERIODS[sorted_zone_keys]
            if (period.start is None or period.start <= at)
            and (period.end is None or at < period.end)
        ]
    if sorted_zone_keys in EXCHANGE_AGGREGATES:
        return list(EXCHANGE_AGGREGATES[sorted_zone_keys])
    if sorted_zone_keys in ENTSOE_EXCHANGE_DOMAIN_OVERRIDE:
        return [ENTSOE_EXCHANGE_DOMAIN_OVERRIDE[sorted_zone_keys]]
    return [[ENTSOE_DOMAIN_MAPPINGS[zone_key1], ENTSOE_DOMAIN_MAPPINGS[zone_key2]]]


def _fetch_a09_xml_for_pairs(
    domain_pairs: list[list[str]],
    sorted_zone_keys: ZoneKey,
    session: Session,
    target_datetime: datetime | None,
) -> list[tuple[bool, str]]:
    """Query A09 ('Finalised Schedule') for both directions of each domain
    pair. Returns a list of `(is_import, xml_text)` tuples for callers to
    parse however they need (filter by market_type, etc.).
    """
    results: list[tuple[bool, str]] = []
    for domain_pair in domain_pairs:
        for is_import in (True, False):
            domain1, domain2 = domain_pair if is_import else domain_pair[::-1]
            try:
                xml = query_scheduled_exchanges(
                    domain1, domain2, session, target_datetime
                )
            except Exception as e:
                raise ParserException(
                    parser="ENTSOE.py",
                    message=(
                        f"Failed to query "
                        f"{'import' if is_import else 'export'} "
                        f"for {domain1} -> {domain2}"
                    ),
                    zone_key=sorted_zone_keys,
                ) from e
            if xml is None:
                raise ParserException(
                    parser="ENTSOE.py",
                    message=f"No exchange data found for {domain1} -> {domain2}",
                    zone_key=sorted_zone_keys,
                )
            results.append((is_import, xml))
    return results


def get_physical_flows(
    zone_key1: ZoneKey,
    zone_key2: ZoneKey,
    session: Session | None = None,
    target_datetime: datetime | None = None,
    logger: Logger = getLogger(__name__),
) -> ExchangeList:
    """Realised cross-border physical flows (ENTSO-E A11 document type).

    Queries `Aggregated energy data report` for both directions of each
    domain pair and concatenates the per-direction `ExchangeList`s.
    Events are tagged `sourceType=measured`. Future-dated points are
    removed by the underlying parser.
    """
    if not session:
        session = Session()
    sorted_zone_keys = ZoneKey("->".join(sorted([zone_key1, zone_key2])))
    domain_pairs = _resolve_exchange_domain_pairs(zone_key1, zone_key2, target_datetime)

    raw_exchange_lists: list[ExchangeList] = []
    for domain_pair in domain_pairs:
        # The two directions are the halves of one net flow, so an MTU only one
        # of them covers is dropped rather than reported one-sided. Whole domain
        # pairs are then added up as they come: a border can map to a pair
        # ENTSO-E publishes nothing for (FR-COR->IT-SAR), and the pairs that do
        # publish still describe the border.
        directions: list[ExchangeList] = []
        for is_import in (True, False):
            domain1, domain2 = domain_pair if is_import else domain_pair[::-1]
            try:
                raw_exchange = query_exchange(
                    domain1, domain2, session, target_datetime
                )
            except Exception as e:
                raise ParserException(
                    parser="ENTSOE.py",
                    message=(
                        f"Failed to query "
                        f"{'import' if is_import else 'export'} "
                        f"for {domain1} -> {domain2}"
                    ),
                    zone_key=sorted_zone_keys,
                ) from e
            if raw_exchange is None:
                raise ParserException(
                    parser="ENTSOE.py",
                    message=f"No exchange data found for {domain1} -> {domain2}",
                    zone_key=sorted_zone_keys,
                )
            directions.append(
                parse_exchange(
                    raw_exchange,
                    is_import=is_import,
                    sorted_zone_keys=sorted_zone_keys,
                    logger=logger,
                )
            )
        raw_exchange_lists.append(
            ExchangeList.merge_exchanges(
                directions, logger, drop_non_matching_datetimes=True
            )
        )
    return ExchangeList.merge_exchanges(raw_exchange_lists, logger)


def get_raw_exchange_forecast(
    zone_key1: ZoneKey,
    zone_key2: ZoneKey,
    session: Session | None = None,
    target_datetime: datetime | None = None,
    logger: Logger = getLogger(__name__),
) -> ExchangeList:
    """Cross-border commercial schedules (ENTSO-E A09 "Finalised Schedule").

    Fetches each direction's A09 document once, parses it twice
    (`market_type=DAY_AHEAD` and `market_type=TOTAL`), then combines the
    two via `update_exchanges` so TOTAL replaces DAY_AHEAD on collisions.
    Best-effort forward visibility for the `exchangeForecast` slot;
    callers wanting the strict day-ahead clearings should use
    `fetch_scheduled_exchanges_day_ahead` instead.

    Events are tagged `sourceType=forecasted`.
    """
    if not session:
        session = Session()
    sorted_zone_keys = ZoneKey("->".join(sorted([zone_key1, zone_key2])))
    domain_pairs = _resolve_exchange_domain_pairs(zone_key1, zone_key2, target_datetime)
    xml_pairs = _fetch_a09_xml_for_pairs(
        domain_pairs, sorted_zone_keys, session, target_datetime
    )
    day_ahead_lists: list[ExchangeList] = []
    total_lists: list[ExchangeList] = []
    for is_import, xml in xml_pairs:
        day_ahead_lists.append(
            parse_exchange_forecast(
                xml,
                is_import=is_import,
                sorted_zone_keys=sorted_zone_keys,
                logger=logger,
                market_type=EntsoeTypeEnum.DAY_AHEAD,
            )
        )
        total_lists.append(
            parse_exchange_forecast(
                xml,
                is_import=is_import,
                sorted_zone_keys=sorted_zone_keys,
                logger=logger,
                market_type=EntsoeTypeEnum.TOTAL,
            )
        )
    merged_day_ahead = ExchangeList.merge_exchanges(day_ahead_lists, logger)
    merged_total = ExchangeList.merge_exchanges(total_lists, logger)
    return ExchangeList.update_exchanges(merged_day_ahead, merged_total, logger)


@refetch_frequency(DEFAULT_LOOKBACK_HOURS_REALTIME)
def fetch_exchange(
    zone_key1: ZoneKey,
    zone_key2: ZoneKey,
    session: Session | None = None,
    target_datetime: datetime | None = None,
    logger: Logger = getLogger(__name__),
) -> list:
    """
    Gets exchange status between two specified zones.
    """
    exchanges = get_physical_flows(
        zone_key1,
        zone_key2,
        session=session,
        target_datetime=target_datetime,
        logger=logger,
    )
    return exchanges.to_list()


@refetch_frequency(timedelta(days=1))
def fetch_exchange_forecast(
    zone_key1: ZoneKey,
    zone_key2: ZoneKey,
    session: Session | None = None,
    target_datetime: datetime | None = None,
    logger: Logger = getLogger(__name__),
) -> list:
    """
    Gets exchange forecast between two specified zones.
    """
    exchanges = get_raw_exchange_forecast(
        zone_key1,
        zone_key2,
        session=session,
        target_datetime=target_datetime,
        logger=logger,
    )
    return exchanges.to_list()


def _get_scheduled_exchanges(
    zone_key1: ZoneKey,
    zone_key2: ZoneKey,
    market_type: EntsoeTypeEnum,
    session: Session | None,
    target_datetime: datetime | None,
    logger: Logger,
) -> list:
    """Shared body for the two pinned `get_scheduled_exchanges_*` fetchers.

    Pulls A09 ("Finalised Schedule") documents from ENTSO-E, filters
    timeseries by `market_type` (A01 cleared day-ahead vs A05 finalised
    total), and emits events tagged `sourceType=published` per the
    `EXCHANGE_PUBLICATION_DATA_TYPES` contract.

    ENTSO-E publishes each direction as its own A09 document. Rather than
    netting the two into a single number, we keep both gross directional
    flows on each `ScheduledExchange` (scheduledExport = zone1 -> zone2,
    scheduledImport = zone2 -> zone1) and let the model derive the signed netFlow.
    This is lossless when a provider aggregates the native 15-minute schedules
    into hourly buckets that cleared in both directions. Quantities are summed
    across domain pairs within each direction (for aggregate borders).
    """
    if not session:
        session = Session()
    sorted_zone_keys = ZoneKey("->".join(sorted([zone_key1, zone_key2])))
    domain_pairs = _resolve_exchange_domain_pairs(zone_key1, zone_key2, target_datetime)
    xml_pairs = _fetch_a09_xml_for_pairs(
        domain_pairs, sorted_zone_keys, session, target_datetime
    )
    # Accumulate gross quantities per datetime for each direction. The
    # is_import=False document is the export direction (zone1 -> zone2, the
    # positive contributor to netFlow); is_import=True is the import
    # direction (zone2 -> zone1). Both are published as non-negative volumes.
    export_by_dt: dict[datetime, float] = {}
    import_by_dt: dict[datetime, float] = {}
    end_by_dt: dict[datetime, datetime | None] = {}
    for is_import, xml in xml_pairs:
        accumulator = import_by_dt if is_import else export_by_dt
        for dt, dt_end, quantity in _parse_scheduled_exchange_points(xml, market_type):
            accumulator[dt] = accumulator.get(dt, 0.0) + quantity
            end_by_dt.setdefault(dt, dt_end)

    # `EntsoeTypeEnum` values are ENTSOE wire codes (A01, A05) used in URL
    # params; `MarketAgreementType` values are the DB-friendly discriminator
    # names. Convert by matching enum names (DAY_AHEAD ↔ DAY_AHEAD,
    # TOTAL ↔ TOTAL). Raises KeyError loudly if an unsupported market_type
    # ever reaches this path.
    market_agreement_type = MarketAgreementType[market_type.name]
    events: list[dict] = []
    for dt in sorted(set(export_by_dt) | set(import_by_dt)):
        event = ScheduledExchange.create(
            logger=logger,
            zoneKey=sorted_zone_keys,
            datetime=dt,
            end_datetime=end_by_dt.get(dt),
            source=SOURCE,
            scheduledExport=export_by_dt.get(dt, 0.0),
            scheduledImport=import_by_dt.get(dt, 0.0),
            marketAgreementType=market_agreement_type,
            sourceType=EventSourceType.published,
        )
        if event is not None:
            events.append(event.to_dict())
    return events


@refetch_frequency(timedelta(days=1))
def fetch_scheduled_exchanges_day_ahead(
    zone_key1: ZoneKey,
    zone_key2: ZoneKey,
    session: Session | None = None,
    target_datetime: datetime | None = None,
    logger: Logger = getLogger(__name__),
) -> list:
    """Cleared day-ahead scheduled commercial exchanges (A09 / contract A01).

    Wired to the `scheduledExchangesDayAhead` model field. Returns events
    tagged `sourceType=published`.
    """
    return _get_scheduled_exchanges(
        zone_key1,
        zone_key2,
        market_type=EntsoeTypeEnum.DAY_AHEAD,
        session=session,
        target_datetime=target_datetime,
        logger=logger,
    )


@refetch_frequency(timedelta(days=1))
def fetch_scheduled_exchanges_total(
    zone_key1: ZoneKey,
    zone_key2: ZoneKey,
    session: Session | None = None,
    target_datetime: datetime | None = None,
    logger: Logger = getLogger(__name__),
) -> list:
    """Finalised aggregate scheduled commercial exchanges (A09 / contract A05).

    The TOTAL contract type covers the cleared schedule including any
    post-day-ahead intraday adjustments. Wire this to a `scheduledExchangesTotal`
    model field if/when one is introduced; do *not* wire it to
    `scheduledExchangesDayAhead` (semantically inconsistent). Returns events
    tagged `sourceType=published`.
    """
    return _get_scheduled_exchanges(
        zone_key1,
        zone_key2,
        market_type=EntsoeTypeEnum.TOTAL,
        session=session,
        target_datetime=target_datetime,
        logger=logger,
    )


@refetch_frequency(DEFAULT_LOOKBACK_HOURS_REALTIME)
def fetch_price(
    zone_key: ZoneKey,
    session: Session | None = None,
    target_datetime: datetime | None = None,
    logger: Logger = getLogger(__name__),
) -> list:
    """Gets day-ahead price for specified zone."""
    if not session:
        session = Session()

    domain = ENTSOE_PRICE_DOMAIN_MAPPINGS[zone_key]
    try:
        raw_price_data = query_price(domain, session, target_datetime=target_datetime)
    except Exception as e:
        raise ParserException(
            parser="ENTSOE.py",
            message=f"Failed to fetch price for {zone_key}",
            zone_key=zone_key,
        ) from e
    if raw_price_data is None:
        raise ParserException(
            parser="ENTSOE.py",
            message=f"No price data found for {zone_key}",
            zone_key=zone_key,
        )
    return parse_prices(raw_price_data, zone_key, logger).to_list()


def get_price_day_ahead(
    zone_key: ZoneKey,
    domain: str,
    session: Session,
    target_datetime: datetime | None,
    logger: Logger,
) -> list:
    """Shared by `fetch_price_day_ahead` here and in `ENTSOE_price_overrides`."""
    if zone_key not in ENTSOE_DAY_AHEAD_AUCTIONS:
        raise ParserException(
            parser="ENTSOE.py",
            message=f"No day-ahead auction configured for {zone_key}",
            zone_key=zone_key,
        )
    try:
        # `query_ENTSOE` formats periodStart/periodEnd with strftime, which prints wall
        # time, and ENTSO-E expects UTC. So pass an explicit UTC datetime.
        raw_price_data = query_price(
            domain, session, target_datetime=to_utc(target_datetime)
        )
    except Exception as e:
        raise ParserException(
            parser="ENTSOE.py",
            message=f"Failed to fetch day-ahead price for {zone_key}",
            zone_key=zone_key,
        ) from e
    if raw_price_data is None:
        raise ParserException(
            parser="ENTSOE.py",
            message=f"No day-ahead price data found for {zone_key}",
            zone_key=zone_key,
        )
    return parse_prices_day_ahead(
        raw_price_data, zone_key, ENTSOE_DAY_AHEAD_AUCTIONS[zone_key], logger
    ).to_list()


@refetch_frequency(DEFAULT_LOOKBACK_HOURS_REALTIME)
def fetch_price_day_ahead(
    zone_key: ZoneKey,
    session: Session | None = None,
    target_datetime: datetime | None = None,
    logger: Logger = getLogger(__name__),
) -> list:
    """Day-ahead auction prices tagged with their auction, for `parser_data_price_day_ahead`.

    Runs alongside `fetch_price`, with the same A44 query, window and parsing.
    """
    return get_price_day_ahead(
        zone_key,
        ENTSOE_PRICE_DOMAIN_MAPPINGS[zone_key],
        session or Session(),
        target_datetime,
        logger,
    )


# ------------------- #
#  Generation
# ------------------- #


@refetch_frequency(timedelta(days=1))
def fetch_generation_forecast(
    zone_key: ZoneKey,
    session: Session | None = None,
    target_datetime: datetime | None = None,
    logger: Logger = getLogger(__name__),
) -> list:
    """Gets generation forecast for specified zone."""
    session = session or Session()
    try:
        raw_generation_forecast = query_generation_forecast(
            ENTSOE_DOMAIN_MAPPINGS[zone_key], session, target_datetime=target_datetime
        )
    except Exception as e:
        raise ParserException(
            parser="ENTSOE.py",
            message=f"Failed to fetch generation forecast for {zone_key}",
            zone_key=zone_key,
        ) from e
    if raw_generation_forecast is None:
        raise ParserException(
            parser="ENTSOE.py",
            message=f"No generation forecast data found for {zone_key}",
            zone_key=zone_key,
        )
    parsed = parse_scalar(raw_generation_forecast, only_inBiddingZone_Domain=True)
    if parsed is None:
        raise ParserException(
            parser="ENTSOE.py",
            message=f"No generation forecast data found for {zone_key}",
            zone_key=zone_key,
        )

    generation_list = TotalProductionList(logger)
    for dt, dt_end, value in parsed:
        generation_list.append(
            zoneKey=zone_key,
            datetime=dt,
            end_datetime=dt_end,
            source=SOURCE,
            value=value,
            sourceType=EventSourceType.forecasted,
        )
    return generation_list.to_list()


# ------------------- #
#  Consumption
# ------------------- #


@refetch_frequency(DEFAULT_LOOKBACK_HOURS_REALTIME)
def fetch_consumption(
    zone_key: ZoneKey,
    session: Session | None = None,
    target_datetime: datetime | None = None,
    logger: Logger = getLogger(__name__),
):
    """Gets consumption for a specified zone."""
    session = session or Session()
    try:
        raw_consumption = query_consumption(
            ENTSOE_DOMAIN_MAPPINGS[zone_key], session, target_datetime=target_datetime
        )
    except Exception as e:
        raise ParserException(
            parser="ENTSOE.py",
            message=f"Failed to fetch consumption for {zone_key}",
            zone_key=zone_key,
        ) from e
    if raw_consumption is None:
        raise ParserException(
            parser="ENTSOE.py",
            message=f"No consumption data found for {zone_key}",
            zone_key=zone_key,
        )
    parsed = parse_scalar(raw_consumption, only_outBiddingZone_Domain=True)
    if parsed is None:
        raise ParserException(
            parser="ENTSOE.py",
            message=f"No consumption data found for {zone_key}",
            zone_key=zone_key,
        )

    consumption_list = TotalConsumptionList(logger)
    for dt, dt_end, value in parsed:
        consumption_list.append(
            zoneKey=zone_key,
            datetime=dt,
            end_datetime=dt_end,
            source=SOURCE,
            consumption=value,
            sourceType=EventSourceType.measured,
        )
    return consumption_list.to_list()


@refetch_frequency(timedelta(days=1))
def fetch_consumption_forecast(
    zone_key: ZoneKey,
    session: Session | None = None,
    target_datetime: datetime | None = None,
    logger: Logger = getLogger(__name__),
) -> list:
    """Gets consumption forecast for specified zone."""
    session = session or Session()
    try:
        raw_consumption = query_consumption_forecast(
            ENTSOE_DOMAIN_MAPPINGS[zone_key], session, target_datetime=target_datetime
        )
    except Exception as e:
        raise ParserException(
            parser="ENTSOE.py",
            message=f"Failed to fetch consumption forecast for {zone_key}",
            zone_key=zone_key,
        ) from e
    if raw_consumption is None:
        raise ParserException(
            parser="ENTSOE.py",
            message=f"No consumption forecast data found for {zone_key}",
            zone_key=zone_key,
        )
    parsed = parse_scalar(raw_consumption, only_outBiddingZone_Domain=True)
    if parsed is None:
        raise ParserException(
            parser="ENTSOE.py",
            message=f"No consumption forecast data found for {zone_key}",
            zone_key=zone_key,
        )

    consumption_list = TotalConsumptionList(logger)
    for dt, dt_end, value in parsed:
        consumption_list.append(
            zoneKey=zone_key,
            datetime=dt,
            end_datetime=dt_end,
            source=SOURCE,
            consumption=value,
            sourceType=EventSourceType.forecasted,
        )
    return consumption_list.to_list()


def _fetch_wind_solar_forecasts(
    zone_key: ZoneKey,
    forecast_type: EntsoeTypeEnum,
    session: Session,
    target_datetime: datetime | None,
    logger: Logger,
) -> ProductionBreakdownList:
    """Shared logic for the 3 type-specific wind/solar forecast fetchers."""
    label = forecast_type.name.lower().replace("_", "-")
    try:
        raw_forecast = query_wind_solar_production_forecast(
            ENTSOE_DOMAIN_MAPPINGS[zone_key],
            session,
            forecast_type,
            target_datetime=target_datetime,
        )
    except Exception as e:
        raise ParserException(
            parser="ENTSOE.py",
            message=f"Failed to fetch {label} wind and solar forecast for {zone_key}",
            zone_key=zone_key,
        ) from e
    if raw_forecast is None:
        raise ParserException(
            parser="ENTSOE.py",
            message=f"No {label} wind and solar forecast data found for {zone_key}",
            zone_key=zone_key,
        )
    return parse_production(raw_forecast, logger, zone_key, forecasted=True)


@refetch_frequency(timedelta(days=1))
def fetch_wind_solar_forecasts(
    zone_key: ZoneKey,
    session: Session | None = None,
    target_datetime: datetime | None = None,
    logger: Logger = getLogger(__name__),
) -> list:
    """
    Gets values and corresponding datetimes for all production types in the specified zone.
    """
    session = session or Session()
    forecast_breakdown_list = ProductionBreakdownList(logger)
    # Order matters: later types override earlier ones at matching datetimes
    # (intraday overrides day-ahead, current overrides intraday).
    for forecast_type in [
        EntsoeTypeEnum.DAY_AHEAD,
        EntsoeTypeEnum.INTRADAY,
        EntsoeTypeEnum.CURRENT,
    ]:
        try:
            per_type = _fetch_wind_solar_forecasts(
                zone_key, forecast_type, session, target_datetime, logger
            )
        except ParserException as e:
            logger.error(
                f"Failed to fetch {forecast_type.name} wind and solar forecast for {zone_key}: {e}",
                extra={"zone_key": zone_key},
            )
            continue

        forecast_breakdown_list = ProductionBreakdownList.update_production_breakdowns(
            forecast_breakdown_list,
            per_type,
            logger,
        )
    if len(forecast_breakdown_list) == 0:
        raise ParserException(
            parser="ENTSOE.py",
            message=f"No wind and solar forecast data found for {zone_key}",
            zone_key=zone_key,
        )
    return forecast_breakdown_list.to_list()


@refetch_frequency(timedelta(days=1))
def fetch_wind_solar_forecasts_day_ahead(
    zone_key: ZoneKey,
    session: Session | None = None,
    target_datetime: datetime | None = None,
    logger: Logger = getLogger(__name__),
) -> list:
    return _fetch_wind_solar_forecasts(
        zone_key,
        EntsoeTypeEnum.DAY_AHEAD,
        session or Session(),
        target_datetime,
        logger,
    ).to_list()


@refetch_frequency(timedelta(days=1))
def fetch_wind_solar_forecasts_intraday(
    zone_key: ZoneKey,
    session: Session | None = None,
    target_datetime: datetime | None = None,
    logger: Logger = getLogger(__name__),
) -> list:
    return _fetch_wind_solar_forecasts(
        zone_key,
        EntsoeTypeEnum.INTRADAY,
        session or Session(),
        target_datetime,
        logger,
    ).to_list()


@refetch_frequency(timedelta(days=1))
def fetch_wind_solar_forecasts_current(
    zone_key: ZoneKey,
    session: Session | None = None,
    target_datetime: datetime | None = None,
    logger: Logger = getLogger(__name__),
) -> list:
    return _fetch_wind_solar_forecasts(
        zone_key,
        EntsoeTypeEnum.CURRENT,
        session or Session(),
        target_datetime,
        logger,
    ).to_list()


def _query_forecast_transfer_capacity_both_directions(
    domain_a: str,
    domain_b: str,
    forecast_type: EntsoeTypeEnum,
    session: Session,
    target_datetime: datetime | None,
    sorted_zone_keys: ZoneKey,
    logger: Logger,
) -> tuple[str, str]:
    """Query A61 for both directions of one domain pair, retrying on failure.

    Returns `(raw_export, raw_import)` where "export" is the `domain_a` →
    `domain_b` flow, i.e. the first-to-second direction of `sorted_zone_keys`.
    """
    raw_export: str | None = None
    raw_import: str | None = None
    max_retries = 5

    for attempt in range(1, max_retries + 1):
        if raw_export is None:
            raw_export = query_forecast_transfer_capacity(
                domain_b,
                domain_a,
                session,
                forecast_type,
                target_datetime=target_datetime,
                logger=logger,
            )
        if raw_import is None:
            raw_import = query_forecast_transfer_capacity(
                domain_a,
                domain_b,
                session,
                forecast_type,
                target_datetime=target_datetime,
                logger=logger,
            )

        if raw_export is not None and raw_import is not None:
            break

        if attempt < max_retries:
            logger.info(
                f"Attempt {attempt}/{max_retries} for {sorted_zone_keys} "
                f"{forecast_type}: export={'OK' if raw_export else 'MISSING'}, "
                f"import={'OK' if raw_import else 'MISSING'}. Retrying..."
            )

    if raw_export is None or raw_import is None:
        raise ParserException(
            parser="ENTSOE.py",
            message=(
                f"Failed to get both export and import exchange capacity forecast "
                f"data for {sorted_zone_keys} ({domain_a} <-> {domain_b}) after "
                f"{max_retries} attempts. "
                f"export={'OK' if raw_export else 'MISSING'}, "
                f"import={'OK' if raw_import else 'MISSING'}"
            ),
            zone_key=sorted_zone_keys,
        )

    return raw_export, raw_import


def _sum_forecast_transfer_capacities(
    per_pair: list[ForecastTransferCapacityList],
    sorted_zone_keys: ZoneKey,
    market_agreement_type: MarketAgreementType,
    logger: Logger,
) -> ForecastTransferCapacityList:
    """Sum capacities across the domain pairs of an aggregated border.

    Borders served by several interconnectors (e.g. FR-COR↔IT-SAR via the
    SACOAC and SACODC links) are published as one A61 document per link; the
    border's capacity is their total. Mirrors `ExchangeList.merge_exchanges`,
    which sums net flows for the same aggregated borders.
    """
    totals: dict[datetime, tuple[datetime | None, str, float | None, float | None]] = {}
    for capacities in per_pair:
        for event in capacities.events:
            end_datetime, source, export_cap, import_cap = totals.get(
                event.datetime, (event.end_datetime, event.source, None, None)
            )
            totals[event.datetime] = (
                # Keep the earliest end when links disagree on resolution, as
                # `ExchangeList.merge_exchanges` does: it is deterministic and
                # the finest resolution cannot overlap the next merged point.
                _min_optional(end_datetime, event.end_datetime),
                source,
                _add_optional(export_cap, event.capacityExport),
                _add_optional(import_cap, event.capacityImport),
            )

    summed = ForecastTransferCapacityList(logger)
    for dt in sorted(totals):
        end_datetime, source, export_cap, import_cap = totals[dt]
        summed.append(
            zoneKey=sorted_zone_keys,
            datetime=dt,
            end_datetime=end_datetime,
            source=source,
            capacityExport=export_cap,
            capacityImport=import_cap,
            marketAgreementType=market_agreement_type,
        )
    return summed


def _add_optional(a: float | None, b: float | None) -> float | None:
    """Sum two capacities, treating a missing value as absent rather than zero."""
    if a is None:
        return b
    if b is None:
        return a
    return a + b


def _min_optional(a: datetime | None, b: datetime | None) -> datetime | None:
    """Earliest of two end datetimes, ignoring missing values."""
    if a is None:
        return b
    if b is None:
        return a
    return min(a, b)


def _fetch_forecast_transfer_capacity(
    zone_key1: ZoneKey,
    zone_key2: ZoneKey,
    forecast_type: EntsoeTypeEnum,
    session: Session,
    target_datetime: datetime | None,
    logger: Logger,
) -> list[dict]:
    """Shared logic for all 3 type-specific fetch functions."""
    zone_a, zone_b = sorted([zone_key1, zone_key2])
    sorted_zone_keys = ZoneKey(f"{zone_a}->{zone_b}")
    # A61 is published per bidding zone, so a number of borders are only
    # available under a domain that differs from the zone's own EIC code — e.g.
    # DE->DK-DK1 is published on DE-LU (10Y1001A1001A82H), not on the DE
    # country domain (10Y1001A1001A83F). Resolve through the shared lookup
    # chain instead of indexing ENTSOE_DOMAIN_MAPPINGS directly. Passing the
    # sorted zones keeps the returned pairs ordered (zone_a, zone_b), which the
    # export/import direction below depends on.
    domain_pairs = _resolve_exchange_domain_pairs(zone_a, zone_b, target_datetime)

    # `EntsoeTypeEnum` values are ENTSOE wire codes (A01, A02) used in URL
    # params; `MarketAgreementType` values are the DB-friendly discriminator
    # names. Convert by matching enum names, as the scheduled-exchange path
    # does. Raises KeyError loudly if an unsupported forecast_type ever reaches
    # here (e.g. INTRADAY, which is not a transfer-capacity contract type).
    market_agreement_type = MarketAgreementType[forecast_type.name]

    per_pair: list[ForecastTransferCapacityList] = []
    for domain_a, domain_b in domain_pairs:
        raw_export, raw_import = _query_forecast_transfer_capacity_both_directions(
            domain_a,
            domain_b,
            forecast_type,
            session,
            target_datetime,
            sorted_zone_keys,
            logger,
        )
        export_list = parse_forecast_transfer_capacity(
            raw_export,
            sorted_zone_keys=sorted_zone_keys,
            market_agreement_type=market_agreement_type,
            logger=logger,
            direction="export",
        )
        import_list = parse_forecast_transfer_capacity(
            raw_import,
            sorted_zone_keys=sorted_zone_keys,
            market_agreement_type=market_agreement_type,
            logger=logger,
            direction="import",
        )
        per_pair.append(
            _merge_forecast_transfer_capacities(
                export_list, import_list, market_agreement_type, logger
            )
        )

    if len(per_pair) == 1:
        return per_pair[0].to_list()
    return _sum_forecast_transfer_capacities(
        per_pair, sorted_zone_keys, market_agreement_type, logger
    ).to_list()


@refetch_frequency(timedelta(days=2))
def fetch_exchange_capacity_forecasts_day_ahead(
    zone_key1: ZoneKey,
    zone_key2: ZoneKey,
    session: Session | None = None,
    target_datetime: datetime | None = None,
    logger: Logger = getLogger(__name__),
) -> list[dict]:
    """Gets day-ahead exchange capacity forecast between two zones for both directions."""
    return _fetch_forecast_transfer_capacity(
        zone_key1,
        zone_key2,
        EntsoeTypeEnum.DAY_AHEAD,
        session or Session(),
        target_datetime,
        logger,
    )


@refetch_frequency(timedelta(days=7))
def fetch_exchange_capacity_forecasts_week_ahead(
    zone_key1: ZoneKey,
    zone_key2: ZoneKey,
    session: Session | None = None,
    target_datetime: datetime | None = None,
    logger: Logger = getLogger(__name__),
) -> list[dict]:
    """Gets week-ahead exchange capacity forecast between two zones for both directions."""
    return _fetch_forecast_transfer_capacity(
        zone_key1,
        zone_key2,
        EntsoeTypeEnum.WEEK_AHEAD,
        session or Session(),
        target_datetime,
        logger,
    )


@refetch_frequency(timedelta(days=7))
def fetch_exchange_capacity_forecasts_month_ahead(
    zone_key1: ZoneKey,
    zone_key2: ZoneKey,
    session: Session | None = None,
    target_datetime: datetime | None = None,
    logger: Logger = getLogger(__name__),
) -> list[dict]:
    """Gets month-ahead exchange capacity forecast between two zones for both directions."""
    return _fetch_forecast_transfer_capacity(
        zone_key1,
        zone_key2,
        EntsoeTypeEnum.MONTH_AHEAD,
        session or Session(),
        target_datetime,
        logger,
    )


if __name__ == "__main__":
    print(fetch_exchange_capacity_forecasts_day_ahead(ZoneKey("PL"), ZoneKey("SE-SE4")))
