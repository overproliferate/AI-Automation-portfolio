"""OpenAI-compatible chat completions. Used only when DOCQA_LLM_API_KEY is set."""
import json
import os
import urllib.error
import urllib.request

DEFAULT_BASE = "https://api.openai.com/v1"
DEFAULT_MODEL = "gpt-4o-mini"


class LLMError(Exception):
    """The configured model could not answer. The message never includes the API key."""


def llm_configured() -> bool:
    return bool(os.environ.get("DOCQA_LLM_API_KEY", "").strip())


def model_name() -> str:
    return os.environ.get("DOCQA_LLM_MODEL", DEFAULT_MODEL).strip() or DEFAULT_MODEL


def base_url() -> str:
    return os.environ.get("DOCQA_LLM_BASE_URL", DEFAULT_BASE).strip().rstrip("/") or DEFAULT_BASE


def chat_messages(question: str, passages: list[dict]) -> list[dict]:
    blocks = []
    for i, hit in enumerate(passages, 1):
        blocks.append(f"[{i}] {hit['filename']} (chunk {hit['chunk_index']})\n{hit['text']}")
    context = "\n\n".join(blocks)
    return [
        {
            "role": "system",
            "content": (
                "Answer the question using only the numbered passages. "
                "Cite a passage as [1] or [2] when you use it. "
                "If the passages do not contain the answer, say so. Do not invent facts."
            ),
        },
        {"role": "user", "content": f"Passages:\n{context}\n\nQuestion: {question}"},
    ]


def complete(question: str, passages: list[dict]) -> str:
    key = os.environ.get("DOCQA_LLM_API_KEY", "").strip()
    if not key:
        raise LLMError("No API key is set.")
    payload = {
        "model": model_name(),
        "temperature": 0,
        "messages": chat_messages(question, passages),
    }
    req = urllib.request.Request(
        f"{base_url()}/chat/completions",
        data=json.dumps(payload).encode(),
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            data = json.loads(resp.read().decode())
    except urllib.error.HTTPError as exc:
        raise LLMError(f"The language model returned HTTP {exc.code}.") from exc
    except urllib.error.URLError as exc:
        raise LLMError("The language model could not be reached.") from exc
    try:
        text = data["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as exc:
        raise LLMError("The language model returned an unexpected response.") from exc
    if not isinstance(text, str) or not text.strip():
        raise LLMError("The language model returned an empty answer.")
    return text.strip()
