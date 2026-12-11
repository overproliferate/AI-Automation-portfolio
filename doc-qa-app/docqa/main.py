"""FastAPI app: upload documents, retrieve passages, answer with citations.

Set DOCQA_LLM_BASE_URL, DOCQA_LLM_API_KEY and DOCQA_LLM_MODEL to call an
OpenAI-compatible chat API. With no API key the app stays offline and returns
the best BM25 passages as an extractive answer.
"""
import io
import os
from pathlib import Path

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import HTMLResponse
from pydantic import BaseModel
from pypdf import PdfReader

from docqa.llm import LLMError, complete, llm_configured
from docqa.store import Store

ROOT = Path(__file__).resolve().parent.parent
SAMPLE_DIR = ROOT / "sample_docs"
STATIC = Path(__file__).resolve().parent / "static" / "index.html"
ALLOWED = {".txt", ".md", ".pdf"}
MAX_BYTES = 2_000_000


class AskIn(BaseModel):
    question: str


def default_data_dir() -> Path:
    return Path(os.environ.get("DOCQA_DATA", ROOT / "data"))


def extract_text(filename: str, data: bytes) -> str:
    ext = Path(filename).suffix.lower()
    if ext in {".txt", ".md"}:
        return data.decode("utf-8", errors="replace")
    if ext == ".pdf":
        reader = PdfReader(io.BytesIO(data))
        return "\n\n".join((page.extract_text() or "") for page in reader.pages)
    raise ValueError(f"unsupported type: {ext}")


def create_app() -> FastAPI:
    app = FastAPI(title="Document Q&A", version="1.0", docs_url="/docs", redoc_url=None)
    store = Store(default_data_dir() / "index.json")

    def mode() -> str:
        return "llm" if llm_configured() else "offline"

    @app.get("/health")
    def health():
        return {"ok": True, "service": "doc-qa", "mode": mode()}

    @app.get("/", response_class=HTMLResponse)
    def index():
        return STATIC.read_text(encoding="utf-8")

    @app.get("/api/documents")
    def list_documents():
        return {"documents": store.list_documents()}

    @app.post("/api/documents")
    async def upload(file: UploadFile = File(...)):
        name = Path(file.filename or "").name
        ext = Path(name).suffix.lower()
        if ext not in ALLOWED:
            raise HTTPException(415, "Upload a .txt, .md, or .pdf file.")
        data = await file.read()
        if not data:
            raise HTTPException(422, "File is empty.")
        if len(data) > MAX_BYTES:
            raise HTTPException(413, "File is larger than 2 MB.")
        try:
            text = extract_text(name, data)
        except Exception as exc:
            raise HTTPException(422, "Could not read text from that file.") from exc
        if not text.strip():
            raise HTTPException(422, "No text found in that file.")
        try:
            saved = store.add_document(name, text)
        except ValueError as exc:
            raise HTTPException(422, "No text found in that file.") from exc
        return saved

    @app.post("/api/documents/examples")
    def load_examples():
        if not SAMPLE_DIR.is_dir():
            raise HTTPException(404, "Sample documents are not installed.")
        loaded = []
        for path in sorted(SAMPLE_DIR.iterdir()):
            if not path.is_file() or path.suffix.lower() not in ALLOWED:
                continue
            text = extract_text(path.name, path.read_bytes())
            loaded.append(store.add_document(path.name, text))
        return {"loaded": loaded}

    @app.post("/api/ask")
    def ask(body: AskIn):
        question = body.question.strip()
        if not question:
            raise HTTPException(422, "Question is empty.")
        if not store.docs:
            return {
                "mode": mode(),
                "answer": "No documents are indexed yet. Upload a .txt, .md, or .pdf file first.",
                "citations": [],
            }
        hits = store.search(question)
        if not hits:
            return {
                "mode": mode(),
                "answer": "No passage in the indexed documents matches that question.",
                "citations": [],
            }
        if llm_configured():
            try:
                answer = complete(question, hits)
            except LLMError as exc:
                raise HTTPException(502, str(exc)) from exc
            return {"mode": "llm", "answer": answer, "citations": hits}
        return {"mode": "offline", "answer": hits[0]["text"], "citations": hits}

    return app


app = create_app()
