#!/usr/bin/env python3

"""Parser for the electricity grid of Chile"""

from collections import defaultdict
from datetime import UTC, date, datetime, timedelta
from logging import Logger, getLogger
from typing import Any
from zoneinfo import ZoneInfo

from requests import RequestException, Session
from urllib3.util.retry import Retry

from electricitymap.contrib.config import ZoneKey
from electricitymap.contrib.lib.models.event_lists import ProductionBreakdownList
from electricitymap.contrib.lib.models.events import ProductionMix, StorageMix
from electricitymap.contrib.parsers.lib.config import refetch_frequency
from electricitymap.contrib.parsers.lib.exceptions import ParserException
from electricitymap.contrib.parsers.lib.session import mount_retry
from electricitymap.contrib.parsers.lib.utils import get_token

# Hourly generation per plant from the SIP (Sistema de Información Pública) API, see
# https://portal.api.coordinador.cl/documentacion?service=sipubv2. History back to at least 2018.
# Hours are in local time and every day has 24 of them, even when the clocks change.
#
# Hours come in a few hours late, large plants first, and are filled in during the next day.
# Small (PMGD) plants keep coming in for ~6 days after that, but they are <1% of the energy.
# Whatever is there is returned: the recent hours are low at first, and get corrected by the
# next fetches and refetches.
#
# Days are queried one at a time: a range only covers its last day's first hour.
API_URL = "https://sipub.api.coordinador.cl/generacion-real/v3/findByDate"
# ~33k rows per day. The server takes ~1 s per 1k rows, and 15k-row pages fail with a 502.
# Tried in turn until all rows of a day are fetched, see _fetch_day.
PAGE_SIZES = (10_000, 9_000)
# The API's gateway lets ~1 request through every 3-4 s and answers 429 to the others, also
# when requests are sequential. Retry patiently, with jitter so that competing requests
# (parallel refetch chunks) spread out instead of colliding again: up to ~7 minutes per request.
RETRY = Retry(
    total=10,
    backoff_factor=2,
    backoff_max=60,
    backoff_jitter=5,
    status_forcelist=[429, 500, 502, 503, 504],
    allowed_methods=["GET"],
)
# Refetches run all their chunks in parallel, so chunks of a week fetched one day after the
# other keep the requests from piling up on that rate limit (2 chunks for a 10-day refetch,
# instead of 11 with daily chunks). A day takes ~1 min.
REFETCH_DAYS = 7

TIMEZONE = ZoneInfo("Chile/Continental")

# (tipo_tecnologia, subtipo_tecnologia) -> mode
TYPE_MAPPING = {
    ("Solar", None): "solar",
    ("Eólica", None): "wind",
    ("Geotérmica", None): "geothermal",
    ("Hidráulica", "Pasada"): "hydro",
    ("Hidráulica", "Embalse"): "hydro",
    ("Térmica", "Carbón"): "coal",
    ("Térmica", "PetCoke"): "coal",
    ("Térmica", "Gas Natural"): "gas",
    ("Térmica", "Diésel"): "oil",
    ("Térmica", "Fuel Oil"): "oil",
    ("Térmica", "GLP"): "oil",
    ("Térmica", "Biomasa"): "biomass",
    ("Térmica", "BioGas"): "biomass",
    ("Térmica", "Termosolar"): "solar",
}
# factor_ernc is the share of a plant's output that counts as non-conventional
# renewable energy (ERNC) under Chilean law.
COGENERATION = ("Térmica", "Cogeneración")
# Battery rows are either charging ("Retiro") or discharging ("Inyección"), both positive.
BATTERY_SIGN = {"Retiro": 1, "Inyección": -1}

SOURCE = "coordinador.cl"


def _query(
    session: Session, day: date, user_key: str, page: int, page_size: int
) -> dict[str, Any]:
    try:
        response = session.get(
            API_URL,
            params={
                "startDate": day.isoformat(),
                "endDate": day.isoformat(),
                "pageSize": page_size,
                "page": page,
                "user_key": user_key,
            },
        )
        response.raise_for_status()
    except RequestException as error:
        # The API only takes the key in the query string, and requests puts the URL
        # in its error messages, so mask it before the error reaches the logs.
        raise ParserException(
            "CL.py", str(error).replace(user_key, "***"), ZoneKey("CL-SEN")
        ) from None
    return response.json()


def _fetch_day(
    session: Session, day: date, user_key: str, logger: Logger
) -> list[dict[str, Any]]:
    """Returns the rows (one per plant and hour) of `day`."""
    # The API has no stable order, so rows can move across a page boundary between
    # two requests and come twice while others never come. Rows are deduplicated,
    # and missing ones are fetched again with another page size, whose boundaries
    # fall elsewhere. With one row per page, totalPages is the number of rows.
    expected = _query(session, day, user_key, page=1, page_size=1)["totalPages"]
    rows: dict[tuple[Any, str], dict[str, Any]] = {}
    for page_size in PAGE_SIZES:
        page, pages = 1, 1
        while page <= pages:
            body = _query(session, day, user_key, page, page_size)
            pages = body["totalPages"]
            rows.update(
                {(row["id_opreal"], row["fecha_hora"]): row for row in body["data"]}
            )
            page += 1
        if len(rows) >= expected:
            break
    else:
        logger.warning(f"CL-SEN: got {len(rows)} of {expected} rows for {day}")
    return list(rows.values())


@refetch_frequency(timedelta(days=REFETCH_DAYS))
def fetch_production(
    zone_key: ZoneKey = ZoneKey("CL-SEN"),
    session: Session | None = None,
    target_datetime: datetime | None = None,
    logger: Logger = getLogger(__name__),
) -> list[dict[str, Any]]:
    session = mount_retry(session or Session(), RETRY)
    if target_datetime:
        last_day = target_datetime.astimezone(TIMEZONE).date()
        days = [last_day - timedelta(days=n) for n in reversed(range(REFETCH_DAYS))]
    else:
        # Yesterday is still being filled in, so live runs fetch it with today.
        today = datetime.now(tz=TIMEZONE).date()
        days = [today - timedelta(days=1), today]
    user_key = get_token("CL_SEN_SIP_API_KEY")
    rows = [row for day in days for row in _fetch_day(session, day, user_key, logger)]

    production: defaultdict[str, defaultdict[str, float]] = defaultdict(
        lambda: defaultdict(float)
    )
    battery: defaultdict[str, float] = defaultdict(float)
    unknown_types = set()
    for row in rows:
        hour, value = row["fecha_hora"], row["gen_real_mw"] or 0
        kind = (row["tipo_tecnologia"], row["subtipo_tecnologia"])
        if kind[0] == "BESS" and kind[1] in BATTERY_SIGN:
            battery[hour] += BATTERY_SIGN[kind[1]] * value
        elif kind == COGENERATION:
            # Mostly pulp mills burning black liquor and wood, which count fully as
            # non-conventional renewable (factor_ernc 1). The others (factor_ernc 0)
            # don't say what they burn.
            production[hour]["biomass" if row["factor_ernc"] == 1 else "unknown"] += (
                value
            )
        else:
            if kind not in TYPE_MAPPING:
                unknown_types.add(kind)
            production[hour][TYPE_MAPPING.get(kind, "unknown")] += value

    for kind in unknown_types:
        logger.warning(f"Unknown CL-SEN technology {kind}, mapped to unknown")

    production_list = ProductionBreakdownList(logger)
    for hour, modes in sorted(production.items()):
        local_hour = datetime.fromisoformat(hour)
        dt = local_hour.replace(tzinfo=TIMEZONE)
        # The API reports 24 hours every day, so on the day clocks go forward it has
        # a placeholder for an hour that doesn't exist, which would land on the same
        # instant as the next hour. Such an hour doesn't survive a round trip via UTC.
        if dt.astimezone(UTC).astimezone(TIMEZONE).replace(tzinfo=None) != local_hour:
            continue
        production_list.append(
            zoneKey=zone_key,
            datetime=dt,
            production=ProductionMix(**modes),
            storage=StorageMix(battery=battery.get(hour)),
            source=SOURCE,
        )
    return production_list.to_list()


if __name__ == "__main__":
    """Main method, never used by the Electricity Map backend, but handy for testing."""
    print("fetch_production() ->")
    print(fetch_production())
