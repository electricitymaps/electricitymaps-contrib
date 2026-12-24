#!/usr/bin/env python3
import json
from collections import defaultdict
from datetime import datetime, timedelta
from logging import Logger, getLogger
from zoneinfo import ZoneInfo

from requests import Session

from electricitymap.contrib.lib.models.event_lists import ProductionBreakdownList
from electricitymap.contrib.lib.models.events import ProductionMix, StorageMix
from electricitymap.contrib.parsers.lib.config import refetch_frequency
from electricitymap.contrib.parsers.lib.exceptions import ParserException
from electricitymap.contrib.types import ZoneKey

SOURCE = "taipower.com.tw"
TIMEZONE = ZoneInfo("Asia/Taipei")
# Open-data copy of the per-unit generation table shown on taipower.com.tw, which
# unlike the website's own JSON is not behind the AWS WAF bot challenge.
PRODUCTION_URL = (
    "https://service.taipower.com.tw/data/opendata/apply/file/d006001/001.json"
)

PRODUCTION_MODES = {
    "核能": "nuclear",
    "燃煤": "coal",
    "民營電廠-燃煤": "coal",
    "燃氣": "gas",
    "民營電廠-燃氣": "gas",
    "燃料油": "oil",
    "燃油": "oil",
    "輕油": "oil",
    "水力": "hydro",
    "風力": "wind",
    "太陽能": "solar",
    "汽電共生": "unknown",
}
OTHER_RENEWABLES = "其它再生能源"
OTHER_RENEWABLE_MODES = {"地熱": "geothermal", "生質": "biomass"}
REPORTED_MODES = {*PRODUCTION_MODES.values(), *OTHER_RENEWABLE_MODES.values()}
STORAGE_DISCHARGE = "儲能"
# The load type is published with a stray HTML suffix:
# "儲能負載(Energy Storage System Load)</b>"
STORAGE_LOAD_PREFIX = "儲能負載"
BATTERY = "電池"
SUBTOTAL_PREFIX = "小計"


def _parse_mw(value: str) -> float | None:
    """Parse a MW cell, returning None for the "-" and "N/A" placeholders."""
    try:
        return float(value)
    except ValueError:
        return None


def _production_mode(unit_type: str, unit_name: str) -> str | None:
    if unit_type == OTHER_RENEWABLES:
        return next(
            (
                mode
                for keyword, mode in OTHER_RENEWABLE_MODES.items()
                if keyword in unit_name
            ),
            None,
        )
    return PRODUCTION_MODES.get(unit_type)


def _is_storage(unit_type: str) -> bool:
    return unit_type == STORAGE_DISCHARGE or unit_type.startswith(STORAGE_LOAD_PREFIX)


@refetch_frequency(timedelta(days=1))
def fetch_production(
    zone_key: ZoneKey = ZoneKey("TW"),
    session: Session = Session(),
    target_datetime: datetime | None = None,
    logger: Logger = getLogger(__name__),
) -> list[dict]:
    """
    Fetch the latest production, storage and capacity per mode from Taipower's
    per-unit generation table, refreshed every 10 minutes.

    Storage units report discharge as positive output and load (charging) as
    negative output, battery units are told apart from pumped hydro by name.
    """
    if target_datetime:
        raise NotImplementedError("This parser is not yet able to parse past dates")

    response = session.get(PRODUCTION_URL)
    if response.status_code != 200:
        raise ParserException(
            "TAIPOWER.py",
            f"Query failed with status code {response.status_code} and {response.content}",
            zone_key,
        )
    data = json.loads(response.content.decode("utf-8-sig"))
    dt = datetime.fromisoformat(data["DateTime"]).replace(tzinfo=TIMEZONE)

    # The table only lists unit types that exist, so modes such as nuclear since the
    # 2025 phase-out are reported as 0 rather than missing.
    production_mix = ProductionMix(**dict.fromkeys(REPORTED_MODES, 0.0))
    storage_mix = StorageMix()
    capacity: dict[str, float] = defaultdict(float)
    for unit in data["aaData"]:
        unit_type, unit_name = unit["機組類型"], unit["機組名稱"]
        if unit_name.startswith(SUBTOTAL_PREFIX):
            continue
        output = _parse_mw(unit["淨發電量(MW)"])

        if _is_storage(unit_type):
            storage_mode = "battery" if BATTERY in unit_name else "hydro"
            if output is not None:
                storage_mix.add_value(storage_mode, -output)
            continue

        mode = _production_mode(unit_type, unit_name)
        if mode is None:
            logger.warning(f"Skipping unknown unit {unit_type} / {unit_name}")
            continue
        if output is not None:
            production_mix.add_value(mode, output)
        unit_capacity = _parse_mw(unit["裝置容量(MW)"])
        if unit_capacity is not None:
            capacity[mode] += unit_capacity

    for mode, mode_capacity in capacity.items():
        if (getattr(production_mix, mode) or 0) > mode_capacity:
            logger.warning(f"Capacity exceeded for {mode} in {zone_key} at {dt}")

    production_breakdown = ProductionBreakdownList(logger)
    production_breakdown.append(
        zoneKey=zone_key,
        datetime=dt,
        source=SOURCE,
        production=production_mix,
        storage=storage_mix,
    )
    return [{**e, "capacity": dict(capacity)} for e in production_breakdown.to_list()]


if __name__ == "__main__":
    print(fetch_production())
