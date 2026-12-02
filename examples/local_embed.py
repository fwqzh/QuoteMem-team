"""Benchmark-only local dense embedder, 1024 dimensions.

The product path calls a hosted embedding API. When that key is unavailable
the benchmark arms can still be measured with a local model, at the cost of a
different vector space: every number produced this way carries
``space=local:...`` and must not be compared with the hosted-space runs.
"""

import math
import os
from struct import Struct

VECTOR = Struct("<1024f")
DEFAULT_MODEL = "BAAI/bge-large-en-v1.5"


class LocalEmbedder:
    def __init__(self, model=None):
        from fastembed import TextEmbedding

        self.model_name = model or os.environ.get("TEAM_LOCAL_EMBED_MODEL") or DEFAULT_MODEL
        self.model = TextEmbedding(self.model_name)
        self.space = f"local:{self.model_name}"

    def embed(self, texts, *, query=False, space=None):
        run = self.model.query_embed if query else self.model.passage_embed
        vectors = []
        for vector in run(list(texts)):
            values = [float(value) for value in vector]
            if len(values) > 1024:
                raise ValueError(f"expected at most 1024 dimensions, got {len(values)}")
            length = math.hypot(*values)
            if not math.isfinite(length) or length == 0:
                raise ValueError("degenerate embedding")
            # The store keeps normalized 1024-float vectors. A shorter model is
            # zero-padded, which leaves a cosine unchanged because the padding
            # contributes nothing to either the dot product or the norm.
            values = [value / length for value in values] + [0.0] * (1024 - len(values))
            vectors.append(VECTOR.pack(*values))
        return vectors

    def __call__(self, texts, *, query=False, space=None):
        return self.embed(texts, query=query, space=space)


def open_local(model=None):
    return LocalEmbedder(model)
