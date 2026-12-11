"""Okapi BM25 for a small in-memory corpus. Standard library only."""
import math
import re

STOP = {
    "a", "an", "the", "and", "or", "but", "if", "then", "so", "to", "of", "in", "on", "at",
    "for", "with", "by", "from", "as", "is", "are", "was", "were", "be", "been", "being",
    "do", "does", "did", "i", "me", "my", "we", "our", "you", "your", "it", "its", "this",
    "that", "these", "those", "what", "which", "who", "whom", "when", "where", "why", "how",
    "any", "some", "have", "has", "had", "not", "no", "can", "could", "should", "would",
}


def tokenize(text: str) -> list[str]:
    return [t for t in re.findall(r"[a-z0-9]+", text.lower()) if len(t) > 1 and t not in STOP]


class BM25:
    def __init__(self, k1: float = 1.5, b: float = 0.75):
        self.k1 = k1
        self.b = b
        self.docs: list[list[str]] = []

    def add(self, text: str) -> None:
        self.docs.append(tokenize(text))

    def scores(self, query: str) -> list[float]:
        terms = tokenize(query)
        n = len(self.docs)
        if not terms or n == 0:
            return [0.0] * n
        df: dict[str, int] = {}
        for doc in self.docs:
            for term in set(doc):
                df[term] = df.get(term, 0) + 1
        avgdl = sum(len(doc) for doc in self.docs) / n
        out: list[float] = []
        for doc in self.docs:
            tf: dict[str, int] = {}
            for term in doc:
                tf[term] = tf.get(term, 0) + 1
            dl = len(doc) or 1
            score = 0.0
            for term in terms:
                freq = tf.get(term, 0)
                if not freq:
                    continue
                idf = math.log(1 + (n - df[term] + 0.5) / (df[term] + 0.5))
                denom = freq + self.k1 * (1 - self.b + self.b * dl / avgdl)
                score += idf * (freq * (self.k1 + 1)) / denom
            out.append(score)
        return out
