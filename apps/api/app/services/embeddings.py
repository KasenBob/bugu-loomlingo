from __future__ import annotations

import hashlib
import math
import re

EMBEDDING_DIM = 1536
_TOKEN_RE = re.compile(r"[a-z0-9%]+|[\u4e00-\u9fff]")


def _tokens(text: str) -> list[tuple[str, float]]:
    lower = text.lower()
    tokens = _TOKEN_RE.findall(lower)
    chinese = [token for token in tokens if len(token) == 1 and "\u4e00" <= token <= "\u9fff"]
    bigrams = [chinese[index] + chinese[index + 1] for index in range(len(chinese) - 1)]
    return [(token, 1.0) for token in tokens] + [(token, 0.6) for token in bigrams]


def embed_text(text: str) -> list[float]:
    """Deterministic local embedding for the MVP.

    This keeps retrieval real (stored in pgvector, cosine search) without an
    external embedding API. Replace with bge-m3/Qwen-Embedding later; the
    dimension and table stay the same.
    """
    vector = [0.0] * EMBEDDING_DIM
    for token, weight in _tokens(text):
        digest = hashlib.blake2b(token.encode("utf-8"), digest_size=8).digest()
        index = int.from_bytes(digest[:4], "big") % EMBEDDING_DIM
        sign = 1.0 if digest[4] % 2 == 0 else -1.0
        vector[index] += sign * weight

    norm = math.sqrt(sum(value * value for value in vector))
    if norm == 0:
        return vector
    return [value / norm for value in vector]
