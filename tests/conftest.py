"""Safety guards for every test: no real network access."""

import pytest
import requests


@pytest.fixture(autouse=True)
def block_real_http(monkeypatch):
    """Tests that forget to mock requests must fail instead of reaching a real device."""

    def refuse(*_args, **_kwargs):
        msg = "test attempted a real HTTP request; mock requests.get"
        raise RuntimeError(msg)

    monkeypatch.setattr(requests.sessions.Session, "request", refuse)
