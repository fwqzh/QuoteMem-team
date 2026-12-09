"""Score original messages with a local Qwen3 reranker on Apple silicon."""

import json
from itertools import zip_longest
from pathlib import Path


PREFIX = (
    "<|im_start|>system\nJudge whether the Document meets the requirements "
    'based on the Query and the Instruct provided. Note that the answer can only be "yes" or "no".'
    "<|im_end|>\n<|im_start|>user\n"
)
SUFFIX = "<|im_end|>\n<|im_start|>assistant\n<think>\n\n</think>\n\n"
INSTRUCTION = "Given a web search query, retrieve relevant passages that answer the query"


def shortlist(primary, secondary, *, limit):
    """Reserve places from both rankings using only candidate IDs."""
    if limit <= 0:
        return []
    selected = {}
    for pair in zip_longest(primary, secondary):
        for node in pair:
            if node is not None:
                selected[node] = None
                if len(selected) == limit:
                    return list(selected)
    return list(selected)


def shared_prefix_length(rows):
    """Count shared tokens while leaving each row a position to score."""
    limit = min(map(len, rows), default=0) - 1
    for position in range(limit):
        if any(row[position] != rows[0][position] for row in rows[1:]):
            return position
    return max(limit, 0)


class LocalQwenReranker:
    def __init__(self, directory, *, batch_size=24, max_tokens=256, cache_prefix=True):
        import mlx.core as mx
        from mlx_lm.models.cache import KVCache
        from mlx_lm.utils import load_model
        from tokenizers import Tokenizer

        directory = Path(directory)
        config = json.loads((directory / "config.json").read_text())
        if config.get("model_type") != "qwen3" or not config.get("tie_word_embeddings") or config.get("model_file"):
            raise ValueError("Expected a standard Qwen3 checkpoint with tied embeddings")
        self.mx = mx
        self.model, _ = load_model(directory)
        self.tokenizer = Tokenizer.from_file(str(directory / "tokenizer.json"))
        self.prefix = self.tokenizer.encode(PREFIX, add_special_tokens=False).ids
        self.suffix = self.tokenizer.encode(SUFFIX, add_special_tokens=False).ids
        self.label_ids = [self.tokenizer.token_to_id(label) for label in ("yes", "no")]
        self.pad = self.tokenizer.token_to_id("<|endoftext|>")
        if None in [self.pad, *self.label_ids]:
            raise ValueError("The checkpoint is missing pad or relevance tokens")
        if batch_size < 1 or max_tokens <= len(self.prefix) + len(self.suffix):
            raise ValueError("The reranker needs room for content and at least one input per batch")
        self.batch_size = batch_size
        self.content_limit = max_tokens - len(self.prefix) - len(self.suffix)
        self.cache_prefix = cache_prefix
        self.cache_type = KVCache
        self.class_vectors = self.model.model.embed_tokens(mx.array(self.label_ids)).astype(mx.float32)
        mx.eval(self.class_vectors)

    def inputs(self, question, passages):
        prompt = f"<Instruct>: {INSTRUCTION}\n<Query>: {question}\n<Document>: "
        encoded = self.tokenizer.encode_batch(
            [prompt + passage for passage in passages], add_special_tokens=False)
        return [self.prefix + item.ids[:self.content_limit] + self.suffix for item in encoded]

    def margins(self, rows, prefix_state=()):
        if not rows:
            return []
        mx = self.mx
        width = max(map(len, rows))
        padded = [row + [self.pad] * (width - len(row)) for row in rows]
        cache = None
        if prefix_state:
            cache = []
            for keys, values in prefix_state:
                layer = self.cache_type()
                layer.state = tuple(mx.broadcast_to(item, (len(rows), *item.shape[1:]))
                                    for item in (keys, values))
                cache.append(layer)
        hidden = self.model.model(mx.array(padded), cache=cache)
        # Future padding cannot affect a causal model's last real position.
        positions = mx.array([len(row) - 1 for row in rows])
        final = hidden[mx.arange(len(rows)), positions].astype(mx.float32)
        # With tied output weights, the two embedding rows are the two logits.
        logits = final @ self.class_vectors.T
        return (logits[:, 0] - logits[:, 1]).tolist()

    def score(self, question, passages):
        rows = self.inputs(question, passages)
        state = ()
        if self.cache_prefix and len(rows) > 1 and (shared := shared_prefix_length(rows)):
            cache = [self.cache_type() for _ in self.model.model.layers]
            self.model.model(self.mx.array([rows[0][:shared]]), cache=cache)
            state = tuple(layer.state for layer in cache)
            self.mx.eval(*(item for layer in state for item in layer))
            rows = [row[shared:] for row in rows]
        order = sorted(range(len(rows)), key=lambda i: len(rows[i]))
        scores = [0.0] * len(rows)
        for offset in range(0, len(order), self.batch_size):
            batch = order[offset:offset + self.batch_size]
            logits = self.margins([rows[i] for i in batch], state)
            for i, margin in zip(batch, logits, strict=True):
                scores[i] = margin
        return scores
