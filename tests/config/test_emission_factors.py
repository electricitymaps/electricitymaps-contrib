from datetime import UTC, datetime

import pandas as pd
import pytest

from electricitymap.contrib.config import CO2EQ_PARAMETERS_DIRECT
from electricitymap.contrib.config.emission_factors_lookup import (
    get_emission_factors_with_metadata_all_years,
    get_zone_specific_co2eq_parameter,
)


def test_all_emission_factor_error(snapshot):
    _, errors = get_emission_factors_with_metadata_all_years()
    if errors:
        df = pd.DataFrame(errors).sort_values(
            by=[
                "mode",
                "zone_key",
                "dt",
            ]
        )
        serialized = df.to_csv(index=False)
    else:
        serialized = []
    assert snapshot == serialized
    assert not len(errors)


def test_all_emission_factors(snapshot):
    efs, _ = get_emission_factors_with_metadata_all_years()
    efs = sorted(ef.json(by_alias=True) for ef in efs)
    assert snapshot == efs


def test_get_zone_specific_co2eq_parameter_identical_return():
    zone_key = "AT"
    year = 2024
    dt = datetime(year=year, month=1, day=1, tzinfo=UTC)
    mode = "coal"

    res1 = get_zone_specific_co2eq_parameter(
        co2eq_parameters=CO2EQ_PARAMETERS_DIRECT,
        zone_key=zone_key,
        key="emissionFactors",
        sub_key=mode,
        dt=dt,
    )

    res2 = get_zone_specific_co2eq_parameter(
        co2eq_parameters=CO2EQ_PARAMETERS_DIRECT,
        zone_key=zone_key,
        key="emissionFactors",
        sub_key=mode,
        dt=dt,
        metadata=True,
    )

    assert res1["value"] == res2["value"]


def test_newfoundland_and_labrador_fallback_mix():
    mix = get_zone_specific_co2eq_parameter(
        co2eq_parameters=CO2EQ_PARAMETERS_DIRECT,
        zone_key="CA-NL",
        key="fallbackZoneMixes",
        sub_key="powerOriginRatios",
        dt=datetime(2023, 7, 1, tzinfo=UTC),
    )

    # Utility MWh in Canada's 2026 National Inventory Report, Table A7-2.
    # Statistics Canada 25-10-0084-02 identifies the thermal output as petroleum.
    assert mix["value"] == pytest.approx(
        {
            "hydro": 42_170_563 / 43_122_643,
            "oil": 779_821 / 43_122_643,
            "wind": 172_259 / 43_122_643,
        },
        abs=5e-8,
    )
