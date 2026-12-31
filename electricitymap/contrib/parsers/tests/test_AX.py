from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import pytest

from electricitymap.contrib.parsers import AX


@pytest.mark.parametrize(
    ("now", "labels", "first_utc"),
    [
        # Just after midnight, the last reading still belongs to yesterday.
        ("2025-01-01T22:02Z", ["23:30", "23:45"], "2025-01-01T21:30Z"),
        # The clock jumps forward from 02:59 to 04:00.
        ("2025-03-30T01:17Z", ["02:45", "04:00", "04:15"], "2025-03-30T00:45Z"),
        # The two 03:00 readings can have identical values.
        (
            "2025-10-26T01:03Z",
            ["03:00", "03:15", "03:30", "03:45", "03:00"],
            "2025-10-26T00:00Z",
        ),
        # During the second 03:00, the latest sample may still be from the first.
        ("2025-10-26T01:03Z", ["03:30", "03:45"], "2025-10-26T00:30Z"),
        ("2025-10-26T01:03Z", ["02:45", "03:00"], "2025-10-25T23:45Z"),
    ],
)
def test_consumption_timestamps(now, labels, first_utc):
    rows = [{"time": label, "consumption": 42.0} for label in labels]
    with (
        patch.object(AX, "fetch_data", return_value=rows),
        patch.object(AX, "datetime", wraps=datetime) as clock,
    ):
        clock.now.side_effect = datetime.fromisoformat(now).astimezone
        events = AX.fetch_consumption()

    start = datetime.fromisoformat(first_utc)
    assert [event["datetime"].astimezone(UTC) for event in events] == [
        start + timedelta(minutes=15 * i) for i in range(len(labels))
    ]


@pytest.mark.parametrize(
    "labels",
    [
        [],
        ["02:45", "invalid"],
        ["02:15", "02:45"],
        ["03:30", "03:45"],  # These local times do not exist on this date.
    ],
)
def test_invalid_labels(labels):
    with patch.object(AX, "datetime", wraps=datetime) as clock:
        clock.now.side_effect = datetime.fromisoformat("2025-03-30T01:05Z").astimezone
        with pytest.raises(AX.ParserException, match="chart"):
            AX._timestamps(labels)


def test_series_alignment(session, requests_mock):
    requests_mock.get(
        AX.IFRAME_URL,
        text="""
        <script>
        var chart = {
            xAxis: {data: ["02:45", "04:00"]},
            series: [
                {data:[10,-20], markLine: {data: []}},
                {data:[1,2], markLine: {data: []}},
                {data:[3,4]},
                {data:[0.5,-0.75]},
                {data:[5,6]},
                {data:[7,8]}
            ]
        }
        </script>
        """,
    )
    with patch.object(AX, "datetime", wraps=datetime) as clock:
        clock.now.side_effect = datetime.fromisoformat("2025-03-30T01:05Z").astimezone
        production = AX.fetch_production(session=session)
        consumption = AX.fetch_consumption(session=session)
        sweden = AX.fetch_exchange("AX", "SE-SE3", session=session)
        finland = AX.fetch_exchange("AX", "FI", session=session)

    for series in (production, consumption, sweden, finland):
        assert [event["datetime"].astimezone(UTC) for event in series] == [
            datetime.fromisoformat("2025-03-30T00:45Z"),
            datetime.fromisoformat("2025-03-30T01:00Z"),
        ]
    assert [event["production"]["wind"] for event in production] == [5, 6]
    assert [event["production"]["oil"] for event in production] == [3, 4]
    assert [event["consumption"] for event in consumption] == [7, 8]
    assert [event["netFlow"] for event in sweden] == [-10, 20]
    assert [event["netFlow"] for event in finland] == [-1.5, -1.25]
