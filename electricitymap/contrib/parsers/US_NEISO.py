#!/usr/bin/env python3


"""Real time parser for the New England ISO (NEISO) area."""

import io
import time
from datetime import UTC, datetime, timedelta
from logging import Logger, getLogger
from typing import Any
from zoneinfo import ZoneInfo

import pandas as pd
from bs4 import BeautifulSoup
from requests import Session

from electricitymap.contrib.lib.models.event_lists import (
    ExchangeList,
    GridAlertList,
    ProductionBreakdownList,
    TotalConsumptionList,
)
from electricitymap.contrib.lib.models.events import (
    EventSourceType,
    GridAlertType,
    ProductionMix,
    StorageMix,
)
from electricitymap.contrib.parsers.lib.config import refetch_frequency
from electricitymap.contrib.types import ZoneKey

US_NEISO_KEY = ZoneKey("US-NE-ISNE")
SOURCE = "iso-ne.com"

url = "https://www.iso-ne.com/ws/wsclient"

generation_mapping = {
    "Coal": "coal",
    "NaturalGas": "gas",
    "Wind": "wind",
    "Hydro": "hydro",
    "Nuclear": "nuclear",
    "Wood": "biomass",
    "Oil": "oil",
    "Refuse": "biomass",
    "LandfillGas": "biomass",
    "Solar": "solar",
    "Other": "unknown",  # Battery discharge before BATTERIES_KEY_SINCE
}

# ISO-NE reports batteries under their own "Batteries" key since 2026-05-14
# (first row at 10:25 EDT). Until then battery discharge was part of "Other",
# which now holds the remaining resources, including demand response:
# https://isonewswire.com/2026/05/14/batteries-now-reflected-in-real-time-resource-mix-charts-on-iso-express/
BATTERIES_KEY_SINCE = datetime(2026, 5, 14, 10, 25, tzinfo=ZoneInfo("America/New_York"))

BTM_SOLAR_SLOT = timedelta(minutes=5)


def get_json_data(
    target_datetime: datetime | None, params, session: Session | None = None
) -> dict:
    """Fetches json data for requested params and target_datetime using a post request."""

    epoch_time = str(int(time.time()))

    target_datetime = target_datetime or datetime.now(tz=UTC)
    target_ne = target_datetime.astimezone(tz=ZoneInfo("America/New_York"))
    target_ne_day = target_ne.strftime("%m/%d/%Y")

    postdata = {
        "_nstmp_formDate": epoch_time,
        "_nstmp_startDate": target_ne_day,
        "_nstmp_endDate": target_ne_day,
        "_nstmp_twodays": "false",
        "_nstmp_showtwodays": "false",
    }
    postdata.update(params)

    s = session or Session()

    req = s.post(url, data=postdata)
    json_data = req.json()
    raw_data = json_data[0]["data"]

    return raw_data


def floor_to_btm_solar_slot(dt: datetime) -> datetime:
    """Returns the UTC start of the 5-minute behind-the-meter solar slot containing dt."""
    dt_utc = dt.astimezone(UTC)
    slot_seconds = int(BTM_SOLAR_SLOT.total_seconds())
    return datetime.fromtimestamp(
        int(dt_utc.timestamp()) // slot_seconds * slot_seconds, tz=UTC
    )


def fetch_btm_solar(
    target_datetime: datetime | None, session: Session | None = None
) -> dict[datetime, float]:
    """
    Fetches ISO-NE's estimated behind-the-meter (BTM) solar output in MW, keyed by
    the UTC start of each 5-minute slot of the New England day of target_datetime.

    ISO-NE does not meter BTM solar (settlement-only generators and load reducers)
    in real time, so it is absent from the fuel mix and only reduces the load seen
    by the bulk grid. ISO-NE publishes an estimate of it through the system load,
    which is reported both with (`SystemLoadBtmPv`) and without (`LoadMw`) it.
    The series only goes back to mid-2024: earlier days return an empty mapping.
    """
    raw_data = get_json_data(
        target_datetime, {"_nstmp_requestType": "systemload"}, session
    )

    btm_solar: dict[datetime, float] = {}
    for datapoint in raw_data["actual"]:
        load_including_btm_solar = datapoint.get("SystemLoadBtmPv")
        grid_load = datapoint.get("LoadMw")
        if load_including_btm_solar is None or grid_load is None:
            continue
        slot = floor_to_btm_solar_slot(datetime.fromisoformat(datapoint["BeginDate"]))
        btm_solar[slot] = load_including_btm_solar - grid_load
    return btm_solar


def production_data_processer(
    zone_key: ZoneKey,
    raw_data: dict | list,
    btm_solar: dict[datetime, float],
    logger: Logger,
) -> ProductionBreakdownList:
    """
    Takes raw json data and removes unnecessary keys.
    Separates datetime key and converts to a datetime object.

    Fuel mix rows come at irregular times, so each one gets the behind-the-meter
    solar of the 5-minute slot it falls in (see `fetch_btm_solar`) added to its
    solar. Rows without a matching slot keep the metered solar only, so that days
    older than the behind-the-meter series are still returned.
    """

    other_keys = {"BeginDateMs", "Renewables", "BeginDate", "Batteries"}
    known_keys = generation_mapping.keys() | other_keys

    unmapped = set()

    production_breakdowns = ProductionBreakdownList(logger)
    counter = 0
    missing_btm_solar_counter = 0
    for datapoint in raw_data:
        current_keys = datapoint.keys() | set()
        unknown_keys = current_keys - known_keys
        unmapped = unmapped | unknown_keys

        keys_to_remove = {"BeginDateMs", "Renewables"} | unknown_keys
        for k in keys_to_remove:
            datapoint.pop(k, None)

        time_string = datapoint.pop("BeginDate", None)
        if time_string:
            dt = datetime.fromisoformat(time_string)
        else:
            counter += 1
            logger.warning(
                f"Skipping {zone_key} datapoint missing timestamp.",
                extra={"zone_key": zone_key},
            )
            continue

        battery_discharge = datapoint.pop("Batteries", None)
        if dt < BATTERIES_KEY_SINCE:
            battery_discharge = datapoint.pop("Other", None)
        # neiso storage flow signs are opposite to EM
        battery_storage = -battery_discharge if battery_discharge else 0.0
        storage_mix = StorageMix(battery=battery_storage, hydro=None)

        production_mix = ProductionMix()
        for k, v in datapoint.items():
            production_mix.add_value(
                mode=generation_mapping[k], value=v, correct_negative_with_zero=v > -5
            )

        slot_btm_solar = btm_solar.get(floor_to_btm_solar_slot(dt))
        if slot_btm_solar is None:
            missing_btm_solar_counter += 1
        else:
            production_mix.add_value(
                "solar", slot_btm_solar, correct_negative_with_zero=True
            )

        production_breakdowns.append(
            zoneKey=zone_key,
            datetime=dt,
            source=SOURCE,
            production=production_mix,
            storage=storage_mix,
        )

    for key in unmapped:
        logger.warning(
            f"Key '{key}' in {zone_key} is not mapped to type.",
            extra={"zone_key": zone_key},
        )

    if counter > 0:
        logger.warning(
            f"Skipped {counter} {zone_key} datapoints that were missing timestamps.",
            extra={"zone_key": zone_key},
        )

    if missing_btm_solar_counter > 0:
        logger.warning(
            f"{missing_btm_solar_counter} {zone_key} datapoints have no behind-the-meter"
            " solar estimate, their solar only includes metered production.",
            extra={"zone_key": zone_key},
        )

    return production_breakdowns


@refetch_frequency(timedelta(days=1))
def fetch_production(
    zone_key: ZoneKey = US_NEISO_KEY,
    session: Session | None = None,
    target_datetime: datetime | None = None,
    logger: Logger = getLogger(__name__),
) -> list[dict[str, Any]]:
    """
    Requests the production mix (in MW) of the New England day of target_datetime.
    Solar includes ISO-NE's estimate of behind-the-meter solar.
    """

    postdata = {
        "_nstmp_chartTitle": "Fuel+Mix+Graph",
        "_nstmp_requestType": "genfuelmix",
        "_nstmp_fuelType": "all",
        "_nstmp_height": "250",
    }

    session = session or Session()
    production_json = get_json_data(target_datetime, postdata, session)
    btm_solar = fetch_btm_solar(target_datetime, session)
    production_breakdowns = production_data_processer(
        zone_key, production_json, btm_solar, logger
    )

    return production_breakdowns.to_list()


def fetch_exchange(
    zone_key1: ZoneKey,
    zone_key2: ZoneKey,
    session: Session | None = None,
    target_datetime: datetime | None = None,
    logger: Logger = getLogger(__name__),
) -> list[dict[str, Any]]:
    """Requests the last known power exchange (in MW) between two zones."""
    sorted_zone_keys = ZoneKey("->".join(sorted([zone_key1, zone_key2])))

    # For directions, note that ISO-NE always reports its import as negative

    if sorted_zone_keys == "CA-NB->US-NE-ISNE":
        # CA-NB->US-NEISO means import to NEISO should be positive
        multiplier = -1

        postdata = {"_nstmp_zone0": "4010"}  # ".I.SALBRYNB345 1"

    elif sorted_zone_keys == "CA-QC->US-NE-ISNE":
        # CA-QC->US-NEISO means import to NEISO should be positive
        multiplier = -1

        postdata = {
            "_nstmp_zone0": "4012",  # ".I.HQ_P1_P2345 5"
            "_nstmp_zone1": "4013",  # ".I.HQHIGATE120 2"
            "_nstmp_zone2": "4018",  # ".I.HQMRL_RD345 1"
        }

    elif sorted_zone_keys == "US-NE-ISNE->US-NY-NYIS":
        # US-NEISO->US-NY means import to NEISO should be negative
        multiplier = 1

        postdata = {
            "_nstmp_zone0": "4014",  # ".I.SHOREHAM138 99"
            "_nstmp_zone1": "4017",  # ".I.NRTHPORT138 5"
            "_nstmp_zone2": "4011",  # ".I.ROSETON 345 1"
        }

    else:
        raise Exception(f"Exchange pair not supported: {sorted_zone_keys}")

    postdata["_nstmp_requestType"] = "externalflow"

    unmerged_exchanges: list[ExchangeList] = []
    exchange_data = get_json_data(target_datetime, postdata, session)
    for exchange_values in exchange_data.values():
        # Creates a exchange list for each exchange
        exchanges = ExchangeList(logger)
        for datapoint in exchange_values:
            time_string = datapoint.pop("BeginDate", None)
            if time_string:
                dt = datetime.fromisoformat(time_string)
            else:
                logger.warning(
                    f"Skipping {sorted_zone_keys} datapoint missing timestamp.",
                    extra={"zone_key": sorted_zone_keys},
                )
                continue
            exchanges.append(
                zoneKey=sorted_zone_keys,
                datetime=dt,
                netFlow=datapoint["Actual"] * multiplier,
                source=SOURCE,
            )
        # Append the exchange list to the unmerged list
        unmerged_exchanges.append(exchanges)

    # Merge all exchanges into one
    return ExchangeList.merge_exchanges(unmerged_exchanges, logger).to_list()


def fetch_consumption_forecast(
    zone_key: ZoneKey = US_NEISO_KEY,
    session: Session | None = None,
    target_datetime: datetime | None = None,
    logger: Logger = getLogger(__name__),
) -> list[dict[str, Any]]:
    """Requests load forecast in MW for 1 day ahead (hourly)"""
    session = session or Session()

    target_datetime = (
        datetime.now(UTC)
        if target_datetime is None
        else target_datetime.astimezone(UTC)
    )
    target_datetime = target_datetime.astimezone(tz=ZoneInfo("America/New_York"))
    postdata = {
        "_nstmp_startDate": target_datetime.strftime("%m/%d/%Y"),
        "_nstmp_endDate": (target_datetime + pd.Timedelta(days=1)).strftime("%m/%d/%Y"),
        "_nstmp_requestType": "systemload",
    }

    # Request data
    raw_data = get_json_data(target_datetime=None, params=postdata, session=session)

    all_consumption_events = raw_data["forecast"]

    consumption_list = TotalConsumptionList(logger)
    for event in all_consumption_events:
        event_datetime = datetime.fromisoformat(event["BeginDate"]).replace(
            tzinfo=ZoneInfo("America/New_York")
        )
        consumption_list.append(
            zoneKey=zone_key,
            datetime=event_datetime,
            consumption=event["Mw"],
            source=SOURCE,
            sourceType=EventSourceType.forecasted,
        )
    return consumption_list.to_list()


def fetch_wind_solar_forecasts(
    zone_key: ZoneKey = US_NEISO_KEY,
    session: Session | None = None,
    target_datetime: datetime | None = None,
    logger: Logger = getLogger(__name__),
) -> list[dict[str, Any]]:
    """Requests wind and solar power forecast in MW for 7 days"""

    # Datetime
    target_datetime = (
        datetime.now(UTC)
        if target_datetime is None
        else target_datetime.astimezone(UTC)
    )
    target_datetime = target_datetime.astimezone(tz=ZoneInfo("America/New_York"))
    if (
        target_datetime.hour <= 10
    ):  # the data is updated every day at approximately 10:00:00-05:00
        target_datetime = target_datetime - timedelta(days=1)
    target_datetime_string = target_datetime.strftime("%Y%m%d")

    # Request url
    session = session or Session()
    merged_data = None
    for data_type in ["solar", "wind"]:
        # Get cookies by accessing the forecast pages
        session.get(
            "https://www.iso-ne.com/isoexpress/web/reports/operations/-/tree/seven-day-"
            + data_type
            + "-power-forecast"
        )
        response = session.get(
            "https://www.iso-ne.com/transform/csv/"
            + data_type[0]
            + "phf?start="
            + target_datetime_string
        )

        # Get dataframe
        df = pd.read_csv(
            io.StringIO(response.content.decode("utf8")),
            skiprows=[0, 1, 2, 3, 4, 5],
            skipfooter=1,
            engine="python",
        ).drop_duplicates()

        df = df.drop(columns=["D", "Date"])

        data = df.melt(
            id_vars=["Hour Ending"],
            var_name="Date",
            value_name=data_type,
        ).dropna(subset=[data_type])

        if merged_data is None:
            # For the first iteration (solar), just store the data
            merged_data = data
        else:
            # For the second iteration (wind), merge with the first data
            merged_data = pd.merge(
                merged_data, data, on=["Hour Ending", "Date"], how="outer"
            )

    # Convert 'Hour Ending' to numeric type if it isn't already
    merged_data["Hour Ending"] = pd.to_numeric(merged_data["Hour Ending"])

    # Combine Date and Hour Ending into a datetime iso column
    merged_data["datetime"] = pd.to_datetime(
        merged_data["Date"]
        + " "
        + (merged_data["Hour Ending"] - 1).astype(str)
        + ":00",
        format="%m/%d/%Y %H:%M",
    )
    # Convert to ISO format string
    merged_data["datetime_iso"] = merged_data["datetime"].dt.strftime(
        "%Y-%m-%dT%H:%M:%S"
    )
    data_final = merged_data[["datetime_iso", "solar", "wind"]]

    # All events with a datetime and a production breakdown
    all_production_events = data_final.copy()
    production_list = ProductionBreakdownList(logger)
    for _index, event in all_production_events.iterrows():
        event_datetime = datetime.fromisoformat(event["datetime_iso"]).replace(
            tzinfo=ZoneInfo("America/New_York")
        )
        production_mix = ProductionMix()
        production_mix.add_value(
            "solar", event["solar"], correct_negative_with_zero=True
        )
        production_mix.add_value("wind", event["wind"], correct_negative_with_zero=True)
        production_list.append(
            zoneKey=zone_key,
            datetime=event_datetime,
            production=production_mix,
            source=SOURCE,
            sourceType=EventSourceType.forecasted,
        )
    return production_list.to_list()


def fetch_grid_alerts(
    zone_key: ZoneKey = US_NEISO_KEY,
    session: Session | None = None,
    target_datetime: datetime | None = None,
    logger: Logger = getLogger(__name__),
) -> list[dict[str, Any]]:
    """Fetch Grid Alerts from ISONE"""
    session = session or Session()

    # Make the request
    url = "https://www.iso-ne.com/markets-operations/system-forecast-status/current-system-status"
    response = session.get(url)
    soup = BeautifulSoup(response.content, "html.parser")

    # Find the table
    table = soup.find("table", id="PowerSystemConditions-Table")
    # Extract footer <pre> text (updated at)
    footer_pre = table.find("tfoot").find("pre").get_text(strip=True)
    # Extract the datetime part (remove 'Updated: ')
    datetime_part = footer_pre.replace("Updated: ", "")
    # Parse the datetime
    updated_at = datetime.strptime(datetime_part, " %m/%d/%Y  %I:%M %p").replace(
        tzinfo=ZoneInfo("America/New_York")
    )
    issued_at = updated_at

    grid_alert_list = GridAlertList(logger)
    # Extract table rows
    for tr in table.find("tbody").find_all("tr"):
        cells = tr.find_all("td")

        # Rows with at least 3 cells
        row_data = [
            cells[0].get_text(strip=True),
            cells[1].get_text(strip=True),
            cells[2].get_text(strip=True),
        ]

        # If message starts by "Normal":
        if row_data[1].startswith("Normal"):
            continue

        # If "time in" is not empty
        if row_data[2] != "":
            time_in = row_data[2]
            time_in = datetime.strptime(time_in, "%m/%d/%Y  %I:%M:%S %p").replace(
                tzinfo=ZoneInfo("America/New_York")
            )
            issued_at = time_in

        # Append
        grid_alert_list.append(
            zoneKey=zone_key,
            locationRegion=row_data[0],
            source=SOURCE,
            alertType=GridAlertType.undefined,
            message=row_data[1],
            issuedTime=issued_at,
            startTime=None,  # if None, it defaults to issuedTime
            endTime=None,
        )

    # TODO: maybe extract startTime and endTime from each notification?
    # TODO: maybe extract alertType from each notification?

    return grid_alert_list.to_list()


if __name__ == "__main__":
    """Main method, never used by the Electricity Map backend, but handy for testing."""

    from pprint import pprint

    """
    print("fetch_production() ->")
    pprint(fetch_production())

    print(
        'fetch_production(target_datetime=datetime.fromisoformat("2017-12-31T12:00:00+00:00")) ->'
    )
    pprint(
        fetch_production(
            target_datetime=datetime.fromisoformat("2017-12-31T12:00:00+00:00")
        )
    )

    print(
        'fetch_production(target_datetime=datetime.fromisoformat("2007-03-13T12:00:00+00:00")) ->'
    )
    pprint(
        fetch_production(
            target_datetime=datetime.fromisoformat("2007-03-13T12:00:00+00:00")
        )
    )

    print(f'fetch_exchange("{US_NEISO_KEY}", "CA-QC") ->')
    pprint(fetch_exchange(US_NEISO_KEY, ZoneKey("CA-QC")))

    print(
        f'fetch_exchange("{US_NEISO_KEY}", "CA-QC", target_datetime=datetime.fromisoformat("2017-12-31T12:00:00+00:00")) ->'
    )
    pprint(
        fetch_exchange(
            US_NEISO_KEY,
            ZoneKey("CA-QC"),
            target_datetime=datetime.fromisoformat("2017-12-31T12:00:00+00:00"),
        )
    )

    print(
        f'fetch_exchange("{US_NEISO_KEY}", "CA-QC", target_datetime=datetime.fromisoformat("2007-03-13T12:00:00+00:00")) ->'
    )
    pprint(
        fetch_exchange(
            US_NEISO_KEY,
            ZoneKey("CA-QC"),
            target_datetime=datetime.fromisoformat("2007-03-13T12:00:00+00:00"),
        )
    )

    print("fetch_wind_solar_forecasts()")
    pprint(fetch_wind_solar_forecasts())

    pprint(fetch_consumption_forecast())
    """

    print("fetch_grid_alerts()")
    pprint(fetch_grid_alerts())
