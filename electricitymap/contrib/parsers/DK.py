from datetime import UTC, datetime, timedelta
from itertools import groupby
from json import dumps
from logging import Logger, getLogger
from operator import itemgetter
from threading import Lock
from time import monotonic
from typing import Any

from requests import Response, Session

from electricitymap.contrib.lib.models.event_lists import (
    ExchangeList,
    ProductionBreakdownList,
)
from electricitymap.contrib.lib.models.events import EventSourceType, ProductionMix
from electricitymap.contrib.parsers.lib.config import refetch_frequency
from electricitymap.contrib.parsers.lib.exceptions import ParserException
from electricitymap.contrib.parsers.lib.session import mount_retry
from electricitymap.contrib.types import ZoneKey

EXCHANGE_MAPPING = {
    "DE->DK-DK1": {"id": "ExchangeGermany", "direction": 1, "priceArea": "DK1"},
    "DE->DK-DK2": {"id": "ExchangeGermany", "direction": 1, "priceArea": "DK2"},
    "DK-DK1->DK-DK2": {"id": "ExchangeGreatBelt", "direction": -1, "priceArea": "DK1"},
    "DK-DK1->NL": {"id": "ExchangeNetherlands", "direction": -1, "priceArea": "DK1"},
    "DK-DK1->NO-NO2": {"id": "ExchangeNorway", "direction": -1, "priceArea": "DK1"},
    "DK-DK1->SE-SE3": {"id": "ExchangeSweden", "direction": -1, "priceArea": "DK1"},
    "DK-DK2->SE-SE4": {"id": "ExchangeSweden", "direction": -1, "priceArea": "DK2"},
}

FORCAST_PARSE_MAPPING = {
    "Offshore Wind": "wind",
    "Onshore Wind": "wind",
    "Solar": "solar",
}

FORCAST_AREA_MAPPING = {
    "DK-DK1": "DK1",
    "DK-DK2": "DK2",
}

EXCHANGE_URL = "https://api.energidataservice.dk/dataset/ElectricityProdex5MinRealtime"
FORECAST_URL = "https://api.energidataservice.dk/dataset/Forecasts_5Min"

SOURCE = "energidataservice.dk"

# Both datasets are sampled every 5 minutes, as encoded in their `Minutes5UTC`
# timestamp column. The API exposes no explicit interval end, so reconstruct it
# from this schema-implied resolution: end = start + RESOLUTION.
RESOLUTION = timedelta(minutes=5)

# Hourly production per mode, the only Energinet dataset splitting thermal by fuel.
# It is preferred over ENTSO-E, whose DK fuel split diverges from Energinet's
# metered settlement data.
PRODUCTION_URL = "https://api.energidataservice.dk/dataset/GenerationProdTypeExchange"
PRODUCTION_LOOKBACK = timedelta(hours=72)
PRODUCTION_REFETCH_WINDOW = timedelta(days=90)
PRODUCTION_RESOLUTION = timedelta(hours=1)
# Energinet accepts about one production request per IP every two minutes, and answers
# 429 to the others, so both zones share one response. It is kept for several of these
# periods, for a zone still to find it after other windows waited out the rate limit.
PRODUCTION_CACHE_DURATION = timedelta(minutes=15)
# Energinet usually answers in about a second, but can leave a request hanging, which
# would block every call waiting for its response.
PRODUCTION_TIMEOUT = timedelta(seconds=30)
# Self-consumed solar (SolarPowerSelfCon) is left out, as it is behind the meter.
PRODUCTION_MODE_MAPPING = {
    "OffshoreWindPower": "wind",
    "OnshoreWindPower": "wind",
    "SolarPower": "solar",
    "HydroPower": "hydro",
    "Biomass": "biomass",
    "Biogas": "biomass",
    "Waste": "biomass",
    "FossilGas": "gas",
    "FossilOil": "oil",
    "FossilHardCoal": "coal",
}


def fetch_data(
    zone_key: ZoneKey,
    session: Session | None,
    target_datetime: datetime | None,
    logger: Logger,
    is_forecast: bool = False,
) -> dict:
    """
    Helper function to fetch data from the API.
    """
    ses = session or Session()

    if target_datetime and target_datetime.tzinfo:
        # Data source doesn't support timezone aware
        # datetimes.
        target_datetime = target_datetime.replace(tzinfo=None)

    price_area = (
        FORCAST_AREA_MAPPING[zone_key]
        if is_forecast
        else EXCHANGE_MAPPING[zone_key]["priceArea"]
    )

    params = {
        "limit": 3000 if is_forecast else 500,
        "filter": '{"PriceArea":"DK1"}'
        if price_area == "DK1"
        else '{"PriceArea":"DK2"}',
        "start": target_datetime.strftime("%Y-%m-%d") if target_datetime else None,
        "end": (target_datetime + timedelta(days=1)).strftime("%Y-%m-%d")
        if target_datetime
        else None,
    }
    response: Response = ses.get(
        FORECAST_URL if is_forecast else EXCHANGE_URL,
        params=params,
    )
    target_date = target_datetime.date() if target_datetime else datetime.now().date()
    data_type = "forecast" if is_forecast else "exchange"
    if response.ok:
        data = response.json()
        if data["total"] == 0:
            raise ParserException(
                parser="DK.py",
                zone_key=zone_key,
                message=f"No {data_type} data was returned for {target_date}",
            )

        else:
            return data
    else:
        raise ParserException(
            parser="DK.py",
            zone_key=zone_key,
            message=f"No {data_type} data was returned for {target_date}",
        )


def flow(sorted_keys: ZoneKey, datapoint: dict) -> int | float | None:
    """
    Helper function to extract the net flow from a datapoint.
    """

    return (
        datapoint[EXCHANGE_MAPPING[sorted_keys]["id"]]
        * EXCHANGE_MAPPING[sorted_keys]["direction"]
        if datapoint[EXCHANGE_MAPPING[sorted_keys]["id"]] is not None
        else None
    )


@refetch_frequency(timedelta(days=1))
def fetch_exchange(
    zone_key1: ZoneKey,
    zone_key2: ZoneKey,
    session: Session = Session(),
    target_datetime: datetime | None = None,
    logger: Logger = getLogger(__name__),
) -> list[dict]:
    sorted_keys = ZoneKey("->".join(sorted([zone_key1, zone_key2])))
    if sorted_keys not in EXCHANGE_MAPPING:
        raise ParserException(
            "DK.py",
            "Only able to fetch data for exchanges that are connected to Denmark (DK-DK1, DK-DK2)",
            sorted_keys,
        )

    data = fetch_data(sorted_keys, session, target_datetime, logger)
    all_exchange_data = ExchangeList(logger)

    price_area = EXCHANGE_MAPPING[sorted_keys]["priceArea"]
    for datapoint in data["records"]:
        if datapoint["PriceArea"] != price_area:
            continue
        dt = datetime.fromisoformat(datapoint["Minutes5UTC"]).replace(tzinfo=UTC)
        all_exchange_data.append(
            zoneKey=sorted_keys,
            datetime=dt,
            end_datetime=dt + RESOLUTION,
            netFlow=flow(sorted_keys, datapoint),
            source=SOURCE,
        )
    return all_exchange_data.to_list()


@refetch_frequency(timedelta(days=1))
def fetch_wind_solar_forecasts(
    zone_key: ZoneKey,
    session: Session | None = None,
    target_datetime: datetime | None = None,
    logger: Logger = getLogger(__name__),
) -> list:
    if zone_key not in FORCAST_AREA_MAPPING:
        raise ParserException(
            "DK.py",
            f"Only able to fetch forecasts for zones: {list(FORCAST_AREA_MAPPING.keys())}",
            zone_key,
        )
    data = fetch_data(zone_key, session, target_datetime, logger, True)

    # Group data by datetime Minutes5UTC
    grouped_data = groupby(data["records"], key=itemgetter("Minutes5UTC"))

    forecast = ProductionBreakdownList(logger=logger)
    for date_time_str, group in grouped_data:
        date_time = datetime.fromisoformat(date_time_str).replace(tzinfo=UTC)
        productionMix = ProductionMix()
        for datapoint in group:
            productionMix.add_value(
                FORCAST_PARSE_MAPPING[datapoint["ForecastType"]],
                datapoint["ForecastCurrent"],
            )
        forecast.append(
            zoneKey=zone_key,
            production=productionMix,
            datetime=date_time,
            end_datetime=date_time + RESOLUTION,
            source=SOURCE,
            sourceType=EventSourceType.forecasted,
        )

    return forecast.to_list()


# (start, end) -> (time of the request, records of both price areas)
_production_cache: dict[tuple[str, str], tuple[float, list[dict[str, Any]]]] = {}
_production_lock = Lock()


def _fetch_production_records(
    session: Session, zone_key: ZoneKey, start: str, end: str
) -> list[dict[str, Any]]:
    """
    Returns the production records of both price areas between two dates, reusing a
    response younger than PRODUCTION_CACHE_DURATION. Failures are not reused.

    Requests are sent one at a time: while one waits out the rate limit, calls from
    other threads wait with it.
    """
    with _production_lock:
        now = monotonic()
        for key, (requested_at, _) in list(_production_cache.items()):
            if now - requested_at >= PRODUCTION_CACHE_DURATION.total_seconds():
                del _production_cache[key]

        if (start, end) not in _production_cache:
            response = session.get(
                PRODUCTION_URL,
                params={
                    "start": start,
                    "end": end,
                    "filter": dumps({"PriceArea": list(FORCAST_AREA_MAPPING.values())}),
                    "limit": 0,
                },
                timeout=PRODUCTION_TIMEOUT.total_seconds(),
            )
            if not response.ok:
                raise ParserException(
                    "DK.py",
                    f"Failed to fetch production from Energinet: [{response.status_code}] {response.text}",
                    zone_key,
                )
            _production_cache[start, end] = (monotonic(), response.json()["records"])
        return _production_cache[start, end][1]


@refetch_frequency(PRODUCTION_REFETCH_WINDOW)
def fetch_production(
    zone_key: ZoneKey,
    session: Session | None = None,
    target_datetime: datetime | None = None,
    logger: Logger = getLogger(__name__),
) -> list:
    """
    Fetches hourly production per mode from Energinet: the last PRODUCTION_LOOKBACK,
    or the PRODUCTION_REFETCH_WINDOW before `target_datetime` when it is given.

    Energinet publishes it about two hours behind, then revises it weeks later
    once settled against meter readings: past PRODUCTION_LOOKBACK, only a backfill
    picks up those revisions.

    Only calls with a `target_datetime` wait out the rate limit, which takes minutes.
    """
    if zone_key not in FORCAST_AREA_MAPPING:
        raise ParserException(
            "DK.py",
            f"Only able to fetch production for zones: {list(FORCAST_AREA_MAPPING.keys())}",
            zone_key,
        )
    session = session or Session()
    if target_datetime is None:
        target_datetime = datetime.now(UTC)
        window_start = target_datetime - PRODUCTION_LOOKBACK
    else:
        mount_retry(session)
        target_datetime = target_datetime.astimezone(UTC)
        window_start = target_datetime - PRODUCTION_REFETCH_WINDOW

    # The API reads start and end as Danish local time: pad them by a day and
    # filter on TimeUTC instead.
    records = _fetch_production_records(
        session,
        zone_key,
        start=(window_start - timedelta(days=1)).strftime("%Y-%m-%d"),
        end=(target_datetime + timedelta(days=1)).strftime("%Y-%m-%d"),
    )

    production_breakdowns = ProductionBreakdownList(logger)
    for record in records:
        if record["PriceArea"] != FORCAST_AREA_MAPPING[zone_key]:
            continue
        hour = datetime.fromisoformat(record["TimeUTC"]).replace(tzinfo=UTC)
        if not window_start <= hour < target_datetime:
            continue
        production_breakdowns.append(
            zoneKey=zone_key,
            datetime=hour,
            end_datetime=hour + PRODUCTION_RESOLUTION,
            production=_energinet_production_mix(record),
            source=SOURCE,
            sourceType=EventSourceType.measured,
        )

    production = production_breakdowns.to_list()
    if not production:
        raise ParserException(
            "DK.py",
            f"No production returned by Energinet before {target_datetime}",
            zone_key,
        )
    return production


def _energinet_production_mix(record: dict[str, Any]) -> ProductionMix:
    production = ProductionMix()
    for field, mode in PRODUCTION_MODE_MAPPING.items():
        if record[field] is not None:
            production.add_value(mode, record[field], correct_negative_with_zero=True)
    return production


if __name__ == "__main__":
    print("fetch_exchange(DK-DK1, DE) ->")
    print(fetch_exchange("DK-DK2", "SE-SE4"))

    print("fetch_forecasts(DK-DK1) ->")
    print(fetch_wind_solar_forecasts(ZoneKey("DK-DK1")))
