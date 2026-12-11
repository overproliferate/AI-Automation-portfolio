"""Split plain text into overlapping chunks. Paragraphs stay intact when they fit."""
import re

DEFAULT_SIZE = 700
DEFAULT_OVERLAP = 80


def chunk_text(text: str, size: int = DEFAULT_SIZE, overlap: int = DEFAULT_OVERLAP) -> list[str]:
    text = text.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not text:
        return []
    parts = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    chunks: list[str] = []
    buf = ""
    for part in parts:
        if len(part) > size:
            if buf:
                chunks.append(buf)
                buf = ""
            chunks.extend(_split_long(part, size, overlap))
            continue
        candidate = f"{buf}\n\n{part}".strip() if buf else part
        if len(candidate) <= size:
            buf = candidate
        else:
            if buf:
                chunks.append(buf)
            buf = part
    if buf:
        chunks.append(buf)
    return chunks


def _split_long(part: str, size: int, overlap: int) -> list[str]:
    overlap = min(overlap, max(0, size // 2))
    chunks: list[str] = []
    start = 0
    while start < len(part):
        end = min(len(part), start + size)
        piece = part[start:end].strip()
        if piece:
            chunks.append(piece)
        if end >= len(part):
            break
        start = max(end - overlap, start + 1)
    return chunks
