"""Local, optional evidence ordering for one authorized conversation scope."""

from functools import lru_cache
from itertools import batched, zip_longest
import math
import os
from pathlib import Path
import re


ROOM_LIMIT = 16
RESPONSIBILITY = re.compile(r"\b(?:who|whose|which (?:team|person|role|group))\b|谁|哪个团队", re.I)
POSITION = re.compile(r"\b(?:believ\w*|underst\w*|assum\w*|think\w*|opinion|perspective|my view)\b|认为|看法", re.I)
CHANGE = re.compile(r"\b(?:latest|current(?:ly)?|updated?|changed?|agreed|decided|final|now|revision|instead|"
                    r"no longer|replaced?|new plan)\b|最新|目前|变更|最终|改成", re.I)
GUIDANCE = {
    "responsibility": (
        "Identify the exact action and object being asked about. Separate the speaker, the person asked "
        "to name or confirm an owner, the reviewer, the backup and the actual assignee. Accept an assigned "
        "role or team when that answers the question. If the assignment itself remains open and no reply "
        "resolves it, say what is missing. Do not infer ownership from a job title alone."
    ),
    "position": (
        "Track what the specified person knew or believed at the requested time, separately from the "
        "team's eventual decision. Link first-person statements to their speaker and the question to its asker."
    ),
    "change": (
        "Match the same project, deliverable and time. Distinguish proposals, objections, accepted changes "
        "and later recaps. A later mention alone does not override an agreed decision. Preserve the earlier "
        "state when the question asks what changed."
    ),
}


def intent(question):
    for tag, pattern in (("responsibility", RESPONSIBILITY), ("position", POSITION), ("change", CHANGE)):
        if pattern.search(question):
            return tag
    return None


def reader_prompt(system, question):
    guidance = GUIDANCE.get(intent(question))
    return f"{system}\n\n{guidance}" if guidance else system


def interleave(values, scores):
    """Keep the first direct hit, alternate with reranked hits, deduplicate by ID."""
    if not all(math.isfinite(score) for score in scores):
        raise ValueError("Non-finite reranking score")
    order = sorted(zip(values, scores, strict=True), key=lambda pair: -pair[1])
    pairs = zip_longest(values, (ref for ref, _ in order))
    return list(dict.fromkeys(ref for pair in pairs for ref in pair if ref is not None))


class LocalReranker:
    """MiniLM cross-encoder. Only the model and tokenizer are cached."""

    def __init__(self, path, threads=2):
        import onnxruntime as ort
        from tokenizers import Tokenizer

        settings = ort.SessionOptions()
        settings.intra_op_num_threads = threads
        self.session = ort.InferenceSession(str(path), sess_options=settings, providers=["CPUExecutionProvider"])
        self.tokenizer = Tokenizer.from_file(str(Path(path).with_name("tokenizer.json")))
        self.tokenizer.enable_truncation(max_length=184)
        self.tokenizer.enable_padding(pad_id=0, pad_token="[PAD]", pad_to_multiple_of=8)
        fields = {"input_ids": "ids", "token_type_ids": "type_ids", "attention_mask": "attention_mask"}
        self.inputs = {item.name: fields[item.name] for item in self.session.get_inputs()}

    def score(self, question, passages):
        import numpy as np

        scores = []
        for group in batched(passages, 32):
            pairs = self.tokenizer.encode_batch([(question, part) for part in group])
            inputs = {name: np.asarray([getattr(pair, field) for pair in pairs], dtype=np.int64)
                      for name, field in self.inputs.items()}
            scores.extend(self.session.run(None, inputs)[0].ravel().tolist())
        return scores


@lru_cache(maxsize=1)
def load_model(path):
    return LocalReranker(path)


def configured_model():
    path = os.environ.get("TEAM_ROOM_RERANK_MODEL", "").strip()
    return load_model(path) if path else None


def rank_visible(model, question, rows):
    if len(rows) < 2:
        return rows
    by_id = {row["revision_id"]: row for row in rows}
    texts = [f"{row['key']}\n{row['assertion']}" for row in rows]
    scores = model.score(question, texts)
    return [by_id[ref] for ref in interleave(list(by_id), scores)]
