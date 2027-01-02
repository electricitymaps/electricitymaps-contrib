import pytest
from requests import Session
from requests.adapters import HTTPAdapter, Retry

from electricitymap.contrib.parsers.lib.config import (
    ProductionModes,
    StorageModes,
    retry_policy,
)


def test_ProductionModes_enum_values(snapshot):
    assert snapshot == ProductionModes.values()


def test_ProductionModes_enum_names(snapshot):
    assert snapshot == ProductionModes.names()


def test_ProductionModes_enum_items(snapshot):
    assert snapshot == ProductionModes.items()


def test_StorageModes_enum_values(snapshot):
    assert snapshot == StorageModes.values()


def test_StorageModes_enum_names(snapshot):
    assert snapshot == StorageModes.names()


def test_StorageModes_enum_items(snapshot):
    assert snapshot == StorageModes.items()


def test_retry_policy_restores_adapters_on_exception():
    session = Session()
    original_https = HTTPAdapter()
    session.mount("https://", original_https)
    original_http_retries = session.adapters["http://"].max_retries

    @retry_policy(Retry(total=3))
    def boom(zone_key, session=None):
        raise RuntimeError("boom")

    with pytest.raises(RuntimeError, match="boom"):
        boom("DE", session=session)

    assert (
        session.adapters["https://"].max_retries.total
        == original_https.max_retries.total
    )
    assert session.adapters["http://"].max_retries.total == original_http_retries.total
