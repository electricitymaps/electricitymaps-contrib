#!/usr/bin/env python3

from datetime import datetime, timedelta
from logging import Logger, getLogger
from zoneinfo import ZoneInfo

import pandas as pd
from requests import Session

from electricitymap.contrib.lib.models.event_lists import (
    ProductionBreakdownList,
    TotalConsumptionList,
)
from electricitymap.contrib.lib.models.events import ProductionMix, StorageMix
from electricitymap.contrib.parsers.lib.config import refetch_frequency
from electricitymap.contrib.parsers.lib.exceptions import ParserException
from electricitymap.contrib.parsers.lib.utils import get_token
from electricitymap.contrib.types import ZoneKey

API_ENDPOINT = "https://opendata.reseaux-energies.fr/api/records/1.0/search/"

MAP_GENERATION = {
    "nucleaire": "nuclear",
    "charbon": "coal",
    "gaz": "gas",
    "fioul": "oil",
    "eolien": "wind",
    "solaire": "solar",
    "bioenergies": "biomass",
    "hydraulique_fil_eau_eclusee": "hydro",
    "hydraulique_lacs": "hydro",
    "hydraulique_step_turbinage": "hydro_storage",
    "pompage": "hydro_storage",
    "stockage_batterie": "battery_storage",
    "destockage_batterie": "battery_storage",
}

STORAGE_MODES = ["hydro_storage", "battery_storage"]
DATASET_REAL_TIME = "eco2mix-national-tr"  # API called is Données éCO2mix nationales en temps réel if no consolidated data is available
DATASET_CONSOLIDATED = "eco2mix-national-cons-def"  # API called is Données éCO2mix nationales consolidées et définitives


TZ = ZoneInfo("Europe/Paris")
SOURCE = "opendata.reseaux-energies.fr"

# éCO2mix stamps each value with the end of the interval it covers: real-time rows
# every 15 minutes, consolidated and definitive rows every 30 minutes. Solar
# production confirms it: read as interval ends, its daily centre of mass falls on
# solar noon. Subtracting a row's interval gives the start of the interval, which
# is the timestamp we store.
INTERVAL_BY_NATURE = {
    "Données temps réel": timedelta(minutes=15),
    "Données consolidées": timedelta(minutes=30),
    "Données définitives": timedelta(minutes=30),
}
# The parser outputs one value per 30 minutes, the step of the consolidated data.
# Real-time quarter-hours are averaged in pairs to reach it.
OUTPUT_GRANULARITY = timedelta(minutes=30)

# The values of the 30-min bucket starting at T are stamped up to T+30, so the
# query reaches 30 minutes past the requested window. Without this the last bucket
# would be averaged from one quarter-hour on some refetches and from two on others,
# making its stored value flip back and forth (data churn). Buckets outside the
# requested window are trimmed off after reindexing.
QUERY_END_PADDING = OUTPUT_GRANULARITY
# 24h + padding at 1/4h granularity is ~99 points; keep headroom so the response
# is never truncated (a truncated edge would itself cause churn).
API_ROWS = 200


def _window_bounds(target_datetime: datetime | None) -> tuple[datetime, datetime]:
    """Return the requested window (start, end) in Europe/Paris time.

    ``target_datetime`` is *converted* to Europe/Paris (not relabelled), so a
    UTC-aware datetime from the pipeline maps to the correct local window.
    """
    end = (
        datetime.now(tz=TZ)
        if target_datetime is None
        else target_datetime.astimezone(TZ)
    )
    return end - timedelta(days=1), end


def get_data(
    dt_from: datetime, dt_to: datetime, session: Session | None = None
) -> pd.DataFrame:
    """Returns data from the consolidated data endpoint if it is available, otherwise returns data from the real-time data endpoint."""
    df_consolidated = request_data(DATASET_CONSOLIDATED, dt_from, dt_to, session)
    if df_consolidated.empty:
        return request_data(DATASET_REAL_TIME, dt_from, dt_to, session)
    return df_consolidated


def request_data(
    dataset: str,
    dt_from: datetime,
    dt_to: datetime,
    session: Session | None = None,
) -> pd.DataFrame:
    """Returns a DataFrame with the data from the API for the [dt_from, dt_to] window."""
    r = session or Session()
    params = {
        "dataset": dataset,
        "q": (
            f"date_heure >= {dt_from.strftime('%Y-%m-%dT%H:%M')} "
            f"AND date_heure <= {dt_to.strftime('%Y-%m-%dT%H:%M')}"
        ),
        "timezone": "Europe/Paris",
        "rows": API_ROWS,
        "apikey": get_token("RESEAUX_ENERGIES_TOKEN"),
    }
    # make request and create dataframe with response
    response = r.get(API_ENDPOINT, params=params)
    if not response.ok:
        raise ValueError(
            f"Failed to fetch data from {API_ENDPOINT}. Status code: {response.status_code}"
        )
    data = response.json()
    data = [d["fields"] for d in data["records"]]
    return pd.DataFrame(data)


def reindex_data(df_to_reindex: pd.DataFrame) -> pd.DataFrame:
    """Average the rows into 30-min buckets indexed by the start of each bucket.

    A row's `date_heure` is the end of its interval (see INTERVAL_BY_NATURE). The
    real-time quarter-hours ending at T+15 and T+30 make up the bucket starting at
    T; a consolidated or definitive row ending at T+30 is that bucket on its own.
    """
    interval = df_to_reindex["nature"].map(INTERVAL_BY_NATURE)
    if interval.isna().any():
        unknown = sorted(set(df_to_reindex.loc[interval.isna(), "nature"]))
        raise ParserException(
            parser="FR.py",
            message=f"Unknown éCO2mix data nature {unknown}, cannot tell its interval",
        )
    interval_end = pd.to_datetime(df_to_reindex["date_heure"], utc=True)
    interval_start = interval_end - pd.to_timedelta(interval)
    # Floor in UTC: flooring local time fails on the ambiguous hour at the end of DST.
    bucket_start = (
        interval_start.dt.floor(OUTPUT_GRANULARITY)
        .dt.tz_convert(TZ)
        .rename("date_heure")
    )
    return df_to_reindex.groupby(bucket_start).mean(numeric_only=True)


@refetch_frequency(timedelta(days=1))
def fetch_production(
    zone_key: ZoneKey = ZoneKey("FR"),
    session: Session | None = None,
    target_datetime: datetime | None = None,
    logger: Logger = getLogger(__name__),
) -> list:
    window_start, window_end = _window_bounds(target_datetime)
    df_production = get_data(window_start, window_end + QUERY_END_PADDING, session)
    # filter out desired columns and convert values to float
    value_columns = list(MAP_GENERATION.keys())
    missing_fuels = [v for v in value_columns if v not in df_production.columns]
    present_fuels = [v for v in value_columns if v in df_production.columns]
    if len(missing_fuels) == len(value_columns):
        logger.warning("No fuels present in the API response")
        return []
    elif len(missing_fuels) > 0:
        mf_str = ", ".join(missing_fuels)
        logger.warning(f"Fuels [{mf_str}] are not present in the API response")

    df_production = df_production.loc[:, ["date_heure", "nature"] + present_fuels]
    df_production[present_fuels] = df_production[present_fuels].astype(float)

    # reindex df_production to get 1/2 hourly values
    df_production_reindexed = reindex_data(df_production)
    df_production_reindexed = df_production_reindexed.dropna(how="any", axis=0)
    # Trim the padding: keep only buckets that start inside the requested window.
    # The padding above guaranteed these boundary buckets were averaged from both
    # of their quarter-hour points, so the value no longer depends on where the
    # fetch window edge happened to fall.
    df_production_reindexed = df_production_reindexed[
        (df_production_reindexed.index >= window_start)
        & (df_production_reindexed.index <= window_end)
    ]
    df_production_reindexed = df_production_reindexed.rename(columns=MAP_GENERATION)
    df_production_reindexed = df_production_reindexed.groupby(
        df_production_reindexed.columns, axis=1
    ).sum(
        numeric_only=True,
    )

    production_mixes = ProductionBreakdownList(logger)
    for idx, row in df_production_reindexed.iterrows():
        productionMix = ProductionMix()
        storageMix = StorageMix()
        for mode in row.index:
            if mode in STORAGE_MODES:
                storageMix.add_value(mode.split("_")[0], -1 * row[mode])
            else:
                productionMix.add_value(mode, row[mode])
        production_mixes.append(
            zoneKey=zone_key,
            production=productionMix,
            storage=storageMix,
            datetime=idx.to_pydatetime(),
            source=SOURCE,
        )
    return production_mixes.to_list()


@refetch_frequency(timedelta(days=1))
def fetch_consumption(
    zone_key: ZoneKey = ZoneKey("FR"),
    session: Session | None = None,
    target_datetime: datetime | None = None,
    logger: Logger = getLogger(__name__),
) -> list:
    window_start, window_end = _window_bounds(target_datetime)
    df_consumption = get_data(window_start, window_end + QUERY_END_PADDING, session)
    df_consumption = df_consumption[["date_heure", "nature", "consommation"]].dropna()

    # reindex df_consumption to get 1/2 hourly values
    df_consumption_reindexed = reindex_data(df_consumption)
    # Trim the padding back to the originally requested window (see fetch_production).
    df_consumption_reindexed = df_consumption_reindexed[
        (df_consumption_reindexed.index >= window_start)
        & (df_consumption_reindexed.index <= window_end)
    ]
    consumption_list = TotalConsumptionList(logger)
    for row in df_consumption_reindexed.itertuples():
        consumption_list.append(
            zoneKey=zone_key,
            consumption=row.consommation,
            datetime=row.Index.to_pydatetime(),
            source=SOURCE,
        )

    return consumption_list.to_list()
