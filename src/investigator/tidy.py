"""Turn a recording's raw responses into Parquet files.

Run it again on any recording with:
    PYTHONPATH=src python -m investigator.tidy recordings/<folder>
"""

import argparse
import gzip
import json
from collections.abc import Iterable, Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pyarrow as pa
import pyarrow.parquet as pq

from investigator.tfl import LINE_STATUS

Row = dict[str, Any]

TIME = pa.timestamp("us", tz="UTC")
TEXT = pa.string()
INTEGER = pa.int64()

ARRIVALS = pa.schema(
    {
        "poll_id": TEXT,
        "fetched_at": TIME,
        "response_row": INTEGER,
        "prediction_id": TEXT,
        "vehicle_id": TEXT,
        "line_id": TEXT,
        "line_name": TEXT,
        "station_id": TEXT,
        "station_name": TEXT,
        "platform_name": TEXT,
        "direction": TEXT,
        "destination_id": TEXT,
        "destination_name": TEXT,
        "towards": TEXT,
        "current_location": TEXT,
        "time_to_station_s": INTEGER,
        "expected_arrival": TIME,
        "time_to_live": TIME,
        "tfl_timestamp": TIME,
        "tfl_sent_at": TIME,
        "tfl_read_at": TIME,
    }
)
LINE_STATUSES = pa.schema(
    {
        "poll_id": TEXT,
        "fetched_at": TIME,
        "line_id": TEXT,
        "line_name": TEXT,
        "status_index": INTEGER,
        "severity": INTEGER,
        "severity_description": TEXT,
        "reason": TEXT,
        "disruption_category": TEXT,
        "valid_from": TIME,
        "valid_to": TIME,
        "is_now": pa.bool_(),
        "validity_period_count": INTEGER,
    }
)
POLL_LOG = pa.schema(
    {
        "poll_id": TEXT,
        "target": TEXT,
        "requested_at": TIME,
        "fetched_at": TIME,
        "duration_ms": INTEGER,
        "status_code": INTEGER,
        "row_count": INTEGER,
        "outcome": TEXT,
        "error_type": TEXT,
        "response_bytes": INTEGER,
        "cache_age_s": INTEGER,
    }
)
ROWS_PER_GROUP = 50_000


class UnexpectedShape(ValueError):
    """The response was valid JSON, but not the list we expect."""


def parse_payload(target: str, body: bytes) -> list[Row]:
    """Read a response. Raises ValueError for bad JSON, UnexpectedShape for a wrong layout."""
    payload = json.loads(body)
    if not _is_list_of_objects(payload):
        raise UnexpectedShape(target)
    if target == LINE_STATUS and not all(
        _is_list_of_objects(line.get("lineStatuses")) for line in payload
    ):
        raise UnexpectedShape(target)
    return payload


def count_rows(target: str, payload: list[Row]) -> int:
    """Rows this response adds to its table."""
    if target == LINE_STATUS:
        return sum(len(line["lineStatuses"]) for line in payload)
    return len(payload)


def arrival_rows(poll_id: str, fetched_at: datetime | None, payload: list[Row]) -> Iterator[Row]:
    for position, item in enumerate(payload):
        timing = _object(item.get("timing"))
        yield {
            "poll_id": poll_id,
            "fetched_at": fetched_at,
            "response_row": position,
            "prediction_id": _text(item.get("id")),
            "vehicle_id": _text(item.get("vehicleId")),
            "line_id": _text(item.get("lineId")),
            "line_name": _text(item.get("lineName")),
            "station_id": _text(item.get("naptanId")),
            "station_name": _text(item.get("stationName")),
            "platform_name": _text(item.get("platformName")),
            "direction": _text(item.get("direction")),
            "destination_id": _text(item.get("destinationNaptanId")),
            "destination_name": _text(item.get("destinationName")),
            "towards": _text(item.get("towards")),
            "current_location": _text(item.get("currentLocation")),
            "time_to_station_s": _integer(item.get("timeToStation")),
            "expected_arrival": parse_time(item.get("expectedArrival")),
            "time_to_live": parse_time(item.get("timeToLive")),
            "tfl_timestamp": parse_time(item.get("timestamp")),
            "tfl_sent_at": parse_time(timing.get("sent")),
            "tfl_read_at": parse_time(timing.get("read")),
        }


def status_rows(poll_id: str, fetched_at: datetime | None, payload: list[Row]) -> Iterator[Row]:
    for line in payload:
        for position, status in enumerate(line["lineStatuses"]):
            periods = status.get("validityPeriods") or []
            first = _object(periods[0]) if periods else {}
            is_now = first.get("isNow")
            yield {
                "poll_id": poll_id,
                "fetched_at": fetched_at,
                "line_id": _text(line.get("id")),
                "line_name": _text(line.get("name")),
                "status_index": position,
                "severity": _integer(status.get("statusSeverity")),
                "severity_description": _text(status.get("statusSeverityDescription")),
                "reason": _text(status.get("reason")),
                "disruption_category": _text(_object(status.get("disruption")).get("category")),
                "valid_from": parse_time(first.get("fromDate")),
                "valid_to": parse_time(first.get("toDate")),
                "is_now": is_now if isinstance(is_now, bool) else None,
                "validity_period_count": len(periods),
            }


def parse_time(value: Any) -> datetime | None:
    """Read a TfL or poll log time as UTC. TfL sends year 1 when a time isn't set."""
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    if parsed.year == 1:
        return None
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)


def raw_path(folder: Path, poll_id: str, target: str) -> Path:
    return folder / "raw" / poll_id / f"{target}.json.gz"


def read_poll_log(folder: Path) -> list[Row]:
    """Read the log. A crash can cut off the last line, so only that one may be broken."""
    lines = (folder / "poll_log.jsonl").read_text(encoding="utf-8").splitlines()
    rows = []
    for number, line in enumerate(lines, start=1):
        try:
            rows.append(json.loads(line))
        except ValueError:
            if number != len(lines):
                raise
    return rows


def tidy(folder: Path) -> dict[str, int]:
    """Build the three Parquet files and return the rows in each."""
    log = read_poll_log(folder)
    good = [row for row in log if row["outcome"] == "ok"]

    def rows_from(make_rows, wanted: list[Row]) -> Iterator[Row]:
        for entry in wanted:
            poll_id, target = entry["poll_id"], entry["target"]
            body = gzip.decompress(raw_path(folder, poll_id, target).read_bytes())
            yield from make_rows(
                poll_id, parse_time(entry["fetched_at"]), parse_payload(target, body)
            )

    arrivals = [row for row in good if row["target"] != LINE_STATUS]
    statuses = [row for row in good if row["target"] == LINE_STATUS]
    log_rows = (
        row
        | {
            "requested_at": parse_time(row["requested_at"]),
            "fetched_at": parse_time(row["fetched_at"]),
        }
        for row in log
    )
    counts = {
        "arrivals": _write(
            folder / "arrivals.parquet", ARRIVALS, rows_from(arrival_rows, arrivals)
        ),
        "line_status": _write(
            folder / "line_status.parquet", LINE_STATUSES, rows_from(status_rows, statuses)
        ),
        "poll_log": _write(folder / "poll_log.parquet", POLL_LOG, log_rows),
    }
    for table, entries in (("arrivals", arrivals), ("line_status", statuses)):
        expected = sum(entry["row_count"] for entry in entries)
        if counts[table] != expected:
            raise RuntimeError(f"{table} has {counts[table]} rows, but the log says {expected}.")
    return counts


def _write(path: Path, schema: pa.Schema, rows: Iterable[Row]) -> int:
    """Write in batches to a temporary file, so a crash can't leave half a table."""
    temporary = path.with_suffix(".tmp")
    total = 0
    batch: list[Row] = []
    with pq.ParquetWriter(temporary, schema) as writer:
        for row in rows:
            batch.append(row)
            if len(batch) == ROWS_PER_GROUP:
                writer.write_table(pa.Table.from_pylist(batch, schema=schema))
                total += len(batch)
                batch = []
        if batch or total == 0:
            writer.write_table(pa.Table.from_pylist(batch, schema=schema))
            total += len(batch)
    temporary.replace(path)
    return total


def _is_list_of_objects(value: Any) -> bool:
    return isinstance(value, list) and all(isinstance(item, dict) for item in value)


def _object(value: Any) -> Row:
    return value if isinstance(value, dict) else {}


def _text(value: Any) -> str | None:
    return None if value is None else str(value)


def _integer(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Rebuild a recording's Parquet files.")
    parser.add_argument("folder", type=Path)
    print(tidy(parser.parse_args().folder))
