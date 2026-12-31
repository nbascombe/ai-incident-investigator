import gzip
import json
import logging
from collections import Counter
from datetime import UTC, datetime, timedelta

import httpx
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from conftest import FAKE_KEY, fixture_bytes, normal_reply, target_of
from investigator import collector
from investigator.collector import Backoff, files_with_key, record
from investigator.tfl import TARGETS
from investigator.tidy import tidy


class FakeClock:
    """Moves on when asked to sleep, so tests don't wait."""

    def __init__(self):
        self.seconds = 0.0

    def now(self):
        return datetime(2026, 12, 31, 15, tzinfo=UTC) + timedelta(seconds=self.seconds)

    def monotonic(self):
        return self.seconds

    def sleep(self, seconds):
        self.seconds += seconds


@pytest.fixture
def run(make_client, tmp_path):
    """Record with a fake TfL. The reply function gets the request and the current time."""

    def run(reply, polls, clock=None):
        clock = clock or FakeClock()
        client = make_client(lambda request: reply(request, clock.seconds))
        code = record(client, tmp_path, polls, clock)
        [folder] = tmp_path.iterdir()
        return code, folder

    return run


def table(folder, name):
    return pq.read_table(folder / f"{name}.parquet").to_pylist()


def test_normal_recording(run):
    code, folder = run(lambda request, at: normal_reply(request), polls=2)

    assert code == 0
    assert len(table(folder, "arrivals")) == 2 * 11 * 3
    assert len(table(folder, "line_status")) == 2 * 4
    log = table(folder, "poll_log")
    assert len(log) == 2 * 12
    assert {row["outcome"] for row in log} == {"ok"}
    assert {row["poll_id"] for row in log} == {"20261231T150000Z", "20261231T150030Z"}
    assert {row["cache_age_s"] for row in log} == {41}
    raw = folder / "raw" / "20261231T150000Z" / "victoria.json.gz"
    assert gzip.decompress(raw.read_bytes()) == fixture_bytes("arrivals_victoria.json")


def test_empty_reply_is_zero_rows_but_a_failure_is_not(run):
    def reply(request, at):
        if target_of(request) == "victoria":
            return httpx.Response(200, content=fixture_bytes("arrivals_empty.json"))
        if target_of(request) == "central":
            raise httpx.ReadTimeout("too slow")
        if target_of(request) == "circle":
            return httpx.Response(500, content=fixture_bytes("error_500.json"))
        if target_of(request) == "district":
            return httpx.Response(200, text="<html>")
        if target_of(request) == "jubilee":
            return httpx.Response(200, text="{}")
        return normal_reply(request)

    code, folder = run(reply, polls=1)
    log = {row["target"]: row for row in table(folder, "poll_log")}

    assert code == 0
    assert (log["victoria"]["outcome"], log["victoria"]["row_count"]) == ("ok", 0)
    assert {name: row["error_type"] for name, row in log.items() if row["outcome"] == "failed"} == {
        "central": "timeout",
        "circle": "http_error",
        "district": "bad_json",
        "jubilee": "unexpected_shape",
    }
    assert all(row["row_count"] is None for row in log.values() if row["outcome"] == "failed")
    assert log["central"]["status_code"] is None
    assert log["circle"]["status_code"] == 500


def test_failing_line_backs_off_and_recovers(run):
    asked = []

    def reply(request, at):
        if target_of(request) == "victoria":
            asked.append(at)
            if at < 200:
                return httpx.Response(500)
        return normal_reply(request)

    _, folder = run(reply, polls=9)
    outcomes = [r["outcome"] for r in table(folder, "poll_log") if r["target"] == "victoria"]

    assert asked == [0, 30, 90, 210, 240]
    assert outcomes == [
        "failed",
        "failed",
        "skipped_backoff",
        "failed",
        "skipped_backoff",
        "skipped_backoff",
        "skipped_backoff",
        "ok",
        "ok",
    ]


def test_backoff_stops_growing_at_five_minutes_and_respects_retry_after():
    backoff, at, waits = Backoff(), 0, []
    for _ in range(7):
        backoff.failed("victoria", at, None)
        wait = next(s for s in range(0, 1000, 30) if backoff.ready("victoria", at + s))
        waits.append(wait)
        at += wait
    assert waits == [30, 60, 120, 240, 300, 300, 300]

    backoff.succeeded("victoria")
    backoff.failed("victoria", 0, 600)
    assert not backoff.ready("victoria", 599)
    assert backoff.ready("victoria", 600)


@pytest.mark.parametrize("status", [401, 403])
def test_rejected_key_on_the_first_poll_stops_at_once(run, caplog, status):
    caplog.set_level(logging.INFO)
    asked = []

    def reply(request, at):
        asked.append(at)
        return httpx.Response(status)

    code, folder = run(reply, polls=10)

    assert code == 1
    assert asked == [0] * 12
    assert len(table(folder, "poll_log")) == 12
    assert f"rejected the key on the first poll (HTTP {status})" in caplog.text
    assert "TFL_APP_KEY" in caplog.text


@pytest.mark.parametrize("status", [401, 403])
def test_later_rejections_back_off_then_stop_after_three_full_polls(run, caplog, status):
    caplog.set_level(logging.INFO)
    asked = Counter()

    def reply(request, at):
        asked[at] += 1
        return httpx.Response(status) if at >= 30 else normal_reply(request)

    code, folder = run(reply, polls=20)

    assert code == 1
    # Rejected at 30, 60 and 120 seconds. The skipped poll at 90 doesn't reset the count.
    assert asked == {0: 12, 30: 12, 60: 12, 120: 12}
    assert "every request in 3 polls in a row" in caplog.text
    assert len(table(folder, "arrivals")) == 11 * 3


def test_one_rejected_line_later_on_does_not_stop_the_run(run):
    def reply(request, at):
        if at >= 30 and target_of(request) == "victoria":
            return httpx.Response(403)
        return normal_reply(request)

    code, folder = run(reply, polls=20)
    log = table(folder, "poll_log")

    assert code == 0
    assert len(log) == 20 * 12
    assert {row["outcome"] for row in log if row["target"] == "victoria"} == {
        "ok",
        "failed",
        "skipped_backoff",
    }


def test_a_poll_that_succeeds_resets_the_rejection_count(run):
    # Rejected at 30 and 60, fine at 120, then rejected at 150 and 180.
    rejected_at = {30, 60, 150, 180}

    def reply(request, at):
        return httpx.Response(403) if at in rejected_at else normal_reply(request)

    code, _ = run(reply, polls=9)
    assert code == 0


def test_slow_poll_skips_its_missed_slot(run):
    clock = FakeClock()

    def reply(request, at):
        if at == 0 and target_of(request) == "line-status":
            clock.seconds = 40
        return normal_reply(request)

    _, folder = run(reply, polls=4, clock=clock)
    assert sorted({row["poll_id"][9:15] for row in table(folder, "poll_log")}) == [
        "150000",
        "150100",
        "150130",
    ]


def test_ctrl_c_keeps_what_was_recorded(run):
    class Interrupted(FakeClock):
        def sleep(self, seconds):
            raise KeyboardInterrupt

    code, folder = run(lambda request, at: normal_reply(request), polls=5, clock=Interrupted())
    assert code == 0
    assert len(table(folder, "arrivals")) == 11 * 3


def test_tables_can_be_rebuilt_after_a_crash_cut_off_the_log(run):
    _, folder = run(lambda request, at: normal_reply(request), polls=1)
    (folder / "arrivals.parquet").unlink()
    with (folder / "poll_log.jsonl").open("a") as file:
        file.write('{"poll_id": "2026')

    assert tidy(folder) == {"arrivals": 33, "line_status": 4, "poll_log": 12}


def test_key_never_appears_in_output_or_files(run, make_client, caplog, capsys):
    caplog.set_level(logging.DEBUG)

    def reply(request, at):
        target = target_of(request)
        if target == "victoria":
            return httpx.Response(200, content=fixture_bytes("arrivals_empty.json"))
        if target == "central":
            raise httpx.ReadTimeout(f"timed out: {request.url}")
        if target == "circle":
            raise httpx.ConnectError(f"no route: {request.url}")
        if target == "district":
            return httpx.Response(500, text=f"Error for {request.url}")
        if target == "jubilee":
            return httpx.Response(500, content=fixture_bytes("error_500.json"))
        return normal_reply(request)

    code, folder = run(reply, polls=3)
    captured = capsys.readouterr()
    everything = f"{caplog.text}{captured.out}{captured.err}".encode()

    assert code == 0
    assert not make_client(normal_reply).contains_key(everything)
    assert "Key search: not found" in caplog.text
    assert files_with_key(folder, make_client(normal_reply)) == []


def test_key_search_finds_a_planted_key(make_client, tmp_path):
    client = make_client(normal_reply)
    url = str(httpx.URL("https://api.tfl.gov.uk/", params={"app_key": FAKE_KEY}))
    (tmp_path / "plain.txt").write_text(FAKE_KEY)
    (tmp_path / "url.txt").write_text(url)
    (tmp_path / "raw.json.gz").write_bytes(gzip.compress(FAKE_KEY.encode()))
    pq.write_table(pa.table({"text": ["fine", FAKE_KEY]}), tmp_path / "table.parquet")
    (tmp_path / "clean.txt").write_text("nothing here")

    assert files_with_key(tmp_path, client) == [
        "plain.txt",
        "raw.json.gz",
        "table.parquet",
        "url.txt",
    ]


def test_missing_key_gives_a_clear_message(monkeypatch, caplog):
    monkeypatch.setattr(collector, "load_dotenv", lambda path: None)
    monkeypatch.delenv("TFL_APP_KEY", raising=False)
    monkeypatch.setattr("sys.argv", ["collector", "--minutes", "5"])
    assert collector.main() == 1
    assert "TFL_APP_KEY is missing" in caplog.text


def test_log_lines_are_valid_json_with_every_target(run):
    _, folder = run(lambda request, at: normal_reply(request), polls=1)
    lines = (folder / "poll_log.jsonl").read_text().splitlines()
    assert [json.loads(line)["target"] for line in lines] == list(TARGETS)
