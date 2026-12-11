"""JSON-backed document index. One file, replaced atomically."""
import json
import threading
from pathlib import Path

from docqa.chunking import chunk_text
from docqa.retrieve import BM25


class Store:
    def __init__(self, path: Path):
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self.docs: list[dict] = []
        self._load()

    def _load(self) -> None:
        if not self.path.exists():
            return
        data = json.loads(self.path.read_text(encoding="utf-8"))
        self.docs = list(data.get("docs") or [])

    def _save(self) -> None:
        tmp = self.path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps({"docs": self.docs}, indent=2), encoding="utf-8")
        tmp.replace(self.path)

    def _next_id(self) -> str:
        n = 0
        for doc in self.docs:
            raw = str(doc.get("id", ""))
            if raw.startswith("doc-"):
                try:
                    n = max(n, int(raw.split("-", 1)[1]))
                except ValueError:
                    pass
        return f"doc-{n + 1}"

    def add_document(self, filename: str, text: str) -> dict:
        chunks = chunk_text(text)
        if not chunks:
            raise ValueError("no text")
        with self._lock:
            self.docs = [doc for doc in self.docs if doc.get("filename") != filename]
            doc = {"id": self._next_id(), "filename": filename, "chunks": chunks}
            self.docs.append(doc)
            self._save()
        return {"id": doc["id"], "filename": filename, "chunks": len(chunks)}

    def list_documents(self) -> list[dict]:
        return [
            {"id": doc["id"], "filename": doc["filename"], "chunks": len(doc.get("chunks") or [])}
            for doc in self.docs
        ]

    def search(self, question: str, k: int = 3) -> list[dict]:
        ranker = BM25()
        flat: list[tuple[dict, int, str]] = []
        for doc in self.docs:
            for index, text in enumerate(doc.get("chunks") or []):
                ranker.add(text)
                flat.append((doc, index, text))
        ranked = sorted(zip(ranker.scores(question), flat), key=lambda item: item[0], reverse=True)
        hits = []
        for score, (doc, index, text) in ranked:
            if score <= 0:
                continue
            hits.append(
                {
                    "filename": doc["filename"],
                    "chunk_index": index,
                    "score": round(float(score), 3),
                    "text": text,
                }
            )
            if len(hits) >= k:
                break
        return hits
