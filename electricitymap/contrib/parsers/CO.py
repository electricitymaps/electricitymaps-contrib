#!/usr/bin/env python3
from collections import defaultdict
from datetime import date as Date
from datetime import datetime, timedelta
from logging import Logger, getLogger
from typing import Any
from zoneinfo import ZoneInfo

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

# Live consumption comes from the 5-minute demand of the current day shown on
# https://www.xm.com.co/consumo/demanda-en-tiempo-real. Its host only resolves
# from Colombia.
CO_DEMAND_URL = "https://serviciosfacturacion.xm.com.co/XM.Portal.Indicadores/api/Operacion/DemandaTiempoReal"

ZONE_INFO = ZoneInfo("America/Bogota")  # UTC-5

# Everything else comes from SIMEM, XM's open data platform:
# https://www.simem.co/backend-files/api/datos-publicos takes a datasetId and a
# date range, and returns its records. Days are published ~3 days later (demand
# ~5 days), so live fetches return the newest published day.
SIMEM_URL = "https://www.simem.co/backend-files/api/datos-publicos"
XM_DELAY_MIN = 2
XM_DELAY_MAX = 5
SIMEM_GENERATION = "055A4D"  # Generación real: hourly, per plant, in kWh
SIMEM_PRICE = "EC6945"  # Precio de bolsa: hourly, in COP/kWh
SIMEM_DEMAND = "14fabb"  # Demanda real: hourly, per retailer and market, in kWh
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
def fetch_consumption(
    zone_key: ZoneKey = ZoneKey("CO"),
    session: Session | None = None,
    target_datetime: datetime | None = None,
    logger: Logger = getLogger(__name__),
) -> list[dict[str, Any]]:
    session = session or Session()
    if target_datetime is None:
        return _fetch_live_consumption(zone_key, session, logger)

    session = mount_retry(session, SIMEM_RETRY)
    _, rows = _fetch_newest(
        session, SIMEM_DEMAND, _days(target_datetime), zone_key, "consumption"
    )
    demand: defaultdict[str, float] = defaultdict(float)
    for row in _latest_versions(rows, "CodigoSICAgente", "TipoMercado", "FechaHora"):
        # kWh over the hour starting at FechaHora, i.e. its average power in kW.
        demand[row["FechaHora"]] += (row["Valor"] or 0) / 1000

    consumption_list = TotalConsumptionList(logger)
    for hour, value in sorted(demand.items()):
        consumption_list.append(
            zoneKey=zone_key,
            datetime=datetime.fromisoformat(hour).replace(tzinfo=ZONE_INFO),
            consumption=round(value, 3),
            source="xm.com.co",
        )
    return consumption_list.to_list()


@use_proxy(country_code="CO")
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


@refetch_frequency(timedelta(days=1))
def fetch_production(
    zone_key: ZoneKey = ZoneKey("CO"),
    session: Session | None = None,
    target_datetime: datetime | None = None,
    logger: Logger = getLogger(__name__),
) -> list[dict[str, Any]]:
    """Hourly production of the newest published day, or of the target day."""
    session = mount_retry(session or Session(), SIMEM_RETRY)
    day, generation = _fetch_newest(
        session, SIMEM_GENERATION, _days(target_datetime), zone_key, "production"
    )
    modes = _plant_modes(session, day, logger)

    production: defaultdict[str, defaultdict[str, float]] = defaultdict(
        lambda: defaultdict(float)
    )
    for row in _latest_versions(generation, "CodigoPlanta", "FechaHora"):
        mode = modes.get(row["CodigoPlanta"], "unknown")
        # kWh over the hour starting at FechaHora, i.e. its average power in kW.
        production[row["FechaHora"]][mode] += (row["Valor"] or 0) / 1000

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


def _days(target_datetime: datetime | None) -> list[Date]:
    """The target day, or the days that may be the newest published one."""
    if target_datetime is not None:
        return [target_datetime.astimezone(ZONE_INFO).date()]
    today = datetime.now(ZONE_INFO).date()
    return [today - timedelta(days=n) for n in range(XM_DELAY_MIN, XM_DELAY_MAX + 1)]


def _fetch_newest(
    session: Session, dataset_id: str, days: list[Date], zone_key: ZoneKey, what: str
) -> tuple[Date, list[dict[str, Any]]]:
    """The first of `days` with records in the dataset, and its records."""
    for day in days:
        rows = _fetch_simem(session, dataset_id, day, day)
        if rows:
            return day, rows
    raise ParserException(
        parser="CO", message=f"{days[0]}: no {what} data available", zone_key=zone_key
    )


def _latest_versions(rows: list[dict[str, Any]], *keys: str) -> list[dict[str, Any]]:
    """Settlements are republished as new versions, all returned together: keeps
    the latest version of the rows with the same `keys`."""
    latest: dict[tuple, dict[str, Any]] = {}
    for row in rows:
        key = tuple(row[k] for k in keys)
        if key not in latest or _version_rank(row["Version"]) > _version_rank(
            latest[key]["Version"]
        ):
            latest[key] = row
    return list(latest.values())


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
def fetch_price(
    zone_key: ZoneKey = ZoneKey("CO"),
    session: Session | None = None,
    target_datetime: datetime | None = None,
    logger: Logger = getLogger(__name__),
) -> list[dict[str, Any]]:
    """Hourly national spot price of the newest published day, or of the target day."""
    session = mount_retry(session or Session(), SIMEM_RETRY)
    _, rows = _fetch_newest(
        session, SIMEM_PRICE, _days(target_datetime), zone_key, "price"
    )
    # The dataset also has the prices of international (PB_Int) and Ecuador (PB_Tie)
    # transactions.
    national = [row for row in rows if row["CodigoVariable"] == "PB_Nal"]

    price_list = PriceList(logger)
    for row in sorted(
        _latest_versions(national, "FechaHora"), key=lambda r: r["FechaHora"]
    ):
        price_list.append(
            zoneKey=zone_key,
            datetime=datetime.fromisoformat(row["FechaHora"]).replace(tzinfo=ZONE_INFO),
            currency="COP",
            price=row["Valor"],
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
