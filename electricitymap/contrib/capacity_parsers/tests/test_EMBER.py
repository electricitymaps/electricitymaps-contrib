from datetime import datetime

import pytest
from requests_mock import GET

from electricitymap.contrib.capacity_parsers import EMBER
from electricitymap.contrib.config import ZoneKey

# Rows from Ember's yearly CSV (1 December 2026), without the columns we don't read
YEARLY_CSV = """\
Area,ISO 3 code,Year,Electricity source,Is aggregated source,Generation (TWh),Capacity (GW)
France,FRA,2024,Hydro,False,71.12,24.3
France,FRA,2024,Other renewables,False,0.57,0.75
France,FRA,2024,Other fossil,False,9.54,3.16
France,FRA,2024,Net imports,False,-89.98,
France,FRA,2024,Renewables,True,155.382,76.4
Kenya,KEN,2024,Hydro,False,3.1,0.89
Kenya,KEN,2024,Other renewables,False,6.0,0.0
Kenya,KEN,2024,Other fossil,False,1.13,0.57
New Zealand,NZL,2024,Hydro,False,23.45,5.5
New Zealand,NZL,2024,Other renewables,False,8.93,0.0
New Zealand,NZL,2024,Other fossil,False,0.66,
"""


@pytest.fixture(autouse=True)
def mock_ember(adapter, monkeypatch):
    monkeypatch.setenv("EMBER_CAPACITY_KEY", "token")
    monkeypatch.setattr(EMBER, "sleep", lambda _: None)
    monkeypatch.setattr(EMBER, "_yearly_capacity_cache", None)
    adapter.register_uri(GET, EMBER.EMBER_YEARLY_CSV_URL, text=YEARLY_CSV)
    adapter.register_uri(
        GET,
        EMBER.EMBER_CAPACITY_URL,
        json={"data": [{"series": "Solar", "date": "2024-01", "capacity_gw": 1.5}]},
    )


@pytest.mark.parametrize(
    ("zone_key", "expected"),
    [
        # Other renewables and other fossil are both "unknown" and are summed
        ("FR", {"hydro": 24300, "unknown": 3910, "solar": 1500}),
        # Geothermal is missing from the capacity, so the mode is skipped
        ("KE", {"hydro": 890, "solar": 1500}),
        ("NZ", {"hydro": 5500, "solar": 1500}),
    ],
)
def test_fetch_production_capacity(session, zone_key, expected):
    capacity = EMBER.fetch_production_capacity(
        ZoneKey(zone_key), datetime(2024, 1, 1), session
    )

    assert {mode: data["value"] for mode, data in capacity.items()} == expected
