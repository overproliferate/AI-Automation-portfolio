"""Offline tests for doc-qa-app. No API key and no network."""
import json
import os
import sys
import tempfile
from pathlib import Path

from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "doc-qa-app"))
os.environ["DOCQA_DATA"] = tempfile.mkdtemp(prefix="docqa-import-")
os.environ.pop("DOCQA_LLM_API_KEY", None)

from docqa.chunking import chunk_text
from docqa.llm import chat_messages, llm_configured
from docqa.main import create_app


def _client(tmp_path, monkeypatch):
    monkeypatch.setenv("DOCQA_DATA", str(tmp_path))
    monkeypatch.delenv("DOCQA_LLM_API_KEY", raising=False)
    return TestClient(create_app())


def test_chunk_text_splits_a_long_paragraph():
    chunks = chunk_text("word " * 400, size=200, overlap=20)
    assert len(chunks) > 1
    assert all(chunks)


def test_chunk_text_keeps_a_short_note_together():
    text = "EXAMPLE DATA.\n\nThe room opens on Tuesday."
    assert chunk_text(text) == ["EXAMPLE DATA.\n\nThe room opens on Tuesday."]


def test_health_is_offline_without_a_key(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    body = client.get("/health").json()
    assert body["ok"] is True
    assert body["mode"] == "offline"
    assert llm_configured() is False


def test_empty_library_ask(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    res = client.post("/api/ask", json={"question": "When does the room open?"})
    assert res.status_code == 200
    assert res.json()["citations"] == []
    assert "No documents" in res.json()["answer"]


def test_empty_question_is_rejected(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    assert client.post("/api/ask", json={"question": "   "}).status_code == 422


def test_rejects_unsupported_upload(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    res = client.post("/api/documents", files={"file": ("notes.json", b"{}", "application/json")})
    assert res.status_code == 415


def test_upload_markdown_and_ask_cites_it(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    sample = (ROOT / "doc-qa-app" / "sample_docs" / "northwind-reading-room.md").read_bytes()
    up = client.post("/api/documents", files={"file": ("northwind-reading-room.md", sample, "text/markdown")})
    assert up.status_code == 200
    assert up.json()["chunks"] >= 1
    res = client.post("/api/ask", json={"question": "When is the Northwind Reading Room open?"})
    body = res.json()
    assert res.status_code == 200
    assert body["mode"] == "offline"
    assert "Tuesday" in body["answer"]
    assert body["citations"]
    assert body["citations"][0]["filename"] == "northwind-reading-room.md"
    assert "Tuesday" in body["citations"][0]["text"]


def test_examples_endpoint_indexes_sample_set(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    res = client.post("/api/documents/examples")
    assert res.status_code == 200
    names = {item["filename"] for item in res.json()["loaded"]}
    assert "northwind-reading-room.md" in names
    assert "lumen-kettle.txt" in names
    assert "harbor-bells.pdf" in names
    kettle = client.post("/api/ask", json={"question": "How do I descale the Lumen Kettle?"})
    assert "vinegar" in kettle.json()["answer"].lower()
    bell = client.post("/api/ask", json={"question": "When is the fictional harbor bell rung?"})
    assert bell.json()["mode"] == "offline"
    assert any(hit["filename"] == "harbor-bells.pdf" for hit in bell.json()["citations"])
    assert "dusk" in bell.json()["answer"].lower() or any("dusk" in hit["text"].lower() for hit in bell.json()["citations"])


def test_page_has_the_offline_controls(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    html = client.get("/").text
    assert "Load example documents" in html
    assert "Document" in html


def test_llm_path_uses_configured_endpoint_without_network(tmp_path, monkeypatch):
    monkeypatch.setenv("DOCQA_DATA", str(tmp_path))
    monkeypatch.setenv("DOCQA_LLM_API_KEY", "test-only")
    monkeypatch.setenv("DOCQA_LLM_BASE_URL", "http://llm.example/v1")
    monkeypatch.setenv("DOCQA_LLM_MODEL", "example-model")
    seen = {}

    class _Resp:
        def read(self):
            return json.dumps({"choices": [{"message": {"content": "Open Tuesday through Saturday."}}]}).encode()

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    def fake_urlopen(req, timeout=60):
        seen["url"] = req.full_url
        seen["auth"] = req.get_header("Authorization")
        seen["body"] = json.loads(req.data.decode())
        return _Resp()

    monkeypatch.setattr("docqa.llm.urllib.request.urlopen", fake_urlopen)
    client = TestClient(create_app())
    sample = (ROOT / "doc-qa-app" / "sample_docs" / "northwind-reading-room.md").read_bytes()
    assert client.post("/api/documents", files={"file": ("northwind-reading-room.md", sample, "text/markdown")}).status_code == 200
    res = client.post("/api/ask", json={"question": "When is the Northwind Reading Room open?"})
    body = res.json()
    assert res.status_code == 200
    assert body["mode"] == "llm"
    assert "Tuesday" in body["answer"]
    assert body["citations"]
    assert seen["url"] == "http://llm.example/v1/chat/completions"
    assert seen["auth"] == "Bearer test-only"
    assert seen["body"]["model"] == "example-model"
    assert "test-only" not in json.dumps(seen["body"])


def test_chat_messages_include_passages_not_credentials():
    messages = chat_messages("Hours?", [{"filename": "a.md", "chunk_index": 0, "text": "Open Tuesday."}])
    blob = json.dumps(messages)
    assert "Open Tuesday." in blob
    assert "Bearer" not in blob
