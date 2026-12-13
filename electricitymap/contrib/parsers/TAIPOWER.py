#!/usr/bin/env python3
import base64
import json
import os
import re
import zlib
from datetime import datetime, timedelta
from logging import Logger, getLogger
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

import pandas as pd
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from requests import Session

from electricitymap.contrib.lib.models.event_lists import ProductionBreakdownList
from electricitymap.contrib.lib.models.events import ProductionMix, StorageMix
from electricitymap.contrib.parsers.lib.config import refetch_frequency
from electricitymap.contrib.parsers.lib.exceptions import ParserException

SOURCE = "taipower.com.tw"
TIMEZONE = ZoneInfo("Asia/Taipei")
PRODUCTION_URL = (
    "http://www.taipower.com.tw/d006/loadGraph/loadGraph/data/genary_eng.json"
)
# A browser user agent is required, bot-like ones get a 403 instead of the challenge
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)
# Key the AWS WAF challenge script uses to sign the browser fingerprint
WAF_KEY = bytes.fromhex(
    "6f71a512b1e035eaab53d8be73120d3fb68a0ca346b9560aab3e5cdf753d5e98"
)
WAF_HEADERS = {
    "User-Agent": USER_AGENT,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
}


def _waf_signed_fingerprint() -> tuple[str, str]:
    """Encode the fingerprint as "<iv>::<tag>::<ciphertext>" the WAF expects."""
    raw = "{}"  # the WAF only checks the signature, not the fingerprint contents
    checksum = format(zlib.crc32(raw.encode()) & 0xFFFFFFFF, "08X")
    iv = os.urandom(12)
    encrypted = AESGCM(WAF_KEY).encrypt(iv, f"{checksum}#{raw}".encode(), None)
    present = "::".join(
        [
            base64.b64encode(iv).decode(),
            encrypted[-16:].hex(),
            encrypted[:-16].hex(),
        ]
    )
    return checksum, present


def _waf_token(session: Session, challenge_page: str, domain: str) -> str:
    """Solve the AWS WAF challenge and return the aws-waf-token cookie value."""
    endpoint = re.search(r'src="(https://[^"]+)/challenge\.js"', challenge_page).group(
        1
    )
    challenge = session.get(
        f"{endpoint}/inputs?client=browser", headers=WAF_HEADERS
    ).json()

    checksum, present = _waf_signed_fingerprint()
    solution = base64.b64encode(b"\0" * 1024).decode()
    metadata = {
        "challenge": challenge["challenge"],
        "checksum": checksum,
        "solution": solution,
        "signals": [{"name": "Zoey", "value": {"Present": present}}],
        "existing_token": None,
        "client": "Browser",
        "domain": domain,
        "metrics": [{"name": "2", "value": 0.5, "unit": "2"}],
    }

    # /mp_verify only accepts a hand-built multipart body, requests' own framing is rejected
    boundary = os.urandom(16).hex()
    body = (
        "".join(
            f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'
            for name, value in [
                ("solution_data", solution),
                ("solution_metadata", json.dumps(metadata)),
            ]
        )
        + f"--{boundary}--\r\n"
    )
    response = session.post(
        f"{endpoint}/mp_verify",
        data=body,
        headers={
            "User-Agent": USER_AGENT,
            "Content-Type": f"multipart/form-data; boundary={boundary}",
        },
    )
    return response.json()["token"]


@refetch_frequency(timedelta(days=1))
def fetch_production(
    zone_key: str = "TW",
    session: Session = Session(),
    target_datetime: datetime | None = None,
    logger: Logger = getLogger(__name__),
) -> list[dict]:
    if target_datetime:
        raise NotImplementedError("This parser is not yet able to parse past dates")

    response = session.get(PRODUCTION_URL, headers=WAF_HEADERS)
    if response.status_code == 202:
        token = _waf_token(session, response.text, urlparse(PRODUCTION_URL).hostname)
        response = session.get(
            PRODUCTION_URL, headers=WAF_HEADERS, cookies={"aws-waf-token": token}
        )
    if not response.status_code == 200:
        raise ParserException(
            "TW",
            f"Query failed with status code {response.status_code} and {response.content}",
        )

    data = response.json()

    dt = data[""]
    prodData = data["dataset"]

    dt = datetime.strptime(dt, "%Y-%m-%d %H:%M").replace(tzinfo=TIMEZONE)

    objData = pd.DataFrame(prodData)

    columns = [
        "fueltype",
        "additional_1",
        "name",
        "capacity",
        "output",
        "percentage",
        "additional_2",
        "additional_3",
    ]
    assert len(objData.iloc[0]) == len(columns), "number of input columns changed"
    objData.columns = columns
    objData["fueltype"] = objData.fueltype.str.split("<b>").str[1]
    objData["fueltype"] = objData.fueltype.str.split("</b>").str[0]
    objData.loc[:, ["capacity", "output"]] = objData[["capacity", "output"]].apply(
        pd.to_numeric, errors="coerce"
    )
    if objData["fueltype"].str.contains("OTHERRENEWABLEENERGY").any():
        if objData["name"].str.contains("Geothermal").any():
            objData.loc[objData["name"].str.contains("Geothermal"), "fueltype"] = (
                "Geothermal"
            )
        if objData["name"].str.contains("Biofuel").any():
            objData.loc[objData["name"].str.contains("Biofuel"), "fueltype"] = "Biofuel"
    if objData["fueltype"].str.contains("ENERGYSTORAGESYSTEM").any():
        if objData["additional_1"].str.contains("Pumped Hydro").any():
            objData.loc[
                objData["additional_1"].str.contains("Pumped Hydro"), "fueltype"
            ] = "HYDRO_DISCHARGE"
        if objData["additional_1"].str.contains("Battery").any():
            objData.loc[objData["additional_1"].str.contains("Battery"), "fueltype"] = (
                "BATTERY_DISCHARGE"
            )

    # For the load we need to invert the sign
    # to be consistent with the rest of the parsers
    if objData["fueltype"].str.contains("ENERGYSTORAGESYSTEMLOAD").any():
        if objData["additional_1"].str.contains("Pumped Hydro").any():
            pumped_hydro_mask = objData["additional_1"].str.contains("Pumped Hydro")
            objData.loc[pumped_hydro_mask, "fueltype"] = "HYDRO_PUMPING"
            # Invert the sign for pumped hydro load
            objData.loc[pumped_hydro_mask, "output"] = -objData.loc[
                pumped_hydro_mask, "output"
            ]
        if objData["additional_1"].str.contains("Battery").any():
            battery_mask = objData["additional_1"].str.contains("Battery")
            objData.loc[battery_mask, "fueltype"] = "BATTERY_CHARGING"

            objData.loc[battery_mask, "output"] = -objData.loc[battery_mask, "output"]

    assert not objData.capacity.isna().all(), (
        "capacity data is entirely NaN - input column order may have changed"
    )
    assert not objData.output.isna().all(), (
        "output data is entirely NaN - input column order may have changed"
    )

    objData.drop(
        columns=["additional_1", "name", "additional_2", "percentage", "additional_3"],
        axis=1,
        inplace=True,
    )
    # summing because items in returned object are for each power plant and operational units
    production = pd.DataFrame(objData.groupby("fueltype").sum())
    production.columns = ["capacity", "output"]

    # check output values coincide with total capacity by fuel type
    check_values = production.output <= production.capacity
    modes_with_capacity_exceeded = production[~check_values].index.tolist()
    for mode in modes_with_capacity_exceeded:
        logger.warning(f"Capacity exceeded for {mode} in {zone_key} at {dt}")

    # For storage, note that load will be negative, and generation positive.
    # We require the opposite
    PRODUCTION_MODE_MAPPING = {
        "biomass": ["Biofuel"],
        "coal": ["COAL", "IPPCOAL"],
        "gas": ["LNG", "IPPLNG"],
        "geothermal": ["Geothermal"],
        "oil": ["OIL", "DIESEL"],
        "hydro": ["HYDRO"],
        "nuclear": ["NUCLEAR"],
        "solar": ["SOLAR"],
        "wind": ["WIND"],
        "unknown": ["COGEN"],
    }
    STORAGE_MODE_MAPPING = {
        "hydro": ["HYDRO_PUMPING", "HYDRO_DISCHARGE"],
        "battery": ["BATTERY_CHARGING", "BATTERY_DISCHARGE"],
    }

    production_breakdown = ProductionBreakdownList(logger)
    production_mix = ProductionMix()
    for mode, parser_modes in PRODUCTION_MODE_MAPPING.items():
        parser_modes_in_df = [
            parser_mode
            for parser_mode in parser_modes
            if parser_mode in production.index
        ]
        production_mix.add_value(
            mode,
            production.loc[parser_modes_in_df].output.sum(),
        )
    storage_mix = StorageMix()
    for mode, storage_modes in STORAGE_MODE_MAPPING.items():
        storage_modes_in_df = [
            storage_mode
            for storage_mode in storage_modes
            if storage_mode in production.index
        ]
        storage_mix.add_value(
            mode,
            -1 * production.loc[storage_modes_in_df].output.sum(),
        )
    production_breakdown.append(
        zoneKey=zone_key,
        datetime=dt,
        source=SOURCE,
        production=production_mix,
        storage=storage_mix,
    )

    capacity = {}
    for mode, parser_modes in PRODUCTION_MODE_MAPPING.items():
        parser_modes_in_df = [
            parser_mode
            for parser_mode in parser_modes
            if parser_mode in production.index
        ]
        capacity[mode] = production.loc[parser_modes_in_df].capacity.sum()

    return [{**e, **{"capacity": capacity}} for e in production_breakdown.to_list()]


if __name__ == "__main__":
    print(fetch_production())
