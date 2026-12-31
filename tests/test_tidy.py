from datetime import UTC, datetime

import pyarrow as pa
import pytest

from conftest import fixture_bytes
from investigator.tidy import (
    ARRIVALS,
    LINE_STATUSES,
    UnexpectedShape,
    arrival_rows,
    count_rows,
    parse_payload,
    parse_time,
    status_rows,
)

FETCHED = datetime(2026, 12, 31, 14, 21, 6, tzinfo=UTC)


def test_arrivals_keep_every_row_even_when_ids_repeat():
    payload = parse_payload("victoria", fixture_bytes("arrivals_victoria.json"))
    rows = list(arrival_rows("p1", FETCHED, payload))

    assert len(rows) == 3
    assert rows[0]["prediction_id"] == rows[1]["prediction_id"]
    assert rows[0]["platform_name"] != rows[1]["platform_name"]
    assert [row["response_row"] for row in rows] == [0, 1, 2]
    assert rows[0]["fetched_at"] == FETCHED
    assert rows[0]["time_to_station_s"] == payload[0]["timeToStation"]
    assert rows[0]["tfl_timestamp"] == datetime(2026, 12, 31, 14, 19, 51, 941739, tzinfo=UTC)
    assert rows[0]["tfl_sent_at"] == datetime(2026, 12, 31, 14, 19, 51, tzinfo=UTC)
    assert rows[0]["direction"] is None
    assert rows[2]["direction"] is not None


def test_a_line_can_have_several_statuses():
    payload = parse_payload("line-status", fixture_bytes("line_status.json"))
    rows = list(status_rows("p1", FETCHED, payload))

    assert count_rows("line-status", payload) == len(rows) == 4
    assert [(row["line_id"], row["status_index"]) for row in rows] == [
        ("bakerloo", 0),
        ("central", 0),
        ("waterloo-city", 0),
        ("waterloo-city", 1),
    ]
    assert rows[0]["severity_description"] == "Minor Delays"
    assert rows[0]["disruption_category"] == "RealTime"
    assert rows[0]["valid_from"] == datetime(2026, 12, 31, 14, 3, 57, tzinfo=UTC)
    assert rows[0]["is_now"] is True
    assert (rows[1]["valid_from"], rows[1]["validity_period_count"]) == (None, 0)


@pytest.mark.parametrize(
    ("target", "make_rows", "schema", "name"),
    [
        ("victoria", arrival_rows, ARRIVALS, "arrivals_victoria.json"),
        ("line-status", status_rows, LINE_STATUSES, "line_status.json"),
    ],
)
def test_rows_match_the_table_columns(target, make_rows, schema, name):
    rows = list(make_rows("p1", FETCHED, parse_payload(target, fixture_bytes(name))))
    assert all(list(row) == schema.names for row in rows)
    pa.Table.from_pylist(rows, schema=schema).validate(full=True)


def test_empty_response_is_zero_rows():
    assert parse_payload("victoria", fixture_bytes("arrivals_empty.json")) == []


@pytest.mark.parametrize(
    ("target", "body"),
    [
        ("victoria", b"{}"),
        ("victoria", b"[1]"),
        ("line-status", b'[{"id": "victoria"}]'),
    ],
)
def test_wrong_layout_is_rejected(target, body):
    with pytest.raises(UnexpectedShape):
        parse_payload(target, body)


@pytest.mark.parametrize("value", [None, "", "not a time", "0001-01-01T00:00:00"])
def test_unset_times_are_empty(value):
    assert parse_time(value) is None


def test_times_are_converted_to_utc():
    noon = datetime(2026, 7, 1, 12, tzinfo=UTC)
    assert parse_time("2026-07-01T13:00:00+01:00") == noon
    assert parse_time("2026-07-01T12:00:00") == noon
