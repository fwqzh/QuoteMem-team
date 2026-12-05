"""Encode and score original archive messages at the token level."""

from pathlib import Path
import json

import numpy as np


class TokenEncoder:
    """Read a pinned ColBERT ONNX export without adding a runtime dependency to Team."""

    def __init__(self, model_path, *, threads=4, document_limit=160):
        import onnxruntime as ort
        from tokenizers import Tokenizer

        folder = Path(model_path)
        settings = json.loads((folder / "onnx_config.json").read_text())
        if settings["do_query_expansion"]:
            raise ValueError("This encoder expects query expansion to be disabled")
        if not 4 <= document_limit <= settings["document_length"]:
            raise ValueError("Document limit is outside the encoder range")
        self.dimension = settings["embedding_dim"]
        self.lowercase = settings.get("do_lower_case", False)
        self.query_prefix = settings["query_prefix"]
        self.document_prefix = settings["document_prefix"]

        self.query_tokenizer = Tokenizer.from_file(str(folder / "tokenizer.json"))
        self.document_tokenizer = Tokenizer.from_file(str(folder / "tokenizer.json"))
        self.query_tokenizer.enable_truncation(max_length=settings["query_length"])
        self.document_tokenizer.enable_truncation(max_length=document_limit)
        for tokenizer in (self.query_tokenizer, self.document_tokenizer):
            tokenizer.enable_padding(pad_id=settings["pad_token_id"])

        self.document_skip = set()
        for token in settings["skiplist_words"]:
            for spelling in (token, " " + token):
                ids = self.document_tokenizer.encode(spelling, add_special_tokens=False).ids
                if len(ids) == 1:
                    self.document_skip.add(ids[0])

        config = ort.SessionOptions()
        config.intra_op_num_threads = threads
        config.inter_op_num_threads = 1
        self.session = ort.InferenceSession(str(folder / "model_int8.onnx"), sess_options=config,
                                            providers=["CPUExecutionProvider"])

    def encode(self, texts, *, queries=False, batch_size=48):
        """Return finite normalized vectors, with padding removed from each item."""
        tokenizer = self.query_tokenizer if queries else self.document_tokenizer
        prefix = self.query_prefix if queries else self.document_prefix
        values = [prefix + (text.lower() if self.lowercase else text) for text in texts]
        ordered = sorted(range(len(values)), key=lambda i: len(values[i]))
        result = [None] * len(values)

        for position in range(0, len(ordered), batch_size):
            chosen = ordered[position:position + batch_size]
            batch = tokenizer.encode_batch([values[i] for i in chosen])
            tokens = np.asarray([item.ids for item in batch], dtype=np.int64)
            mask = np.asarray([item.attention_mask for item in batch], dtype=np.int64)
            output, = self.session.run(None, {"input_ids": tokens, "attention_mask": mask})
            if output.shape[:2] != tokens.shape or output.shape[-1] != self.dimension:
                raise ValueError("Unexpected shape from token encoder")
            for offset, number in enumerate(chosen):
                active = mask[offset].astype(bool)
                if not queries:
                    active &= ~np.isin(tokens[offset], list(self.document_skip))
                result[number] = output[offset, active]
        return result


def maxsim(query, documents, *, batch_size=48):
    """For each query token, match its strongest original document token."""
    query = np.asarray(query, dtype=np.float32)
    if query.ndim != 2 or not query.shape[0]:
        raise ValueError("Query requires at least one token vector")
    scores = np.full(len(documents), -np.inf, dtype=np.float32)
    for start in range(0, len(documents), batch_size):
        docs = documents[start:start + batch_size]
        width = max((len(doc) for doc in docs), default=0)
        if not width:
            continue
        padded = np.zeros((len(docs), width, query.shape[1]), dtype=np.float32)
        mask = np.zeros((len(docs), width), dtype=bool)
        for number, document in enumerate(docs):
            length = len(document)
            if length:
                padded[number, :length] = document
                mask[number, :length] = True
        similarity = padded @ query.T
        similarity[~mask] = -np.inf
        scores[start:start + len(docs)] = np.max(similarity, axis=1).mean(axis=1)
    return scores
