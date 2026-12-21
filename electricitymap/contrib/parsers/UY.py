#!/usr/bin/python3

import io
import re
from datetime import datetime, timedelta
from logging import Logger, getLogger
from zoneinfo import ZoneInfo

import openpyxl
import pandas as pd

# BeautifulSoup is used to parse HTML to get information
from bs4 import BeautifulSoup
from requests import RequestException, Session

from electricitymap.contrib.config.constants import PRODUCTION_MODES
from electricitymap.contrib.lib.models.event_lists import (
    ExchangeList,
    PriceList,
    ProductionBreakdownList,
    TotalConsumptionList,
)
from electricitymap.contrib.lib.models.events import EventSourceType, ProductionMix
from electricitymap.contrib.parsers.lib.config import refetch_frequency
from electricitymap.contrib.parsers.lib.exceptions import ParserException
from electricitymap.contrib.types import ZoneKey

UY_TZ = ZoneInfo("America/Montevideo")
UY_SOURCE = "pronos.adme.com.uy"

ADME_URL = "https://pronos.adme.com.uy/gpf.php?fecha_ini="
# Loading this page makes ADME generate the wind and solar forecast batch of the
# day; the page then links its chart, whose name gives the batch date
PRONOS_URL = "https://pronos.adme.com.uy/svg/"
PRONOS_SERIES_URL = "https://pronos.adme.com.uy/svg/pronos/cache_series_pronos/prono_{batch}_central_{central}_.sas"
PRONOS_BATCH_PATTERN = re.compile(r"gProno-1(\d{4})(\d{2})(\d{2})d\.svg")
# PRONOS ids of the aggregated series: 0 is total wind, -1 is total solar
PRONOS_TOTAL_SERIES = {"wind": 0, "solar": -1}
# VATES re-runs ADME's dispatch forecast for the next 14 days every hour; each run
# is published in its own folder, and the page names the latest one
VATES_URL = "https://latorrex.adme.com.uy/vates/"
VATES_LATEST_RUN_PATTERN = re.compile(r"ultimaCarpeta\s*=\s*(\d+)")
# The page also lists every stored run, oldest first (since April 2026)
VATES_RUNS_PATTERN = re.compile(r"nidCarpetas\s*=\s*\[([\d,\s]+)\]")
VATES_SOURCE = "adme.com.uy"
# Hourly "Precio Spot Sancionado", published by ADME once each month is closed
SPOT_PRICE_URL = "https://www.adme.com.uy/panelControl/sancionado_excel.php"
SPOT_PRICE_SOURCE = "adme.com.uy"
XLSX_SIGNATURE = b"PK\x03\x04"
PRODUCTION_MODE_MAPPING = {
    "Salto Grande": "hydro",
    "Bonete": "hydro",
    "Baygorria": "hydro",
    "Palmar": "hydro",
    "Eólica": "wind",
    "Solar": "solar",
    "Biomasa": "biomass",
}
# Thermal plants in the SCADA "Térmica" sheet are oil, except the Punta del Tigre
# combined cycle and gas turbines, which burn natural gas or diesel. Their fuel comes
# from ADME's executed dispatch, published about ten days after each month ends;
# until then they count as oil. Keys are SCADA columns, values the dispatch unit names
DUAL_FUEL_PLANTS = {
    "PTB Ciclo Combinado": "Ciclo Combinado",
    "Punta del Tigre": "Punta del Tigre",
}
DISPATCH_URL = "https://www.adme.com.uy/detalleejecucionhoraria/{month:%Y%m}_despachoEjecutado.xlsx"
EXCHANGES_MAPPING = {
    "Exp_Intercon_ARG": "AR->UY",
    "Exp_Intercon_BR_MELO": "BR-S->UY",
    "Exp_Intercon_BR_RIVERA": "BR-S->UY",
    "Imp_Intercon_AG_Imp": "AR->UY",
    "Imp_Intercon_BR_MELO": "BR-S->UY",
    "Imp_Intercon_BR_RIVERA": "BR-S->UY",
}


def get_adme_url(target_datetime: datetime, session: Session) -> str:
    """"""
    next_day = target_datetime + timedelta(days=1)
    date_format = (
        f"{target_datetime.day}%2F{target_datetime.month}%2F{target_datetime.year}"
    )
    next_day_format = f"{next_day.day}%2F{next_day.month}%2F{next_day.year}"

    link = f"{ADME_URL}{date_format}&fecha_fin={next_day_format}&send=MOSTRAR"
    r = session.get(url=link)
    if not r.ok:
        raise ParserException(
            parser="UY.py",
            message="Impossible to fetch data url from ADME",
        )
    soup = BeautifulSoup(r.content, "html.parser")
    href_tags = soup.find_all("a", href=True)
    data_url: str = ""
    for tag in href_tags:
        if (
            tag.button is not None
            and tag.button.string == "Archivo Scada Detalle 10minutal"
        ):
            data_url = "https://pronos.adme.com.uy" + tag.get("href")

    if not data_url:
        raise ParserException(
            parser="UY.py",
            message="Impossible to fetch data url from ADME",
        )
    return data_url


def fetch_data(
    session: Session,
    target_datetime: datetime,
    sheet_name: str,
    logger: Logger = getLogger(__name__),
) -> pd.DataFrame:
    """ """
    assert target_datetime is not None
    assert session is not None
    assert sheet_name != "" or sheet_name is not None
    adme_url = get_adme_url(target_datetime=target_datetime, session=session)
    r = session.get(url=adme_url)
    if r.status_code == 200:
        df_data = pd.read_excel(
            io.BytesIO(r.content), engine="odf", header=2, sheet_name=sheet_name
        )
        df_data.columns = df_data.columns.str.strip()
        df_data = df_data.rename(columns={"Fecha": "datetime"})

        df_data = df_data.set_index("datetime")
        return df_data
    else:
        raise ParserException(
            parser="UY.py",
            message="no data available for target_datetime",
        )


def fix_solar_production(dt: datetime, value: float) -> int:
    """sets solar production to 0 during the night as there is only solar PV in UY"""
    if (dt.hour <= 5 or dt.hour >= 20) and value != 0:
        return 0
    else:
        return round(value, 3)


def fetch_gas_shares(
    session: Session, month_start: datetime, hour_ends: set[datetime]
) -> pd.DataFrame:
    """Returns the share of natural gas in the energy of each dual-fuel plant for the
    given hours of one month, from ADME's executed dispatch. Hours are labelled by
    their end, in local time. Empty if that month is not published yet or the file
    cannot be fetched, so production falls back to oil instead of failing."""
    try:
        r = session.get(DISPATCH_URL.format(month=month_start))
    except RequestException:
        return pd.DataFrame()
    if not r.ok or not r.content.startswith(b"PK"):
        return pd.DataFrame()
    workbook = openpyxl.load_workbook(io.BytesIO(r.content), read_only=True)
    plants = {unit: column for column, unit in DUAL_FUEL_PLANTS.items()}
    shares = {}
    # After the monthly marginal cost, there is one sheet per hour, named after the
    # day and the hour it ends ("01-04-2026 01" to "30-04-2026 24")
    for name in workbook.sheetnames[1:]:
        day, hour = name.split()
        end = datetime.strptime(day, "%d-%m-%Y") + timedelta(hours=int(hour))
        if end not in hour_ends:
            continue
        energy = {(column, gas): 0.0 for column in DUAL_FUEL_PLANTS for gas in (0, 1)}
        # Columns B to I of the merit order table: unit, state, fuel, ..., energy
        for unit, _, fuel, *_, mwh in workbook[name].iter_rows(
            min_col=2, max_col=9, values_only=True
        ):
            column = plants.get(str(unit).split(" /")[0].strip())
            if column and isinstance(mwh, int | float):
                energy[column, int(fuel == "GNC")] += mwh
        # A plant that did not run in that hour gets a share of 0
        shares[end] = {
            column: energy[column, 1] / (energy[column, 0] + energy[column, 1] or 1)
            for column in DUAL_FUEL_PLANTS
        }
    return pd.DataFrame.from_dict(shares, orient="index")


def split_thermal_by_fuel(session: Session, thermal: pd.DataFrame) -> pd.DataFrame:
    """Splits the SCADA "Térmica" sheet into oil and gas production. Gas is left
    empty for hours whose dispatch is not published yet."""
    thermal = thermal.apply(pd.to_numeric, errors="coerce").fillna(0)
    # Each reading belongs to the dispatch hour that ends after it
    hour_ends = thermal.index.floor("h") + timedelta(hours=1)
    months = sorted({(t.year, t.month) for t in thermal.index})
    shares = pd.concat(
        [
            fetch_gas_shares(session, datetime(year, month, 1), set(hour_ends))
            for year, month in months
        ]
    )
    gas_share = shares.reindex(index=hour_ends, columns=list(DUAL_FUEL_PLANTS)).fillna(
        0
    )
    dual_fuel = thermal.reindex(columns=list(DUAL_FUEL_PLANTS), fill_value=0)
    gas = (dual_fuel * gas_share.to_numpy()).sum(axis=1)
    oil = thermal.sum(axis=1) - gas
    return pd.DataFrame({"gas": gas.where(hour_ends.isin(shares.index)), "oil": oil})


@refetch_frequency(timedelta(days=1))
def fetch_production(
    zone_key: str = "UY",
    session: Session = Session(),
    target_datetime: datetime | None = None,
    logger: Logger = getLogger(__name__),
) -> list:
    """collects production data from ADME and format all data points for target_datetime"""
    if target_datetime is None:
        target_datetime = datetime.now(tz=UY_TZ)
    session = session or Session()

    production_list = ProductionBreakdownList(logger)

    data = fetch_data(
        session=session,
        target_datetime=target_datetime,
        sheet_name="GPF",
        logger=logger,
    )
    data = data.rename(columns=PRODUCTION_MODE_MAPPING)
    data = data.groupby(data.columns, axis=1).sum(
        numeric_only=True,
    )
    production = data[[col for col in data.columns if col in PRODUCTION_MODES]]
    thermal = fetch_data(
        session=session,
        target_datetime=target_datetime,
        sheet_name="Térmica",
        logger=logger,
    )
    production = production.join(split_thermal_by_fuel(session, thermal))

    for dt, row in production.iterrows():
        production_mix = ProductionMix()
        # Gas is empty until the dispatch is published, so it is left out of the check
        if not row.dropna().eq(0).all():
            for mode, value in row.items():
                if pd.isna(value):
                    continue
                if mode == "solar":
                    value = fix_solar_production(dt, value)
                production_mix.add_value(
                    mode,
                    round(float(value), 3),
                    correct_negative_with_zero=True,
                )
        production_list.append(
            zoneKey=ZoneKey(zone_key),
            datetime=dt.to_pydatetime().replace(tzinfo=UY_TZ),
            source=UY_SOURCE,
            production=production_mix,
        )

    return production_list.to_list()


@refetch_frequency(timedelta(days=1))
def fetch_consumption(
    zone_key: str = "UY",
    session: Session | None = None,
    target_datetime: datetime | None = None,
    logger: Logger = getLogger(__name__),
) -> list:
    """collects consumption data from ADME and format all data points for target_datetime"""
    if target_datetime is None:
        target_datetime = datetime.now(tz=UY_TZ)
    session = session or Session()

    consumption_list = TotalConsumptionList(logger)

    data = fetch_data(
        session=session,
        target_datetime=target_datetime,
        sheet_name="GPF",
        logger=logger,
    )
    data = data.rename(columns={"Demanda": "consumption"})

    consumption = data[["consumption"]]

    for dt, row in consumption.iterrows():
        consumption_list.append(
            zoneKey=ZoneKey(zone_key),
            datetime=dt.to_pydatetime().replace(tzinfo=UY_TZ),
            consumption=row["consumption"],
            source=UY_SOURCE,
        )

    return consumption_list.to_list()


@refetch_frequency(timedelta(days=1))
def fetch_exchange(
    zone_key1: str,
    zone_key2: str,
    session: Session | None = None,
    target_datetime: datetime | None = None,
    logger: Logger = getLogger(__name__),
) -> list:
    """collects exchanges data from ADME and format all data points for target_datetime"""
    if target_datetime is None:
        target_datetime = datetime.now(tz=UY_TZ)
    session = session or Session()

    exchange_list = ExchangeList(logger)

    data = fetch_data(
        session=session,
        target_datetime=target_datetime,
        sheet_name="Intercambios.",
        logger=logger,
    )
    data.loc[:, data.columns.str.contains("Exp_")] = -data.loc[
        :, data.columns.str.contains("Exp_")
    ]

    data = data.rename(columns=EXCHANGES_MAPPING)
    data = data.groupby(data.columns, axis=1).sum(
        numeric_only=True,
    )
    sorted_zone_keys = "->".join(sorted([zone_key1, zone_key2]))
    exchange = data[[sorted_zone_keys]]

    for dt, row in exchange.iterrows():
        exchange_list.append(
            zoneKey=ZoneKey(sorted_zone_keys),
            datetime=dt.to_pydatetime().replace(tzinfo=UY_TZ),
            netFlow=row[sorted_zone_keys],
            source=UY_SOURCE,
        )

    return exchange_list.to_list()


def get_pronos_batch(session: Session, target_date: datetime) -> str:
    """Returns the date that names the forecast batch ADME generates for target_date."""
    params = {
        "fecha": f"{target_date:%d/%m/%Y}",
        "central": -1,
        "send": "MOSTRAR",
    }
    r = session.get(PRONOS_URL, params=params)
    match = PRONOS_BATCH_PATTERN.search(r.text) if r.ok else None
    if match is None:
        raise ParserException(
            parser="UY.py",
            message=f"No PRONOS forecast batch found for {target_date:%Y-%m-%d}",
        )
    return "-".join(match.groups())


def parse_pronos_series(text: str) -> pd.Series:
    """Parses a SimSEE series file (VERSION_FORMATO_SERIES 3) into a Series of MW
    indexed by its local time labels (Excel serial dates)."""
    lines = text.splitlines()
    if not lines or not lines[0].startswith("VERSION_FORMATO_SERIES"):
        raise ParserException(parser="UY.py", message="Unexpected PRONOS file format")
    n_points = int(lines[4])
    # The series name follows the "kCron" line, then one "date value" row per point
    header_end = next(i for i, line in enumerate(lines) if line.startswith("kCron"))
    rows = [line.split() for line in lines[header_end + 2 :] if line.strip()]
    if len(rows) != n_points:
        raise ParserException(
            parser="UY.py",
            message=f"PRONOS file has {len(rows)} points, expected {n_points}",
        )
    serials = pd.Series([float(row[0]) for row in rows])
    labels = pd.to_datetime(serials, unit="D", origin="1899-12-30").dt.round("min")
    return pd.Series([float(row[1]) for row in rows], index=labels)


def fetch_wind_solar_forecasts(
    zone_key: ZoneKey = ZoneKey("UY"),
    session: Session | None = None,
    target_datetime: datetime | None = None,
    logger: Logger = getLogger(__name__),
):
    """Collects ADME's (PRONOS) hourly P50 forecast of total wind and solar
    production for the next 168 hours."""
    session = session or Session()
    target_datetime = (target_datetime or datetime.now(tz=UY_TZ)).astimezone(UY_TZ)
    # Batches are issued daily at 21:00 and named after that day, and asking for a
    # date returns the batch of the day before (or the latest one if it is not out
    # yet), so asking 3 hours ahead gets the last batch issued before target_datetime
    batch = get_pronos_batch(session, target_datetime + timedelta(hours=3))

    series = {}
    for mode, central in PRONOS_TOTAL_SERIES.items():
        r = session.get(PRONOS_SERIES_URL.format(batch=batch, central=central))
        if not r.ok:
            raise ParserException(
                parser="UY.py",
                message=f"Could not fetch the PRONOS {mode} forecast of {batch}",
                zone_key=zone_key,
            )
        series[mode] = parse_pronos_series(r.text)
    forecast = pd.DataFrame(series)

    production_list = ProductionBreakdownList(logger)
    for label, row in forecast.iterrows():
        production_mix = ProductionMix()
        for mode, value in row.items():
            production_mix.add_value(mode, value, correct_negative_with_zero=True)
        production_list.append(
            zoneKey=zone_key,
            # PRONOS labels each hour by its end
            datetime=label.to_pydatetime().replace(tzinfo=UY_TZ) - timedelta(hours=1),
            production=production_mix,
            source=UY_SOURCE,
            sourceType=EventSourceType.forecasted,
        )

    return production_list.to_list()


def previous_month(month_start: datetime) -> datetime:
    return (month_start - timedelta(days=1)).replace(day=1)


def fetch_spot_price_month(session: Session, month_start: datetime) -> pd.DataFrame:
    """Returns ADME's hourly spot price in UYU for one month, or an empty
    DataFrame when that month is not published yet."""
    params = {
        "anod": month_start.year,
        "mesd": month_start.month,
        "anoh": month_start.year,
        "mesh": month_start.month,
        "usd": 0,
        "serie": 1,
    }
    r = session.get(SPOT_PRICE_URL, params=params)
    # Unpublished months return an HTML page of PHP warnings instead of an XLSX
    if not r.ok or not r.content.startswith(XLSX_SIGNATURE):
        return pd.DataFrame()
    return pd.read_excel(io.BytesIO(r.content))


@refetch_frequency(timedelta(days=28))
def fetch_price(
    zone_key: ZoneKey = ZoneKey("UY"),
    session: Session | None = None,
    target_datetime: datetime | None = None,
    logger: Logger = getLogger(__name__),
) -> list:
    """Collects the hourly sanctioned spot price (marginal cost, capped) from ADME.
    It is published with about one month of delay, so without a target_datetime
    the most recent published month is returned."""
    session = session or Session()
    if target_datetime is None:
        this_month = datetime.now(tz=UY_TZ).replace(
            day=1, hour=0, minute=0, second=0, microsecond=0
        )
        last_month = previous_month(this_month)
        months = [last_month, previous_month(last_month)]
    else:
        months = [
            target_datetime.astimezone(UY_TZ).replace(
                day=1, hour=0, minute=0, second=0, microsecond=0
            )
        ]

    for month_start in months:
        data = fetch_spot_price_month(session, month_start)
        if not data.empty:
            break
    else:
        raise ParserException(
            parser="UY.py",
            message=f"No spot price published for {months[-1]:%Y-%m}",
            zone_key=zone_key,
        )

    price_list = PriceList(logger)
    for label, price in data.itertuples(index=False):
        # ADME labels each hour by its end
        end = datetime.strptime(label, "%d-%m-%Y %H:%M").replace(tzinfo=UY_TZ)
        price_list.append(
            zoneKey=zone_key,
            datetime=end - timedelta(hours=1),
            source=SPOT_PRICE_SOURCE,
            price=float(price),
            currency="UYU",
        )

    return price_list.to_list()


def read_vates_run(session: Session, run: str, sheet: str) -> pd.DataFrame:
    """Returns one sheet of a VATES run. Sheets are tab-separated UTF-8 text with a
    comment line, a header line and one row per hour."""
    r = session.get(f"{VATES_URL}{run}/hoja_{sheet}.xlt")
    if not r.ok:
        raise ParserException(
            parser="UY.py", message=f"Could not fetch the VATES {sheet} sheet"
        )
    data = pd.read_csv(io.StringIO(r.content.decode("utf-8")), sep="\t", skiprows=1)
    # "Fecha" is an Excel serial date in local time, labelling the start of the hour
    data["datetime"] = pd.to_datetime(
        data["Fecha"], unit="D", origin="1899-12-30"
    ).dt.round("min")
    return data


def fetch_vates_sheet(
    session: Session, sheet: str, target_datetime: datetime | None = None
) -> pd.DataFrame:
    """Returns one sheet of the latest VATES run, or of the last run that started at
    or before target_datetime."""
    r = session.get(VATES_URL)
    if target_datetime is None:
        match = VATES_LATEST_RUN_PATTERN.search(r.text) if r.ok else None
        if match is None:
            raise ParserException(parser="UY.py", message="No VATES run found")
        return read_vates_run(session, match.group(1), sheet)

    match = VATES_RUNS_PATTERN.search(r.text) if r.ok else None
    if match is None:
        raise ParserException(parser="UY.py", message="No VATES run list found")
    runs = match.group(1).replace(" ", "").split(",")
    target = target_datetime.astimezone(UY_TZ).replace(tzinfo=None)

    # Runs start later as their number grows, so bisect on the first hour of each run
    found, low, high = None, 0, len(runs) - 1
    while low <= high:
        middle = (low + high) // 2
        try:
            data = read_vates_run(session, runs[middle], sheet)
        except ParserException:
            # Some listed runs are no longer stored: drop them and keep searching
            del runs[middle]
            high -= 1
            continue
        if data["datetime"].iloc[0] <= target:
            found, low = data, middle + 1
        else:
            high = middle - 1
    if found is None:
        raise ParserException(
            parser="UY.py", message=f"No VATES run started before {target_datetime}"
        )
    return found


def fetch_consumption_forecast(
    zone_key: ZoneKey = ZoneKey("UY"),
    session: Session | None = None,
    target_datetime: datetime | None = None,
    logger: Logger = getLogger(__name__),
) -> list:
    """Collects ADME's (VATES) hourly demand forecast for the next 14 days. With a
    target date, it returns the last run that started at or before it."""
    session = session or Session()

    data = fetch_vates_sheet(session, "Demanda", target_datetime)

    consumption_list = TotalConsumptionList(logger)
    for label, consumption in zip(data["datetime"], data["Prom"], strict=True):
        consumption_list.append(
            zoneKey=zone_key,
            datetime=label.to_pydatetime().replace(tzinfo=UY_TZ),
            consumption=float(consumption),
            source=VATES_SOURCE,
            sourceType=EventSourceType.forecasted,
        )

    return consumption_list.to_list()


if __name__ == "__main__":
    print("fetch_production() ->")
    print(fetch_production())
    # print("fetch_exchange(UY, BR) ->")
    # print(fetch_exchange("UY", "BR"))
