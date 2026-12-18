"""Parser for the day-ahead prices of the Single Electricity Market (SEM),
covering Ireland (IE) and Northern Ireland (GB-NIR).

SEMOpx publishes the results of each auction in its EA-001 "Market Results"
report. The report API lists one document per auction and serves each document
as JSON, with one section per market (``ROI-DA``, ``NI-DA``) holding its index
prices per market time unit.
"""

from datetime import date, datetime, timedelta
from logging import Logger, getLogger
from typing import Any

from requests import Session

from electricitymap.contrib.lib.models.event_lists import DayAheadPriceList, PriceList
from electricitymap.contrib.parsers.lib.config import refetch_frequency
from electricitymap.contrib.parsers.lib.exceptions import ParserException
from electricitymap.contrib.parsers.lib.utils import to_utc
from electricitymap.contrib.types import DayAheadAuction, ZoneKey

PARSER = "SEMOPX.py"
SOURCE = "semopx.com"
CURRENCY = "EUR"

LIST_URL = "https://reports.semopx.com/api/v1/documents/static-reports"
# Serves a listed document as JSON as soon as its auction is published. The file
# itself (https://reports.semopx.com/documents/<name>) only becomes available
# about a day later, once its publication is no longer delayed.
DOCUMENT_URL = "https://reports.semopx.com/api/v1/documents/"
# EA-001 holds the results of every auction, day-ahead and intraday.
REPORT_ID = "EA-001"
# Day-ahead files are named <prefix><auction time>_<publication time>.csv.
DA_PREFIX = "MarketResult_SEM-DA_PWR-MRC-D+1_"
PAGE_SIZE = 100

# IE and GB-NIR are one bidding zone, so both markets clear at the same EUR price.
ZONE_TO_MARKET = {
    ZoneKey("IE"): "ROI-DA",
    ZoneKey("IE-SEM"): "ROI-DA",
    ZoneKey("GB-NIR"): "NI-DA",
}


def _list_da_files(session: Session, start: date, end: date) -> list[str]:
    """Names of the day-ahead result files for the delivery days in
    ``[start, end]``, one per delivery day, oldest first."""
    latest: dict[str, str] = {}
    page = 1
    while True:
        response = session.get(
            LIST_URL,
            params={
                "DPuG_ID": REPORT_ID,
                # Without this, a file is only listed once its publication is no
                # longer delayed, about a day after its auction.
                "ExcludeDelayedPublication": 0,
                # `Date` is the delivery day at the auction's time of day. A bound
                # without a time is taken as midnight, which would drop `end`.
                "Date": f">={start.isoformat()}T00:00:00<={end.isoformat()}T23:59:59",
                "page": page,
                "page_size": PAGE_SIZE,
            },
        )
        response.raise_for_status()
        listing = response.json()
        for item in listing["items"]:
            name = item["ResourceName"]
            if not name.startswith(DA_PREFIX):
                continue
            delivery_day = item["Date"][:10]
            # Keep the latest file of a delivery day. The times in the name sort
            # chronologically, and unlike the listing's `PublishTime` they are not
            # rewritten when the delayed publication happens.
            if name > latest.get(delivery_day, ""):
                latest[delivery_day] = name
        if page >= listing["pagination"]["totalPages"]:
            break
        page += 1
    return [latest[delivery_day] for delivery_day in sorted(latest)]


def parse_market_result(
    document: dict[str, Any], market: str
) -> list[tuple[datetime, datetime, float]]:
    """Returns ``(start, end, price)`` for each market time unit of ``market``.

    ``document["rows"]`` holds one section per market. A section starts with a
    ``["Market", <market>]`` row, followed by blocks of three rows: a header, the
    UTC start times and the values. The header of the EUR index prices is
    ``["Index prices", <resolution in minutes>, "EUR"]``.
    """
    section = next(
        (
            section
            for section in document.get("rows", [])
            if section and section[0] == ["Market", market]
        ),
        None,
    )
    if section is None:
        raise ValueError(f"no {market} market")

    for index, row in enumerate(section):
        if len(row) == 3 and row[0] == "Index prices" and row[2] == CURRENCY:
            resolution = timedelta(minutes=row[1])
            starts, values = section[index + 1 : index + 3]
            prices = []
            for start, price in zip(starts, values, strict=True):
                start = datetime.fromisoformat(start)
                prices.append((start, start + resolution, price))
            return prices
    raise ValueError(f"no {CURRENCY} index prices for the {market} market")


def _fetch_prices(
    zone_key: ZoneKey, session: Session | None, target_datetime: datetime | None
) -> list[tuple[datetime, datetime, float]]:
    """Day-ahead prices of ``zone_key`` as ``(start, end, price)``, for the
    delivery days from two days before ``target_datetime`` to one day after it,
    so that a live run picks up tomorrow once its auction has cleared.

    ``target_datetime`` is UTC (naive values are assumed UTC).
    """
    market = ZONE_TO_MARKET.get(zone_key)
    if market is None:
        raise ParserException(PARSER, f"SEMOpx has no market for {zone_key}", zone_key)
    session = session or Session()
    target = to_utc(target_datetime)
    start = (target - timedelta(days=2)).date()
    end = (target + timedelta(days=1)).date()

    files = _list_da_files(session, start, end)
    # Raise rather than return nothing, so that missing results do not go unnoticed.
    if not files:
        raise ParserException(
            PARSER,
            f"No day-ahead market result for delivery days {start} to {end}",
            zone_key,
        )

    prices = []
    for name in files:
        response = session.get(DOCUMENT_URL + name)
        response.raise_for_status()
        try:
            prices += parse_market_result(response.json(), market)
        except ValueError as error:
            raise ParserException(
                PARSER, f"Could not parse {name}: {error}", zone_key
            ) from error
    return prices


@refetch_frequency(timedelta(days=1))
def fetch_price(
    zone_key: ZoneKey,
    session: Session | None = None,
    target_datetime: datetime | None = None,
    logger: Logger = getLogger(__name__),
) -> list[dict[str, Any]]:
    """SEMOpx day-ahead index prices, see ``_fetch_prices`` for the window."""
    prices = PriceList(logger)
    for start, end, price in _fetch_prices(zone_key, session, target_datetime):
        prices.append(
            zoneKey=zone_key,
            datetime=start,
            end_datetime=end,
            price=price,
            currency=CURRENCY,
            source=SOURCE,
        )
    return prices.to_list()


@refetch_frequency(timedelta(days=1))
def fetch_price_day_ahead(
    zone_key: ZoneKey,
    session: Session | None = None,
    target_datetime: datetime | None = None,
    logger: Logger = getLogger(__name__),
) -> list[dict[str, Any]]:
    """SEMOpx day-ahead index prices, see ``_fetch_prices`` for the window."""
    prices = DayAheadPriceList(logger)
    for start, end, price in _fetch_prices(zone_key, session, target_datetime):
        prices.append(
            zoneKey=zone_key,
            auction=DayAheadAuction.SEMOPX_DA,
            datetime=start,
            end_datetime=end,
            price=price,
            currency=CURRENCY,
            source=SOURCE,
        )
    return prices.to_list()


if __name__ == "__main__":
    for zone in ZONE_TO_MARKET:
        print(f"fetch_price({zone}) ->")
        print(fetch_price(zone)[-1])
        print(f"fetch_price_day_ahead({zone}) ->")
        print(fetch_price_day_ahead(zone)[-1])
