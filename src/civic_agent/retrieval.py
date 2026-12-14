"""Small, dependency-free BM25 retriever over the synthetic knowledge base."""
from __future__ import annotations

import json
import math
import re
from collections import Counter
from dataclasses import dataclass
from importlib import resources

_TOKEN = re.compile(r"[a-z0-9]+")
_STOP = frozenset(("a an and are as at be by can do does for from how i in is it my of on or the to what when where which with you your me need want "
                  "brindlemoor county get help buy buying much many please tell know about there any would like could should have has make cost").split())


def tokenize(text: str) -> list[str]:
    return [t for t in _TOKEN.findall(text.lower()) if t not in _STOP]


@dataclass
class Hit:
    doc: dict
    score: float
    coverage: float = 0.0  # share of distinct query terms found in the document


class KnowledgeBase:
    K1, B = 1.5, 0.75

    def __init__(self, documents: list[dict] | None = None):
        if documents is None:
            raw = resources.files("civic_agent").joinpath("data/knowledge.json").read_text("utf-8")
            documents = json.loads(raw)["documents"]
        self.docs = documents
        # Title and keywords are repeated so they weigh more than body text.
        self._tokens = [tokenize(f"{d['title']} {d['title']} {' '.join(d['keywords'])} {' '.join(d['keywords'])} {d['body']}")
                        for d in documents]
        self._avg = sum(map(len, self._tokens)) / max(len(self._tokens), 1)
        df: Counter[str] = Counter()
        for toks in self._tokens:
            df.update(set(toks))
        n = len(self._tokens)
        self._idf = {t: math.log(1 + (n - c + 0.5) / (c + 0.5)) for t, c in df.items()}

    def get(self, doc_id: str) -> dict | None:
        return next((d for d in self.docs if d["id"] == doc_id), None)

    def search(self, query: str, k: int = 3, category: str | None = None) -> list[Hit]:
        q = tokenize(query)
        hits = []
        for doc, toks in zip(self.docs, self._tokens, strict=True):
            if category and doc["category"] != category:
                continue
            tf = Counter(toks)
            score = 0.0
            for term in q:
                if term in tf:
                    f = tf[term]
                    score += self._idf[term] * f * (self.K1 + 1) / (f + self.K1 * (1 - self.B + self.B * len(toks) / self._avg))
            if score > 0:
                hits.append(Hit(doc, score, sum(t in tf for t in set(q)) / len(set(q))))
        return sorted(hits, key=lambda h: h.score, reverse=True)[:k]
