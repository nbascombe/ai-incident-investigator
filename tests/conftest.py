import socket
from pathlib import Path

import httpx
import pytest

from investigator.tfl import TflClient

FIXTURES = Path(__file__).parent / "fixtures"
# Not a real key. The symbols check that the URL-encoded form is caught too.
FAKE_KEY = "fake-key/with+odd=symbols&123"


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("A test tried to use the network")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket.socket, "connect_ex", refuse)
    monkeypatch.setattr(socket, "getaddrinfo", refuse)


@pytest.fixture
def make_client():
    clients = []

    def make(handler):
        client = TflClient(FAKE_KEY, transport=httpx.MockTransport(handler))
        clients.append(client)
        return client

    yield make
    for client in clients:
        client.close()


def fixture_bytes(name):
    return (FIXTURES / name).read_bytes()


def target_of(request):
    """Work out which target a request is for."""
    parts = request.url.path.split("/")
    return "line-status" if parts[-1] == "Status" else parts[2]


def normal_reply(request):
    name = "line_status" if target_of(request) == "line-status" else "arrivals_victoria"
    return httpx.Response(200, content=fixture_bytes(f"{name}.json"), headers={"Age": "41"})
