"""A terminal stays open for hours: it must not keep a database connection, and
no number of slow requests may leave the others waiting for one."""

from __future__ import annotations

import asyncio

import pytest
from fastapi.testclient import TestClient

from db.session import make_engine, make_session_factory
from engine.fake import FakeEngine
from main import create_app
from tests.conftest import make_settings


class Prompt:
    """A shell that does nothing."""

    def __init__(self) -> None:
        self.ended, self.said = asyncio.Event(), False

    async def read(self) -> bytes:
        if self.said:
            await self.ended.wait()
            return b""
        self.said = True
        return b"$ "

    async def hang_up(self, *, if_idle: bool = False) -> bool:
        self.ended.set()
        return True

    async def close(self) -> None:
        pass


@pytest.fixture
def open_terminals(monkeypatch):
    """Terminals that stay open until the browser leaves, without Docker."""

    async def open_shell(_engine, _state, _node, _container, _name):
        return Prompt()

    monkeypatch.setattr(FakeEngine, "open_shell", open_shell)


def test_an_open_terminal_keeps_no_connection(client, topology, wait_jobs, open_terminals):
    tid = topology["id"]
    assert client.post(f"/api/v1/topologies/{tid}/deploy").status_code == 202
    wait_jobs()
    pool = client.app.state.session_factory.kw["bind"].pool
    path = f"/api/v1/topologies/ws/{tid}/exec/hA"
    with client.websocket_connect(path) as one, client.websocket_connect(path) as two:
        for ws in (one, two):
            assert ws.receive_text().startswith("Connecting")
            assert '"type": "shell"' in ws.receive_text()
            assert ws.receive_bytes() == b"$ "
        assert pool.checkedout() == 0


def test_a_connection_is_always_to_be_had(tmp_path):
    with TestClient(create_app(make_settings(tmp_path), FakeEngine())):
        pass
    factory = make_session_factory(make_engine(f"sqlite:///{tmp_path / 'ae3gis.db'}"))
    factory.kw["bind"].pool._timeout = 0.1  # the old limit would show at once
    sessions = [factory() for _ in range(60)]
    try:
        for db in sessions:
            db.connection()
    finally:
        for db in sessions:
            db.close()
