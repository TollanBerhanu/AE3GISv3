"""Explaining a tutorial's command: who may ask, and what the model is asked."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from engine.fake import FakeEngine
from main import create_app
from services.agent import explain as explain_service
from services.agent.llm.anthropic import AnthropicProvider
from services.agent.llm.base import Message, Turn
from services.agent.llm.fake import FakeProvider, reply
from services.agent.prompts import EXPLAIN
from tests.conftest import ADMIN_PASSWORD, Classroom, make_settings

URL = "/api/v1/agent/explain"
TEXT = "Scans ports.\n\n- `-sS`: sends only the SYN"


@pytest.fixture(autouse=True)
def _fresh_script():
    FakeProvider.reset()
    yield
    FakeProvider.reset()


@pytest.fixture
def agent_client(tmp_path: Path, fake_engine: FakeEngine):
    app = create_app(make_settings(tmp_path, agent_provider="fake"), fake_engine)
    with TestClient(app) as c:
        yield c


def test_explains_the_command_without_tools_or_a_chat(agent_client):
    c = agent_client
    FakeProvider.script.append(reply(f"\n{TEXT}\n"))
    r = c.post(URL, json={"command": "nmap -sS 10.0.2.5", "before": ["ssh root@10.0.1.5"]})
    assert r.status_code == 200, r.text
    assert r.json() == {"explanation": TEXT}
    seen = FakeProvider.calls[0]
    assert seen["system"] == EXPLAIN and seen["tools"] == []
    asked = seen["history"][0].content["text"]
    assert asked.index("ssh root@10.0.1.5") < asked.index("<command>\nnmap -sS 10.0.2.5")
    assert c.get("/api/v1/agent/chats").json() == []


def test_the_first_command_names_no_earlier_ones(agent_client):
    agent_client.post(URL, json={"command": "id"})
    assert "earlier_commands" not in FakeProvider.calls[0]["history"][0].content["text"]


@pytest.mark.parametrize("command", ["", "  \n", "x" * 8001])
def test_a_command_is_needed_and_bounded(agent_client, command):
    assert agent_client.post(URL, json={"command": command}).status_code == 422
    assert FakeProvider.calls == []


def test_off_until_the_agent_is_configured(client):
    r = client.post(URL, json={"command": "id"})
    assert r.status_code == 409 and r.json()["code"] == "agent_off"


def test_a_student_needs_the_tutor(tmp_path: Path, fake_engine: FakeEngine):
    app = create_app(
        make_settings(tmp_path, admin_password=ADMIN_PASSWORD, agent_provider="fake"), fake_engine
    )
    with TestClient(app) as c:
        room = Classroom(c, app)
        alice = room.student("alice")
        assert c.post(URL, json={"command": "id"}).status_code == 401
        r = c.post(URL, json={"command": "id"}, headers=alice)
        assert r.status_code == 403 and r.json()["code"] == "tutor_off"
        assert FakeProvider.calls == []
        r = c.put("/api/v1/class", json={"tutor_enabled": True}, headers=room.admin)
        assert r.status_code == 200, r.text
        assert c.post(URL, json={"command": "id"}, headers=alice).status_code == 200


def _refused() -> Turn:
    return Turn(text="", tool_calls=[], stop_reason="refusal", refusal="Not this one.")


def _cut_off() -> Turn:
    return Turn(text="Scans po", tool_calls=[], stop_reason="max_tokens")


@pytest.mark.parametrize(
    ("turn", "detail"),
    [(_refused(), "Not this one."), (_cut_off(), "no complete"), (reply("  "), "no complete")],
)
def test_an_unusable_answer_is_an_error(agent_client, turn, detail):
    FakeProvider.script.append(turn)
    r = agent_client.post(URL, json={"command": "id"})
    assert r.status_code == 502 and r.json()["code"] == "agent_failed"
    assert detail in r.json()["detail"]


def test_a_slow_model_times_out(agent_client, monkeypatch):
    monkeypatch.setattr(explain_service, "TIMEOUT_S", 0.05)
    FakeProvider.delay = 1.0
    r = agent_client.post(URL, json={"command": "id"})
    assert r.status_code == 502 and "too long" in r.json()["detail"]


def test_claude_gets_no_tools_field_when_there_are_none():
    params = AnthropicProvider(api_key="x").params("s", [Message("user", {"text": "hi"})], [])
    assert "tools" not in params
