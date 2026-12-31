"""Record Tube arrivals and line status for a set time.

PYTHONPATH=src python -m investigator.collector --minutes 5
"""

import argparse
import gzip
import json
import logging
import math
import os
import sys
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pyarrow as pa
import pyarrow.parquet as pq
from dotenv import load_dotenv

from investigator.tfl import LINE_STATUS, TARGETS, FetchResult, TflClient
from investigator.tidy import UnexpectedShape, count_rows, parse_payload, raw_path, tidy

PROJECT = Path(__file__).resolve().parents[2]
INTERVAL_S = 30
WORKERS = 4
BACKOFF_S = (30, 60, 120, 240, 300)
MAX_REJECTED_POLLS = 3

log = logging.getLogger("investigator.collector")


class KeyRejected(Exception):
    """TfL won't accept the key, so there is no point carrying on."""


class Clock:
    """Real time. Tests swap in one that doesn't wait."""

    def now(self) -> datetime:
        return datetime.now(UTC)

    def monotonic(self) -> float:
        return time.monotonic()

    def sleep(self, seconds: float) -> None:
        time.sleep(seconds)


class Backoff:
    """Decides when a failing target may be asked again. Times are seconds into the run."""

    def __init__(self) -> None:
        self._failures: Counter[str] = Counter()
        self._retry_at: dict[str, float] = {}

    def ready(self, target: str, at: float) -> bool:
        return at >= self._retry_at.get(target, 0)

    def failed(self, target: str, at: float, retry_after_s: int | None) -> None:
        wait = BACKOFF_S[min(self._failures[target], len(BACKOFF_S) - 1)]
        self._failures[target] += 1
        self._retry_at[target] = at + max(wait, retry_after_s or 0)

    def succeeded(self, target: str) -> None:
        self._failures.pop(target, None)
        self._retry_at.pop(target, None)


class Recorder:
    def __init__(self, client: TflClient, folder: Path, clock: Clock) -> None:
        self._client = client
        self._folder = folder
        self._clock = clock
        self._backoff = Backoff()
        self._rejected_polls = 0

    def run(self, polls: int) -> None:
        """Poll on a fixed 30-second grid. A slow poll skips slots, and never bunches up."""
        started = self._clock.monotonic()
        slot = 0
        while slot < polls:
            wait = started + slot * INTERVAL_S - self._clock.monotonic()
            if wait > 0:
                self._clock.sleep(wait)
            self._poll(slot)
            elapsed = self._clock.monotonic() - started
            next_slot = max(slot + 1, math.ceil(elapsed / INTERVAL_S))
            if next_slot > slot + 1:
                log.warning("Poll overran, so %d were missed", next_slot - slot - 1)
            slot = next_slot

    def _poll(self, slot: int) -> None:
        at = slot * INTERVAL_S
        poll_id = self._clock.now().strftime("%Y%m%dT%H%M%SZ")
        ready = [target for target in TARGETS if self._backoff.ready(target, at)]
        with ThreadPoolExecutor(WORKERS) as pool:
            results = {result.target: result for result in pool.map(self._client.fetch, ready)}

        rows = []
        for target in TARGETS:
            result = results.get(target)
            row = self._save(poll_id, result) if result else _skipped_row(poll_id, target)
            rows.append(row)
            if row["outcome"] == "ok":
                self._backoff.succeeded(target)
            elif result:
                self._backoff.failed(target, at, result.retry_after_s)
        with (self._folder / "poll_log.jsonl").open("a", encoding="utf-8") as file:
            file.writelines(json.dumps(row) + "\n" for row in rows)
        _report(poll_id, rows)
        self._check_key(slot, list(results.values()))

    def _save(self, poll_id: str, result: FetchResult) -> dict[str, Any]:
        """Keep the response exactly as it came, and describe it for the poll log."""
        if result.body is not None:
            path = raw_path(self._folder, poll_id, result.target)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(gzip.compress(result.body))
        error_type, row_count = result.error_type, None
        if error_type is None:
            try:
                row_count = count_rows(result.target, parse_payload(result.target, result.body))
            except UnexpectedShape:
                error_type = "unexpected_shape"
            except ValueError:
                error_type = "bad_json"
        return {
            "poll_id": poll_id,
            "target": result.target,
            "requested_at": result.requested_at.isoformat(),
            "fetched_at": result.fetched_at.isoformat() if result.fetched_at else None,
            "duration_ms": result.duration_ms,
            "status_code": result.status_code,
            "row_count": row_count,
            "outcome": "failed" if error_type else "ok",
            "error_type": error_type,
            "response_bytes": None if result.body is None else len(result.body),
            "cache_age_s": result.cache_age_s,
        }

    def _check_key(self, slot: int, results: list[FetchResult]) -> None:
        rejected = [result for result in results if result.key_rejected]
        if slot == 0 and rejected:
            raise KeyRejected(
                f"TfL rejected the key on the first poll (HTTP {rejected[0].status_code}). "
                "Check TFL_APP_KEY in .env."
            )
        if not results:
            return  # Everything was backing off, which says nothing about the key.
        self._rejected_polls = self._rejected_polls + 1 if len(rejected) == len(results) else 0
        if self._rejected_polls == MAX_REJECTED_POLLS:
            raise KeyRejected(
                f"TfL rejected every request in {MAX_REJECTED_POLLS} polls in a row, "
                "so the recording stopped early."
            )


def _skipped_row(poll_id: str, target: str) -> dict[str, Any]:
    empty = ("requested_at", "fetched_at", "duration_ms", "status_code", "row_count")
    return {
        "poll_id": poll_id,
        "target": target,
        **dict.fromkeys(empty),
        "outcome": "skipped_backoff",
        "error_type": None,
        "response_bytes": None,
        "cache_age_s": None,
    }


def _report(poll_id: str, rows: list[dict[str, Any]]) -> None:
    good = [row for row in rows if row["outcome"] == "ok"]
    arrivals = sum(row["row_count"] for row in good if row["target"] != LINE_STATUS)
    log.info("%s: %d of %d ok, %d arrivals", poll_id, len(good), len(rows), arrivals)
    for row in rows:
        if row["outcome"] == "failed":
            log.warning("  %s: %s, status %s", row["target"], row["error_type"], row["status_code"])
        elif row["outcome"] == "skipped_backoff":
            log.warning("  %s: skipped, backing off", row["target"])


def files_with_key(folder: Path, client: TflClient) -> list[str]:
    """Search a recording for the key, looking inside compressed files."""
    found = []
    for path in sorted(folder.rglob("*")):
        if not path.is_file():
            continue
        contents = [path.read_bytes()]
        if path.suffix == ".gz":
            contents.append(gzip.decompress(contents[0]))
        elif path.suffix == ".parquet":
            table = pq.read_table(path)
            for column in table.itercolumns():
                if pa.types.is_string(column.type):
                    contents += [text.encode() for text in column.unique().to_pylist() if text]
        if any(client.contains_key(content) for content in contents):
            found.append(str(path.relative_to(folder)))
    return found


def record(client: TflClient, parent: Path, polls: int, clock: Clock) -> int:
    """Make one recording and return the exit code."""
    folder = parent / clock.now().strftime("%Y%m%dT%H%M%SZ")
    folder.mkdir(parents=True)
    log.info("Recording %d polls to %s", polls, folder)
    exit_code = 0
    try:
        Recorder(client, folder, clock).run(polls)
    except KeyRejected as error:
        log.error("%s", error)
        exit_code = 1
    except KeyboardInterrupt:
        log.warning("Stopped by you. Saving what was recorded.")

    if (folder / "poll_log.jsonl").exists():
        for table, rows in tidy(folder).items():
            size_kb = (folder / f"{table}.parquet").stat().st_size / 1024
            log.info("%s: %d rows, %.0f KB", table, rows, size_kb)
        statuses = pq.read_table(folder / "line_status.parquet", columns=["severity_description"])
        seen = sorted(filter(None, statuses.column(0).unique().to_pylist()))
        log.info("Line statuses seen: %s", ", ".join(seen) or "none")

    leaks = files_with_key(folder, client)
    if leaks:
        log.error("Key search: FOUND in %s. Don't share this recording.", ", ".join(leaks))
        return 1
    log.info("Key search: not found")
    return exit_code


def _minutes(value: str) -> float:
    minutes = float(value)
    if not (math.isfinite(minutes) and minutes > 0):
        raise argparse.ArgumentTypeError("must be more than 0")
    return minutes


def main() -> int:
    parser = argparse.ArgumentParser(description="Record Tube arrivals and line status.")
    parser.add_argument("--minutes", type=_minutes, required=True, help="how long to record")
    arguments = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(message)s")

    load_dotenv(PROJECT / ".env")
    key = os.environ.get("TFL_APP_KEY", "").strip()
    if not key:
        log.error("TFL_APP_KEY is missing. Add it to .env.")
        return 1
    polls = max(1, round(arguments.minutes * 60 / INTERVAL_S))
    client = TflClient(key)
    try:
        return record(client, PROJECT / "recordings", polls, Clock())
    finally:
        client.close()


if __name__ == "__main__":
    sys.exit(main())
