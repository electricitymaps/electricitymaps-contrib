from datetime import timedelta
from unittest.mock import patch

import pytest
from urllib3 import HTTPResponse

from electricitymap.contrib.parsers.lib.session import RateLimitedRetry, RateLimiter


@pytest.fixture
def sleeps():
    """The waits asked for, on a clock that does not move."""
    with (
        patch("time.sleep") as sleep,
        patch("time.monotonic", return_value=100.0),
    ):
        yield lambda: [call.args[0] for call in sleep.call_args_list]


def test_rate_limiter_spaces_out_calls(sleeps):
    limiter = RateLimiter(timedelta(seconds=2))
    for _ in range(3):
        limiter.wait()

    assert sleeps() == [0, 2, 4]


@pytest.mark.parametrize(("retry_after", "waited"), [("5", 5), ("52717", 60)])
def test_retry_caps_retry_after_and_takes_a_slot(sleeps, retry_after, waited):
    limiter = RateLimiter(timedelta(seconds=2))
    limiter.wait()
    retry = RateLimitedRetry(
        limiter,
        max_retry_after=timedelta(minutes=1),
        total=3,
        status_forcelist=[429],
    )
    response = HTTPResponse(status=429, headers={"Retry-After": retry_after})

    retry.increment("GET", "/", response=response).sleep(response)

    assert sleeps() == [0, waited, 2]
