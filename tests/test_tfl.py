import logging
import socket
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime

import httpx
import pytest

from conftest import FAKE_KEY, fixture_bytes, normal_reply
from investigator.tfl import TARGETS, TflClient


def test_network_is_blocked():
    with pytest.raises(AssertionError, match="network"):
        socket.create_connection(("example.com", 443))


def test_there_are_twelve_targets():
    assert len(TARGETS) == len(set(TARGETS)) == 12


def test_normal_response_is_returned_unchanged(make_client):
    requests = []

    def reply(request):
        requests.append(request)
        return normal_reply(request)

    result = make_client(reply).fetch("victoria")

    assert result.body == fixture_bytes("arrivals_victoria.json")
    assert (result.status_code, result.cache_age_s, result.error_type) == (200, 41, None)
    assert result.fetched_at >= result.requested_at
    assert requests[0].url.path == "/Line/victoria/Arrivals"
    assert requests[0].url.params["app_key"] == FAKE_KEY


def test_line_status_path(make_client):
    paths = []

    def reply(request):
        paths.append(request.url.path)
        return normal_reply(request)

    make_client(reply).fetch("line-status")
    assert paths == ["/Line/Mode/tube/Status"]


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (httpx.ReadTimeout, "timeout"),
        (httpx.ConnectError, "network_error"),
        (RuntimeError, "unexpected_error"),
    ],
)
def test_exceptions_become_error_types_without_the_key(make_client, error, expected):
    def reply(request):
        raise error(f"failed for {request.url}")

    result = make_client(reply).fetch("victoria")
    assert result.error_type == expected
    assert (result.status_code, result.fetched_at, result.body) == (None, None, None)
    assert FAKE_KEY not in repr(result)


@pytest.mark.parametrize(
    ("status", "expected"),
    [(401, "key_rejected"), (403, "key_rejected"), (429, "http_error"), (500, "http_error")],
)
def test_error_statuses(make_client, status, expected):
    client = make_client(lambda request: httpx.Response(status, headers={"Retry-After": "90"}))
    result = client.fetch("victoria")
    assert (result.status_code, result.error_type, result.retry_after_s) == (status, expected, 90)


def test_retry_after_can_be_a_date(make_client):
    when = format_datetime(datetime.now(UTC) + timedelta(seconds=120), usegmt=True)
    client = make_client(lambda request: httpx.Response(503, headers={"Retry-After": when}))
    assert 115 <= client.fetch("victoria").retry_after_s <= 121


def test_redirects_are_not_followed(make_client):
    requests = []

    def reply(request):
        requests.append(request)
        return httpx.Response(302, headers={"Location": "https://example.com/"})

    assert make_client(reply).fetch("victoria").error_type == "http_error"
    assert len(requests) == 1


def test_a_body_containing_the_key_is_dropped(make_client):
    client = make_client(lambda request: httpx.Response(500, text=f"Bad URL {request.url}"))
    result = client.fetch("victoria")
    assert result.body is None
    assert result.error_type == "key_in_body"


def test_httpx_stays_quiet_at_debug_level(make_client, caplog):
    caplog.set_level(logging.DEBUG)
    make_client(normal_reply).fetch("victoria")
    assert not caplog.records
    assert not logging.getLogger("httpcore.http11").isEnabledFor(logging.CRITICAL)


def test_client_hides_its_key(make_client):
    assert FAKE_KEY not in repr(make_client(normal_reply))
    with pytest.raises(ValueError, match="empty"):
        TflClient("")
