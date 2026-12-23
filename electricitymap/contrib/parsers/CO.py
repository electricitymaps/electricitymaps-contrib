#!/usr/bin/env python3
from collections import defaultdict
from datetime import date as Date
from datetime import datetime, timedelta
from logging import Logger, getLogger
from typing import Any
from zoneinfo import ZoneInfo

import pydataxm.pydataxm as pydataxm
from requests import Response, Session
from urllib3.util.retry import Retry

from electricitymap.contrib.config import ZoneKey
from electricitymap.contrib.lib.models.event_lists import (
    PriceList,
    ProductionBreakdownList,
    TotalConsumptionList,
)
from electricitymap.contrib.lib.models.events import ProductionMix
from electricitymap.contrib.parsers.lib.config import refetch_frequency, use_proxy
from electricitymap.contrib.parsers.lib.exceptions import ParserException
from electricitymap.contrib.parsers.lib.session import mount_retry

# The price and historical consumption parsers make use of a third
# party library called pydataxm, for details on what data is available, refer to
# https://github.com/EquipoAnaliticaXM/API_XM/?tab=readme-ov-file#variables-disponibles-para-consumir-en-la-api-xm.
#
# Note:
# - Currently there is a delay of two days for data to be made available via
#   this library.
# - Sometimes fetching data with start date / end date being the same day, you
#   can get a full month of days.
#
# Delay live production and price data fetches, as data isn't made available
# that quick when using the pydataxm library
XM_DELAY_MIN = 2
XM_DELAY_MAX = 5

# Fetching live consumption is done using another API currently, which as of
# 2023-02-11 provides demand data with 5-minute-granularity of the current day.
# For details, refer to https://www.xm.com.co/consumo/demanda-en-tiempo-real.
#
CO_DEMAND_URL = "https://serviciosfacturacion.xm.com.co/XM.Portal.Indicadores/api/Operacion/DemandaTiempoReal"

ZONE_INFO = ZoneInfo("America/Bogota")  # UTC-5

# Production comes from SIMEM, XM's open data platform:
# https://www.simem.co/backend-files/api/datos-publicos takes a datasetId and a
# date range, and returns its records. Days are published ~3 days later.
SIMEM_URL = "https://www.simem.co/backend-files/api/datos-publicos"
SIMEM_GENERATION = "055A4D"  # Generación real: hourly, per plant, in kWh
SIMEM_PLANTS = "E17D25"  # Daily generation per plant, with its TipoGeneracion
SIMEM_FUELS = "AA7064"  # Monthly heat rates of thermal plants, with their fuels
SETTLEMENT_VERSIONS = ("TX1", "TX2", "TXR", "TXF")
# SIMEM reads are POST requests, so allow retrying those.
SIMEM_RETRY = Retry(
    total=3,
    backoff_factor=2,
    status_forcelist=[429, 500, 502, 503, 504],
    allowed_methods=["POST"],
)

GENERATION_TYPE_MAPPING = {
    "Hidraulica": "hydro",
    "Solar": "solar",
    "Eolica": "wind",
    # Sugar mills burning bagasse.
    "Cogenerador": "biomass",
}
FUEL_MAPPING = {
    "CARBON": "coal",
    "GAS": "gas",
    "GAS NI": "gas",  # imported natural gas
    "ACPM": "oil",  # diesel
    "COMBUSTOLEO": "oil",  # fuel oil
    "CRUDO": "oil",
    "GLP": "oil",
    "GAS LICUADO PETROLEO": "oil",
    "MDMA": "oil",  # marine diesel
    "MEZCLA DIESEL MAR - FUEL OIL (ACPM O COMBUSTOLEO)": "oil",
    "QUEROSENE": "oil",
}
FUEL_PRIORITY = ("oil", "coal", "gas")


@refetch_frequency(timedelta(days=1))
@use_proxy(country_code="CO", monkeypatch_for_pydataxm=True)
def fetch_consumption(
    zone_key: ZoneKey = ZoneKey("CO"),
    session: Session | None = None,
    target_datetime: datetime | None = None,
    logger: Logger = getLogger(__name__),
) -> list[dict[str, Any]]:
    if target_datetime is None:
        session = session or Session()
        return _fetch_live_consumption(zone_key, session, logger)
    else:
        target_datetime = target_datetime.astimezone(ZONE_INFO)
        return _fetch_historical_consumption(zone_key, target_datetime, logger)


def _fetch_live_consumption(
    zone_key: ZoneKey,
    session: Session,
    logger: Logger,
) -> list[dict[str, Any]]:
    response: Response = session.get(CO_DEMAND_URL, verify=False)
    response.raise_for_status()

    demand_data = response.json()["Variables"][0]["Datos"]
    demand_list = TotalConsumptionList(logger)
    for datapoint in demand_data:
        dt_string = datapoint["Fecha"]
        # TODO: Remove the truncation of sub-seconds when we run on Python 3.11
        #       or above and fromisoformat can parse such strings
        if dt_string.find(".") != -1:
            dt_string = dt_string[: dt_string.find(".")]
        dt = datetime.fromisoformat(dt_string).replace(tzinfo=ZONE_INFO)

        demand_list.append(
            zoneKey=zone_key,
            datetime=dt,
            consumption=round(datapoint["Valor"], 1),
            source="xm.com.co",
        )
    return demand_list.to_list()


def _fetch_historical_consumption(
    zone_key: ZoneKey,
    target_datetime: datetime,
    logger: Logger,
) -> list[dict[str, Any]]:
    api_client = pydataxm.ReadDB()
    target_date = target_datetime.date()

    # get system demand
    df_cons = api_client.request_data("DemaReal", "Sistema", target_date, target_date)
    if df_cons.empty:
        raise ParserException(
            parser="CO",
            message=f"{target_datetime} : no consumption data available",
            zone_key=zone_key,
        )

    # preserve the date column as the index
    df_cons = df_cons.set_index("Date")

    # filter out column of relevance: hour
    df_cons = df_cons[[c for c in df_cons.columns if "Hour" in c]]

    consumption_list = TotalConsumptionList(logger)
    for date, df in df_cons.groupby("Date"):
        for hour_col in df.columns:
            consumption = float(df[hour_col]) / 1000

            # hour_col is "Values_Hour01" to "Values_Hour24"
            hour = int(hour_col[-2:]) - 1
            dt = date.to_pydatetime().replace(hour=hour).replace(tzinfo=ZONE_INFO)

            consumption_list.append(
                zoneKey=zone_key,
                datetime=dt,
                consumption=consumption,
                source="xm.com.co",
            )
    return consumption_list.to_list()


@refetch_frequency(timedelta(days=1))
def fetch_production(
    zone_key: ZoneKey = ZoneKey("CO"),
    session: Session | None = None,
    target_datetime: datetime | None = None,
    logger: Logger = getLogger(__name__),
) -> list[dict[str, Any]]:
    """Hourly production of the newest published day, or of the target day."""
    session = mount_retry(session or Session(), SIMEM_RETRY)
    if target_datetime is None:
        today = datetime.now(ZONE_INFO).date()
        days = [
            today - timedelta(days=n) for n in range(XM_DELAY_MIN, XM_DELAY_MAX + 1)
        ]
    else:
        days = [target_datetime.astimezone(ZONE_INFO).date()]

    for day in days:
        generation = _fetch_simem(session, SIMEM_GENERATION, day, day)
        if generation:
            break
    else:
        raise ParserException(
            parser="CO",
            message=f"{days[0]}: no production data available",
            zone_key=zone_key,
        )

    modes = _plant_modes(session, day, logger)
    # Settlements are republished as new versions, all returned together: keep the
    # latest one of each plant and hour.
    latest: dict[tuple[str, str], dict[str, Any]] = {}
    for row in generation:
        key = (row["CodigoPlanta"], row["FechaHora"])
        if key not in latest or _version_rank(row["Version"]) > _version_rank(
            latest[key]["Version"]
        ):
            latest[key] = row

    production: defaultdict[str, defaultdict[str, float]] = defaultdict(
        lambda: defaultdict(float)
    )
    for (plant, hour), row in latest.items():
        # kWh over the hour starting at FechaHora, i.e. its average power in kW.
        production[hour][modes.get(plant, "unknown")] += (row["Valor"] or 0) / 1000

    production_list = ProductionBreakdownList(logger)
    for hour, mix in sorted(production.items()):
        production_list.append(
            zoneKey=zone_key,
            datetime=datetime.fromisoformat(hour).replace(tzinfo=ZONE_INFO),
            production=ProductionMix(
                **{mode: round(value, 3) for mode, value in mix.items()}
            ),
            source="xm.com.co",
        )
    return production_list.to_list()


def _fetch_simem(
    session: Session, dataset_id: str, start: Date, end: Date
) -> list[dict[str, Any]]:
    response = session.post(
        SIMEM_URL,
        params={"startDate": start, "endDate": end, "datasetId": dataset_id},
    )
    response.raise_for_status()
    return response.json()


def _version_rank(version: str) -> int:
    # TX1, TX2, TXR and TXF are published within ~40 days, later revisions are
    # numbered on from TX3.
    if version in SETTLEMENT_VERSIONS:
        return SETTLEMENT_VERSIONS.index(version)
    return len(SETTLEMENT_VERSIONS) + int(version.removeprefix("TX"))


def _plant_modes(session: Session, day: Date, logger: Logger) -> dict[str, str]:
    """Production mode of each plant on `day`."""
    # Fuels of thermal plants, from the heat rates XM publishes for each month, a
    # month or so later. Plants missing from them are left unknown.
    fuels: defaultdict[str, set[str]] = defaultdict(set)
    latest_month: dict[str, str] = {}
    for row in _fetch_simem(session, SIMEM_FUELS, day - timedelta(days=92), day):
        plant, month = row["CodigoPlanta"], row["FechaInicio"]
        if month > latest_month.get(plant, ""):
            latest_month[plant] = month
            fuels[plant] = set()
        if month == latest_month[plant]:
            fuels[plant].add(row["TipoCombustible"])

    modes = {}
    unknown = set()
    for row in _fetch_simem(session, SIMEM_PLANTS, day, day):
        plant, kind = row["CodigoPlanta"], row["TipoGeneracion"]
        if kind == "Termica":
            unknown |= fuels[plant] - FUEL_MAPPING.keys()
            plant_modes = {FUEL_MAPPING[f] for f in fuels[plant] if f in FUEL_MAPPING}
            # Plants that can run on gas or a liquid fuel are listed under the
            # liquid fuel in XM's own list of resources.
            modes[plant] = min(plant_modes, key=FUEL_PRIORITY.index, default="unknown")
        elif kind in GENERATION_TYPE_MAPPING:
            modes[plant] = GENERATION_TYPE_MAPPING[kind]
        else:
            unknown.add(kind)
    for kind in sorted(unknown):
        logger.warning(
            f"Unknown CO generation type or fuel {kind!r}, mapped to unknown"
        )
    return modes


@refetch_frequency(timedelta(days=1))
@use_proxy(country_code="CO", monkeypatch_for_pydataxm=True)
def fetch_price(
    zone_key: ZoneKey = ZoneKey("CO"),
    session: Session | None = None,
    target_datetime: datetime | None = None,
    logger: Logger = getLogger(__name__),
) -> list[dict[str, Any]]:
    if target_datetime is None:
        target_datetime = datetime.now(ZONE_INFO)
        target_date_range = [
            target_datetime.date() - timedelta(days=days)
            for days in range(XM_DELAY_MIN, XM_DELAY_MAX + 1)
        ]
    else:
        target_datetime = target_datetime.astimezone(ZONE_INFO)
        target_date_range = [target_datetime.date()]

    api_client = pydataxm.ReadDB()
    for date in target_date_range:
        df_price = api_client.request_data("PrecBolsNaci", "Sistema", date, date)
        if df_price.empty:
            continue
        break
    if df_price.empty:
        raise ParserException(
            parser="CO",
            message=f"{target_datetime}: no price data available",
            zone_key=zone_key,
        )

    # preserve the date column as the index
    df_price = df_price.set_index("Date")

    # filter out column of relevance: hour
    df_price = df_price[[c for c in df_price.columns if "Hour" in c]]

    price_list = PriceList(logger)
    for date, df in df_price.groupby("Date"):
        for hour_col in df.columns:
            price = float(df[hour_col])

            # hour_col is "Values_Hour01" to "Values_Hour24"
            hour = int(hour_col[-2:]) - 1
            dt = date.to_pydatetime().replace(hour=hour).replace(tzinfo=ZONE_INFO)

            price_list.append(
                zoneKey=zone_key,
                datetime=dt,
                currency="COP",
                price=price,
                source="xm.com.co",
            )
    return price_list.to_list()


if __name__ == "__main__":
    print("fetch_consumption() ->")
    print(fetch_consumption())

    print("fetch_production() ->")
    print(fetch_production())

    print("fetch_price() ->")
    print(fetch_price())

    dt = datetime.fromisoformat("2025-01-01T00:00:00-05:00")
    print("fetch_production(target_datetime=...) ->")
    print(fetch_production(target_datetime=dt))

    print("fetch_price(target_datetime=...) ->")
    print(fetch_price(target_datetime=dt))

    print("fetch_consumption(target_datetime=...) ->")
    print(fetch_consumption(target_datetime=dt))
