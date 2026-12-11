# Document Q&A

A small FastAPI app that answers questions from documents you upload. It splits each file into chunks, indexes them, and returns an answer with the source chunks it used.

With `DOCQA_LLM_API_KEY` set, the answer comes from an OpenAI-compatible chat API, grounded in the retrieved passages. With no key, the app stays offline: a local BM25 retriever returns the best-matching passage as an extractive answer. Tests and the sample UI run in that offline mode.

The files in `sample_docs/` are fictional example data, marked as such in the text. They are not real library records, product manuals, or field notes.

![Document Q&A answering a sample question in offline mode](../docs/media/doc-qa-app.png)

Designed and directed by Justin Lujan, built with AI coding agents.

## Stack

Python, FastAPI, a single-page HTML UI, `pypdf` for PDF text, and an in-process Okapi BM25 index (no vector database). The optional model client is a plain HTTP call to `{DOCQA_LLM_BASE_URL}/chat/completions`.

## Run

```bash
cd doc-qa-app
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python -m uvicorn docqa.main:app --host 127.0.0.1 --port 8820
```

Open http://127.0.0.1:8820 . Use **Load example documents**, then ask a question such as "When is the Northwind Reading Room open?"

From the repo root, the offline tests are `pytest tests/test_doc_qa.py`.

## Environment

All three are optional. Leave the key empty to stay offline. Names match the root `.env.example`.

| Variable | Role |
|---|---|
| `DOCQA_LLM_BASE_URL` | OpenAI-compatible base URL. Default `https://api.openai.com/v1`. |
| `DOCQA_LLM_API_KEY` | Bearer token for that API. Unset means offline BM25. |
| `DOCQA_LLM_MODEL` | Model name sent as `model`. Default `gpt-4o-mini`. |
| `DOCQA_DATA` | Directory for `index.json`. Default `doc-qa-app/data/` (git-ignored). |

## API

- `GET /health` — `{ok, service, mode}` where `mode` is `offline` or `llm`.
- `POST /api/documents` — multipart upload of one `.txt`, `.md`, or `.pdf` file (max 2 MB).
- `POST /api/documents/examples` — index the fictional files in `sample_docs/`.
- `GET /api/documents` — indexed filenames and chunk counts.
- `POST /api/ask` — JSON `{"question": "..."}` returns `{mode, answer, citations}`. Each citation has `filename`, `chunk_index`, `score`, and `text`.

## Architecture

```mermaid
flowchart LR
  ui[Browser UI] --> api[FastAPI]
  api --> chunk[Chunker]
  chunk --> index[BM25 index]
  api --> ask[Ask]
  ask --> index
  ask -->|API key set| llm[OpenAI-compatible chat]
  ask -->|no key| extract[Best passage as the answer]
  llm --> out[Answer plus cited chunks]
  extract --> out
```

Uploads are split on paragraphs, then on a character window when a paragraph is long. Every ask rebuilds BM25 over the current chunks and keeps the top three. Offline mode returns the top chunk as the answer and lists those hits as citations. LLM mode sends the same hits to the chat API and still returns them as citations. The index is a JSON file under `DOCQA_DATA`. Nothing is sent over the network unless an API key is set.
