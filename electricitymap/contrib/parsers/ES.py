#!/usr/bin/env python3

from datetime import datetime, timedelta
from json import loads
from logging import Logger, getLogger
from zoneinfo import ZoneInfo

# The request library is used to fetch content through HTTP
from requests import Session

from electricitymap.contrib.lib.models.event_lists import (
    ExchangeList,
    ProductionBreakdownList,
    TotalConsumptionList,
)
from electricitymap.contrib.lib.models.events import ProductionMix, StorageMix
from electricitymap.contrib.types import ZoneKey

from .lib.config import refetch_frequency
from .lib.exceptions import ParserException

#    Zone name Cheat Sheet

#    ZoneKey("ES"): "IberianPeninsula"
#    ZoneKey("ES-CE"): "Ceuta"
#    ZoneKey("ES-CN-FVLZ"): "LanzaroteFuerteventura"
#    ZoneKey("ES-CN-GC"): "GranCanaria"
#    ZoneKey("ES-CN-HI"): "ElHierro"
#    ZoneKey("ES-CN-IG"): "Gomera"
#    ZoneKey("ES-CN-LP"): "LaPalma"
#    ZoneKey("ES-CN-TE"): "Tenerife"
#    ZoneKey("ES-IB-FO"): "Formentera"
#    ZoneKey("ES-IB-IZ"): "Ibiza"
#    ZoneKey("ES-IB-MA"): "Mallorca"
#    ZoneKey("ES-IB-ME"): "Menorca"
#    ZoneKey("ES-ML"): "Melilla"
#    ZoneKey("ES-CN-FV"): "Fuerteventura"
#    ZoneKey("ES-CN-LZ"): "Lanzarote"

PRODUCTION_PARSE_MAPPING = {
    "nuc": "nuclear",  # Nuclear
    "die": "oil",  # Diesel engines
    "genAux": "oil",  # Auxiliary generation
    "gas": "gas",  # Gas turbine
    "gf": "gas",  # Fuel/gas
    "eol": "wind",  # Wind
    "cc": "gas",  # Combined cycle
    "vap": "oil",  # Vapor turbine
    "turbVap": "oil",  # Steam turbine (Ceuta/Melilla; replaces "vap" in those systems)
    "fot": "solar",  # Solar PV
    "sol": "solar",  # Solar
    "car": "coal",  # Coal
    "resid": "biomass",  # Wastes
    "termRenov": "unknown",  # Thermal renewable
    "bio": "biomass",  # Biomass (Peninsula; replaces "termRenov" in that system)
    "cogenResto": "unknown",  # Cogeneration and waste
    "tnr": "unknown",  # Other special regime
    "trn": "unknown",  # Thermal renewable
    "otrRen": "unknown",  # Other renewable
    "cogen": "gas",  # Cogeneration
    "turb": "hydro_storage",  # Pumping Turbine
    "conb": "hydro_storage",  # Pumping consumption
    "residNr": "unknown",  # Non-renewable waste
    "residRen": "biomass",  # Renewable wastes
    "bat": "battery_storage",  # Battery
    "consBat": "battery_storage",  # Battery consumption
    "aut": "unknown",  # Other special regime
    "gnhd": "hydro",  # Hydro
}

PRODUCTION_IGNORE_KEYS = [
    "dem",  # Demand
    "hid",  # Hydro => sum of hydro
    "ts",  # Timestamp
    "expTot",  # Exportation Total
    "impTot",  # Importation Total
    "dif",  # ?
    "solFot",  # Solar PV => include in solar
    "solTer",  # Solar thermal => include in solar
    "inter",  # Int. exchanges
    "icb",  # Balear link => include in cb (Balearic-Peninsula link)
]

ZONE_MAPPING = {
    ZoneKey("ES"): {
        "API_CODE": "DEMANDAAU",
        "SYSTEM": "Peninsula",
        "TZ": "Europe/Madrid",
    },
    ZoneKey("ES-CE"): {
        "API_CODE": "CEUTAAU",
        "SYSTEM": "Peninsula",
        "TZ": "Africa/Ceuta",
    },
    ZoneKey("ES-CN-FVLZ"): {
        "API_CODE": "LZ_FVAU",
        "SYSTEM": "Canarias",
        "TZ": "Atlantic/Canary",
    },
    ZoneKey("ES-CN-GC"): {
        "API_CODE": "GCANARIAAU",
        "SYSTEM": "Canarias",
        "TZ": "Atlantic/Canary",
    },
    ZoneKey("ES-CN-HI"): {
        "API_CODE": "EL_HIERROAU",
        "SYSTEM": "Canarias",
        "TZ": "Atlantic/Canary",
    },
    ZoneKey("ES-CN-IG"): {
        "API_CODE": "LA_GOMERAAU",
        "SYSTEM": "Canarias",
        "TZ": "Atlantic/Canary",
    },
    ZoneKey("ES-CN-LP"): {
        "API_CODE": "LA_PALMAAU",
        "SYSTEM": "Canarias",
        "TZ": "Atlantic/Canary",
    },
    ZoneKey("ES-CN-TE"): {
        "API_CODE": "TENERIFEAU",
        "SYSTEM": "Canarias",
        "TZ": "Atlantic/Canary",
    },
    ZoneKey("ES-IB-FO"): {
        "API_CODE": "FORMENTERAAU",
        "SYSTEM": "Baleares",
        "TZ": "Europe/Madrid",
    },
    ZoneKey("ES-IB-IZ"): {
        "API_CODE": "IBIZAAU",
        "SYSTEM": "Baleares",
        "TZ": "Europe/Madrid",
    },
    ZoneKey("ES-IB-MA"): {
        "API_CODE": "MALLORCAAU",
        "SYSTEM": "Baleares",
        "TZ": "Europe/Madrid",
    },
    ZoneKey("ES-IB-ME"): {
        "API_CODE": "MENORCAAU",
        "SYSTEM": "Baleares",
        "TZ": "Europe/Madrid",
    },
    ZoneKey("ES-ML"): {
        "API_CODE": "MELILLAAU",
        "SYSTEM": "Peninsula",
        "TZ": "Africa/Ceuta",
    },
    ZoneKey("ES-CN-FV"): {
        "API_CODE": "FUERTEVEAU",
        "SYSTEM": "Canarias",
        "TZ": "Atlantic/Canary",
    },
    ZoneKey("ES-CN-LZ"): {
        "API_CODE": "LANZAROTAU",
        "SYSTEM": "Canarias",
        "TZ": "Atlantic/Canary",
    },
}

EXCHANGE_MAPPING = {
    ZoneKey("ES->ES-IB-MA"): {
        "zone_ref": ZoneKey("ES-IB-MA"),
        "codes": ["cb"],
        "coef": 1,
    },
    ZoneKey("ES-IB-IZ->ES-IB-MA"): {
        "zone_ref": ZoneKey("ES-IB-MA"),
        "codes": ["emi"],
        "coef": 1,
    },
    ZoneKey("ES-IB-FO->ES-IB-IZ"): {
        "zone_ref": ZoneKey("ES-IB-FO"),
        "codes": ["eif"],
        "coef": -1,
    },
    ZoneKey("ES-IB-MA->ES-IB-ME"): {
        "zone_ref": ZoneKey("ES-IB-MA"),
        "codes": ["emm"],
        "coef": -1,
    },
    ZoneKey("AD->ES"): {
        "zone_ref": ZoneKey("ES"),
        "codes": ["expAnd", "impAnd"],
        "coef": 1,
    },
    ZoneKey("ES->MA"): {
        "zone_ref": ZoneKey("ES"),
        "codes": ["expMar", "impMar"],
        "coef": -1,
    },
    ZoneKey("ES->PT"): {
        "zone_ref": ZoneKey("ES"),
        "codes": ["expPor", "impPor"],
        "coef": -1,
    },
    ZoneKey("ES->FR"): {
        "zone_ref": ZoneKey("ES"),
        "codes": ["expFra", "impFra"],
        "coef": -1,
    },
    ZoneKey("ES-CN-FV->ES-CN-LZ"): {
        "zone_ref": ZoneKey("ES-CN-LZ"),
        "codes": ["efl"],
        "coef": 1,
    },
    ZoneKey("ES-CN-IG->ES-CN-TE"): {
        "zone_ref": ZoneKey("ES-CN-IG"),
        "codes": ["etlg"],
        "coef": -1,
    },
    ZoneKey("ES->ES-CE"): {
        "zone_ref": ZoneKey("ES-CE"),
        "codes": ["epc"],
        "coef": 1,
    },
}

EXCHANGE_MAPPING_CODES = [m for v in EXCHANGE_MAPPING.values() for m in v["codes"]]

KNOWN_KEY = (
    EXCHANGE_MAPPING_CODES
    + list(PRODUCTION_PARSE_MAPPING.keys())
    + PRODUCTION_IGNORE_KEYS
)

SOURCE = "demanda.ree.es"

URL_PATERN = "https://demanda.ree.es/WSvisionaMoviles{system}Rest/resources/demandaGeneracion{system}?curva={zone}&fecha={date}"


def check_valid_parameters(
    zone_key: ZoneKey,
    session: Session | None,
    target_datetime: datetime | None,
):
    """Raise an exception if the parameters are not valid for this parser."""
    if "->" not in zone_key and zone_key not in ZONE_MAPPING:
        raise ParserException(
            "ES.py",
            f"This parser cannot parse data for zone: {zone_key}",
            zone_key,
        )
    elif "->" in zone_key and zone_key not in EXCHANGE_MAPPING:
        zone_key1, zone_key2 = zone_key.split("->")
        raise ParserException(
            "ES.py",
            f"This parser cannot parse data between {zone_key1} and {zone_key2}.",
            zone_key,
        )
    if session is not None and not isinstance(session, Session):
        raise ParserException(
            "ES.py",
            f"Invalid session: {session}",
            zone_key,
        )
    if target_datetime is not None and not isinstance(target_datetime, datetime):
        raise ParserException(
            "ES.py",
            f"Invalid target_datetime: {target_datetime}",
            zone_key,
        )


def check_known_key(key: str, logger: Logger):
    """Check if the given key is already known and log a warning if not."""
    if key not in KNOWN_KEY:
        logger.warning(f'Key "{key}" could not be parsed!')


def get_url(zone_key: ZoneKey, date: str) -> str:
    return URL_PATERN.format(
        system=ZONE_MAPPING[zone_key]["SYSTEM"],
        zone=ZONE_MAPPING[zone_key]["API_CODE"],
        date=date,
    )


def get_ree_data(
    zone_key: ZoneKey, session: Session, target_datetime: datetime | None, tz: str
) -> dict:
    if target_datetime is None:
        date = datetime.now(tz=ZoneInfo(tz)).strftime("%Y-%m-%d")
    else:
        date = target_datetime.strftime("%Y-%m-%d")
    res = session.get(get_url(zone_key, date))
    if not res.ok:
        raise ParserException(
            "ES.py",
            f"Failed fetching data for {zone_key}",
            zone_key,
        )
    # The response is not a valid JSON, but a JSON-like string starting with "'null(" and ending with ");" or ")"
    json = loads(res.text[5:-2]) if res.text[-1] == ";" else loads(res.text[5:-1])

    return json["valoresHorariosGeneracion"]


# Parses the date. In DST end days, the repeated hours are distinguished using a leter, this needs to be parsed
def parse_date(str_date, tz):
    if "A" in str_date:
        index = str_date.index("A")
        new_value = (
            str_date[: index - 1] + "0" + str_date[index - 1] + str_date[index + 1 :]
        )
        # If A, we use the timezone from yesterday
        return datetime.fromisoformat(
            new_value
            + f" +0{ZoneInfo(tz).utcoffset(datetime.fromisoformat(new_value) - timedelta(days=1))}"
        )
    elif "B" in str_date:
        index = str_date.index("B")
        new_value = (
            str_date[: index - 1] + "0" + str_date[index - 1] + str_date[index + 1 :]
        )
        # If B, we use the timezone from tomorrow
        return datetime.fromisoformat(
            new_value
            + f" +0{ZoneInfo(tz).utcoffset(datetime.fromisoformat(new_value) + timedelta(days=1))}"
        )
    else:
        return datetime.fromisoformat(str_date).replace(tzinfo=ZoneInfo(tz))


def fetch_and_preprocess_data(
    zone_key: ZoneKey,
    session: Session,
    logger: Logger,
    target_datetime: datetime | None,
):
    """Fetch data for the given zone key."""
    tz = ZONE_MAPPING[zone_key]["TZ"]
    data = get_ree_data(zone_key, session, target_datetime, tz)
    for value in data:
        # Add timezone info to time object
        value["ts"] = parse_date(value["ts"], tz)

        for key in value:
            check_known_key(key, logger)
    if data:
        return data
    else:
        raise ParserException(
            "ES.py",
            f"Failed fetching data for {zone_key}",
            zone_key,
        )


@refetch_frequency(timedelta(days=1))
def fetch_consumption(
    zone_key: ZoneKey,
    session: Session | None = None,
    target_datetime: datetime | None = None,
    logger: Logger = getLogger(__name__),
) -> list[dict]:
    check_valid_parameters(zone_key, session, target_datetime)

    ses = session or Session()
    data = fetch_and_preprocess_data(zone_key, ses, logger, target_datetime)
    consumption = TotalConsumptionList(logger)
    for event in data:
        consumption.append(
            zoneKey=zone_key,
            datetime=event["ts"],
            consumption=event["dem"],
            source="demanda.ree.es",
        )
    return consumption.to_list()


@refetch_frequency(timedelta(days=1))
def fetch_production(
    zone_key: ZoneKey,
    session: Session | None = None,
    target_datetime: datetime | None = None,
    logger: Logger = getLogger(__name__),
) -> list[dict]:
    check_valid_parameters(zone_key, session, target_datetime)
    ses = session or Session()
    data_mapping = PRODUCTION_PARSE_MAPPING.copy()

    ## Production mapping override for Canary Islands
    # NOTE the LNG terminals are not built yet, so power generated by "gas" or "cc" in ES-CN domain is actually using oil.
    # Recheck this every 6 months and move to gas key if there has been a change.
    # As of 2025-02-02 it seems LNG terminals have been canceled.
    if zone_key.startswith("ES-CN"):
        data_mapping["gas"] = "oil"
        data_mapping["cc"] = "oil"

    # These systems have no natural-gas supply, so their gas turbines burn oil
    if zone_key in ("ES-IB-ME", "ES-IB-FO", "ES-CE", "ES-ML"):
        data_mapping["gas"] = "oil"
    if zone_key == "ES-IB-IZ":
        data_mapping["die"] = "gas"

    # ES-CN-HI's only hydro is the Gorona del Viento pumped-storage plant. REE has
    # published its net flow as "hid" since 2014, but only split it into "turb" and
    # "conb" from 2022-01-24 ("gnhd" mirrors "hid" since then). Use "hid" so the
    # history before the split isn't read as zero storage.
    if zone_key == ZoneKey("ES-CN-HI"):
        for key in ("turb", "conb", "gnhd"):
            del data_mapping[key]
        data_mapping["hid"] = "hydro_storage"

    data = fetch_and_preprocess_data(zone_key, ses, logger, target_datetime)
    productionEventList = ProductionBreakdownList(logger)
    for event in data:
        storage = StorageMix()
        production = ProductionMix()
        for key in event:
            if key in data_mapping:
                if data_mapping[key].endswith("_storage"):
                    storage.add_value(data_mapping[key].split("_")[0], -event[key])
                else:
                    production.add_value(data_mapping[key], event[key])

        productionEventList.append(
            zoneKey=zone_key,
            datetime=event["ts"],
            production=production,
            storage=storage,
            source="demanda.ree.es",
        )

    return productionEventList.to_list()


@refetch_frequency(timedelta(days=1))
def fetch_exchange(
    zone_key1: ZoneKey,
    zone_key2: ZoneKey,
    session: Session | None = None,
    target_datetime: datetime | None = None,
    logger: Logger = getLogger(__name__),
) -> list[dict]:
    sorted_zone_keys = ZoneKey("->".join(sorted([zone_key1, zone_key2])))
    check_valid_parameters(sorted_zone_keys, session, target_datetime)
    ses = session or Session()

    data = fetch_and_preprocess_data(
        EXCHANGE_MAPPING[sorted_zone_keys]["zone_ref"],
        ses,
        logger,
        target_datetime,
    )

    exchangeList = ExchangeList(logger)
    for event in data:
        net_flow = None
        for key in event:
            if key in EXCHANGE_MAPPING[sorted_zone_keys]["codes"]:
                net_flow = (0 if net_flow is None else net_flow) + EXCHANGE_MAPPING[
                    sorted_zone_keys
                ]["coef"] * event[key]

        if net_flow is not None:
            exchangeList.append(
                zoneKey=sorted_zone_keys,
                datetime=event["ts"],
                netFlow=net_flow,
                source="demanda.ree.es",
            )

    return exchangeList.to_list()


if __name__ == "__main__":
    # Spain
    print("fetch_consumption(ES)")
    print(fetch_consumption(ZoneKey("ES")))
    print("fetch_production(ES)")
    print(fetch_production(ZoneKey("ES")))

    # Autonomous cities
    print("fetch_consumption(ES-CE)")
    print(fetch_consumption(ZoneKey("ES-CE")))
    print("fetch_production(ES-CE)")
    print(fetch_production(ZoneKey("ES-CE")))
    print("fetch_consumption(ES-ML)")
    print(fetch_consumption(ZoneKey("ES-ML")))
    print("fetch_production(ES-ML)")
    print(fetch_production(ZoneKey("ES-ML")))

    # Canary Islands
    print("fetch_consumption(ES-CN-FVLZ)")
    print(fetch_consumption(ZoneKey("ES-CN-FVLZ")))
    print("fetch_production(ES-CN-FVLZ)")
    print(fetch_production(ZoneKey("ES-CN-FVLZ")))
    print("fetch_consumption(ES-CN-GC)")
    print(fetch_consumption(ZoneKey("ES-CN-GC")))
    print("fetch_production(ES-CN-GC)")
    print(fetch_production(ZoneKey("ES-CN-GC")))
    print("fetch_consumption(ES-CN-IG)")
    print(fetch_consumption(ZoneKey("ES-CN-IG")))
    print("fetch_production(ES-CN-IG)")
    print(fetch_production(ZoneKey("ES-CN-IG")))
    print("fetch_consumption(ES-CN-LP)")
    print(fetch_consumption(ZoneKey("ES-CN-LP")))
    print("fetch_production(ES-CN-LP)")
    print(fetch_production(ZoneKey("ES-CN-LP")))
    print("fetch_consumption(ES-CN-TE)")
    print(fetch_consumption(ZoneKey("ES-CN-TE")))
    print("fetch_production(ES-CN-TE)")
    print(fetch_production(ZoneKey("ES-CN-TE")))
    print("fetch_consumption(ES-CN-HI)")
    print(fetch_consumption(ZoneKey("ES-CN-HI")))
    print("fetch_production(ES-CN-HI)")
    print(fetch_production(ZoneKey("ES-CN-HI")))
    print("fetch_consumption(ES-CN-FV)")
    print(fetch_consumption(ZoneKey("ES-CN-FV")))
    print("fetch_production(ES-CN-LZ)")
    print(fetch_production(ZoneKey("ES-CN-LZ")))

    # Balearic Islands
    print("fetch_consumption(ES-IB-FO)")
    print(fetch_consumption(ZoneKey("ES-IB-FO")))
    print("fetch_production(ES-IB-FO)")
    print(fetch_production(ZoneKey("ES-IB-FO")))
    print("fetch_consumption(ES-IB-IZ)")
    print(fetch_consumption(ZoneKey("ES-IB-IZ")))
    print("fetch_production(ES-IB-IZ)")
    print(fetch_production(ZoneKey("ES-IB-IZ")))
    print("fetch_consumption(ES-IB-MA)")
    print(fetch_consumption(ZoneKey("ES-IB-MA")))
    print("fetch_production(ES-IB-MA)")
    print(fetch_production(ZoneKey("ES-IB-MA")))
    print("fetch_consumption(ES-IB-ME)")
    print(fetch_consumption(ZoneKey("ES-IB-ME")))
    print("fetch_production(ES-IB-ME)")
    print(fetch_production(ZoneKey("ES-IB-ME")))

    # Exchanges
    print("fetch_exchange(ES, ES-IB-MA)")
    print(fetch_exchange(ZoneKey("ES"), ZoneKey("ES-IB-MA")))
    print("fetch_exchange(ES-IB-MA, ES-IB-ME)")
    print(fetch_exchange(ZoneKey("ES-IB-MA"), ZoneKey("ES-IB-ME")))
    print("fetch_exchange(ES-IB-MA, ES-IB-IZ)")
    print(fetch_exchange(ZoneKey("ES-IB-MA"), ZoneKey("ES-IB-IZ")))
    print("fetch_exchange(ES-IB-IZ, ES-IB-FO)")
    print(fetch_exchange(ZoneKey("ES-IB-IZ"), ZoneKey("ES-IB-FO")))
    print("fetch_exchange(ES, MA)")
    print(fetch_exchange(ZoneKey("ES"), ZoneKey("MA")))
    print("fetch_exchange(ES, AD)")
    print(fetch_exchange(ZoneKey("ES"), ZoneKey("AD")))
    print("fetch_exchange(ES, FR)")
    print(fetch_exchange(ZoneKey("ES"), ZoneKey("FR")))
    print("fetch_exchange(ES, PT)")
    print(fetch_exchange(ZoneKey("ES"), ZoneKey("PT")))
    print("fetch_exchange(ES-CN-FV, ES-CN-LZ)")
    print(fetch_exchange(ZoneKey("ES-CN-FV"), ZoneKey("ES-CN-LZ")))

    # DST date test (his only happened when they switched time zones twice a year )
    print("fetch_production(ES, '2024-10-26') DST")
    print(fetch_production(ZoneKey("ES"), None, datetime(2024, 10, 26, 0, 0, 0)))
