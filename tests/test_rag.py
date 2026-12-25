"""Offline contract tests for the API, Gemini client and vector store."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from backend import chat_router, prediction_api
from backend.history import Session
from backend.rag_service import rag

UID = "00000000-0000-4000-8000-000000000001"
HEADERS = {"Authorization": "Bearer test-session"}
QUESTION = {"user_id": UID, "message": "How much sleep did I log?"}


@pytest.fixture
def clients(monkeypatch):
    async def verified(credentials, claimed):
        if not credentials:
            raise HTTPException(401)
        if claimed != UID:
            raise HTTPException(403)
        return Session(UID, "test-session")

    async def no_history(session, day):
        return []

    db, generator = MagicMock(), MagicMock()
    generator.models.embed_content.return_value = SimpleNamespace(
        embeddings=[SimpleNamespace(values=[0.1] * 768)]
    )
    generator.aio.models.generate_content = AsyncMock(
        return_value=SimpleNamespace(text="You logged 7 hours.")
    )
    db.rpc.return_value.execute.return_value.data = [
        {
            "user_id": UID,
            "chunk_type": "daily_log",
            "chunk_date": "2024-02-01",
            "content": "Sleep 7 hours",
        }
    ]
    monkeypatch.setattr(chat_router, "verify", verified)
    monkeypatch.setattr(prediction_api, "verify", verified)
    monkeypatch.setattr(prediction_api, "previous_days", no_history)
    monkeypatch.setattr(rag, "supabase", db)
    monkeypatch.setattr(rag, "generator", generator)
    with TestClient(prediction_api.app) as client:
        yield client, db, generator


def test_verified_chat_uses_query_embedding_and_scoped_records(clients):
    api, db, gen = clients
    reply = api.post("/chat/message", headers=HEADERS, json=QUESTION)
    assert reply.status_code == 200
    assert reply.json()["retrieved_chunks"] == 1
    rpc, params = db.rpc.call_args.args
    assert rpc == "match_health_embeddings" and params["match_user_id"] == UID
    assert params["match_count"] == 5 and len(params["query_embedding"]) == 768
    assert (
        gen.models.embed_content.call_args.kwargs["config"].task_type
        == "RETRIEVAL_QUERY"
    )
    call = gen.aio.models.generate_content.call_args.kwargs
    payload = json.loads(call["contents"][-1].parts[0].text)
    assert payload["retrieved_records"][0]["content"] == "Sleep 7 hours"
    assert payload["current_context"] == {}
    assert "Sleep 7 hours" not in call["config"].system_instruction


def test_no_retrieval_from_claimed_id_alone(clients):
    api, db, gen = clients
    assert api.post("/chat/message", json=QUESTION).json()["retrieved_chunks"] == 0
    assert (
        api.post(
            "/chat/message", headers=HEADERS, json=QUESTION | {"user_id": "another"}
        ).status_code
        == 403
    )
    assert (
        api.post(
            "/chat/message", headers={"Authorization": "Bad"}, json=QUESTION
        ).status_code
        == 401
    )
    db.rpc.assert_not_called()
    gen.models.embed_content.assert_not_called()
    gen.aio.models.generate_content.assert_awaited_once()


def test_mixed_context_is_discarded(clients):
    api, db, gen = clients
    db.rpc.return_value.execute.return_value.data[0]["user_id"] = "other"
    assert (
        api.post("/chat/message", headers=HEADERS, json=QUESTION).json()[
            "retrieved_chunks"
        ]
        == 0
    )
    prompt = (
        gen.aio.models.generate_content.call_args.kwargs["contents"][-1].parts[0].text
    )
    assert "Sleep 7 hours" not in prompt


def test_verified_indexing(clients):
    from pathlib import Path

    api, db, gen = clients
    body = json.loads(
        (Path(__file__).resolve().parents[1] / "docs/checkin.json").read_text()
    )
    for route, payload in [
        ("/chat/embed/profile", {"age": 25}),
        ("/chat/embed/medication", {"name": "Sample", "dosage": "demo"}),
        ("/recommend", body),
    ]:
        response = api.post(route, json=payload | {"user_id": UID}, headers=HEADERS)
        assert response.status_code == 200, response.text
    calls = db.table.return_value.upsert.call_args_list
    assert [call.args[0]["chunk_type"] for call in calls] == [
        "profile",
        "medication",
        "daily_log",
        "recommendation",
    ]
    for call in calls:
        assert call.args[0]["user_id"] == UID
        assert call.kwargs["on_conflict"] == "user_id,chunk_type,chunk_key"
    assert (
        gen.models.embed_content.call_args.kwargs["config"].task_type
        == "RETRIEVAL_DOCUMENT"
    )


def test_failed_embedding_preserves_stored_version(clients):
    api, db, gen = clients
    gen.models.embed_content.return_value.embeddings[0].values = [0.0] * 768
    assert (
        api.post(
            "/chat/embed/profile", json={"user_id": UID}, headers=HEADERS
        ).status_code
        == 503
    )
    db.table.assert_not_called()


def test_unconfigured_chat():
    with TestClient(prediction_api.app) as api:
        assert not api.get("/").json()["rag_enabled"]
        assert api.post("/chat/message", json=QUESTION).status_code == 503


def test_offline_retrieval_is_profile_scoped():
    from machine_learning.inference.journal import Journal

    first, second = Journal(100), Journal(101)
    reply = first.answer("sleep hours")
    assert "2024-03-30" in reply and reply.count("sleep hours") == 3
    assert second.answer("sleep hours") != reply
    assert "No matching" in first.answer("weather")
