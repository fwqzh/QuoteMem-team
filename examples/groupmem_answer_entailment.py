"""Compare frozen candidate answers against the same original evidence."""

from dataclasses import dataclass
import json
import re

import numpy as np

from examples.groupmem_archive_answerability import explicitly_missing
from examples.groupmem_bridges import DATE_QUESTION, SEARCH_NOISE
from examples.groupmem_evidence_paths import artifact_links
from examples.groupmem_source_spans import BOUNDARY
from examples.temporal import DATE_TOKEN, annotate_dates
from quotemem_team.search import terms


WHO = re.compile(r"^who (is|was|are|were) (.+?)[?？]?$", re.I)
VALUE = re.compile(r"^what (is|was|are|were) (.+?)[?？]?$", re.I)
NUMBERING = re.compile(r"^\s*(?:\d+[.)]|[-*•])\s*")
CITATIONS = re.compile(r"\[\d+\]|\(Msg_\d+\)")
MIN_SUPPORT = 0.55
MIN_LEAD = 0.18


def answer_key(text):
    return " ".join(text.casefold().split()).rstrip(".")


def answer_claims(question, answer):
    """Keep supplied wording, with an explicit predicate for common short-answer forms."""
    clean = CITATIONS.sub("", answer).strip()
    if not clean or explicitly_missing(clean):
        return ()
    if len(clean.split()) <= 8:
        value = clean.rstrip(".")
        if match := WHO.fullmatch(question):
            return (f"{value} {match[1]} {match[2]}.",)
        if match := VALUE.fullmatch(question):
            return (f"{match[2]} {match[1]} {value}.",)
        return (f"Question: {question} Answer: {clean}",)
    chunks = [NUMBERING.sub("", item).strip() for line in clean.splitlines() for item in BOUNDARY.split(line)]
    substantial = tuple(chunk for chunk in chunks if len(terms(chunk) - SEARCH_NOISE) >= 3)
    if not substantial:
        return (clean,)
    # Include the conclusion when bullets or long answers contain extra commitments.
    return tuple(dict.fromkeys((*substantial[:2], substantial[-1])))[:3]


@dataclass(frozen=True)
class Source:
    node: str
    text: str
    words: frozenset


def excerpts(messages):
    """Produce contiguous canonical text from messages that were actually displayed."""
    seen = set()
    output = []
    for packet in messages:
        node = packet["node"]
        normalized = " ".join(packet["body"].split())
        if not normalized or (node, normalized) in seen:
            continue
        seen.add((node, normalized))
        # Preserve punctuation by taking offsets from the delimiter matches.
        offsets = [(m.start() + (not m.group()[0].isspace()), m.end()) for m in BOUNDARY.finditer(normalized)]
        start = 0
        group = []
        for stop, following in [*offsets, (len(normalized), len(normalized))]:
            piece = normalized[start:stop].strip()
            if piece:
                group.append((start, stop))
                for low in (start, group[-2][0]) if len(group) >= 2 else (start,):
                    text = normalized[low:stop].strip()
                    if len(text) > 650:
                        continue
                    words = frozenset(terms(text) - SEARCH_NOISE)
                    if len(words) >= 2:
                        output.append(Source(node, text, words))
            start = following
    return output


def claim_witnesses(question, claim, evidence, weights, *, limit=4):
    """Rank witnesses using both question relevance and the assertion being checked."""
    focus = terms(question) - SEARCH_NOISE
    assertion = terms(claim) - SEARCH_NOISE
    added = assertion - focus

    def mass(source, values):
        return sum(weights.get(term, 0.0) for term in sorted(source.words & values))

    scores = [(0.50 * mass(source, focus) + mass(source, added), source)
              for source in evidence if source.words & focus and source.words & assertion]
    best, tracked = [], set()
    for score, source in sorted(scores, key=lambda item: -item[0]):
        if not score or source.node in tracked:
            continue
        best.append(source)
        tracked.add(source.node)
        if len(best) == limit:
            break
    return best


def aggregate(evidence):
    """Reward support for each assertion and discount direct contradiction."""
    if not evidence or any(not votes for votes in evidence):
        return None
    strengths = [max(entailed - contradicted for contradicted, entailed in votes) for votes in evidence]
    return 0.65 * sum(strengths) / len(strengths) + 0.35 * min(strengths)


def choose(scores, preferred):
    """Switch only when a candidate has clear support over the current answer."""
    available = {name: score for name, score in scores.items() if score is not None}
    if preferred not in available or len(available) < 2:
        return preferred
    by_score = sorted(available, key=lambda name: -available[name])
    choice, second = by_score[:2]
    if available[choice] >= MIN_SUPPORT and available[choice] - available[second] >= MIN_LEAD:
        return choice
    return preferred


def values(text):
    return frozenset(DATE_TOKEN.findall(text)), frozenset(artifact_links(text))


def witness_matches(claim, witness, timestamp):
    """Keep a literal value tied to its witness, not the message header."""
    dates, links = values(claim)
    if dates:
        _, _, body = annotate_dates(f"{timestamp} {witness}").partition("] ")
        if not dates <= set(DATE_TOKEN.findall(body or witness)):
            return False
    return links <= set(artifact_links(witness))


def preserves_date_precision(question, baseline, candidate):
    """Preserve a complete date when the question explicitly asks for one."""
    return not DATE_QUESTION.search(question) or not DATE_TOKEN.search(baseline) or bool(DATE_TOKEN.search(candidate))


class Entailment:
    """Run the pinned local NLI classifier on evidence and answer claims."""

    def __init__(self, model):
        import onnxruntime as ort
        from tokenizers import Tokenizer

        config = json.loads((model / "config.json").read_text())
        labels = {label.casefold(): int(identifier) for identifier, label in config["id2label"].items()}
        self.contradiction, self.entailment = labels["contradiction"], labels["entailment"]
        self.tokenizer = Tokenizer.from_file(str(model / "tokenizer.json"))
        self.tokenizer.enable_truncation(max_length=192, strategy="only_first")
        self.tokenizer.enable_padding(pad_id=config["pad_token_id"], pad_token="[PAD]", pad_to_multiple_of=8)
        runtime = ort.SessionOptions()
        runtime.intra_op_num_threads = 6
        runtime.inter_op_num_threads = 1
        self.session = ort.InferenceSession(str(model / "model_int8.onnx"), sess_options=runtime,
                                            providers=["CPUExecutionProvider"])
        axes = {"input_ids": "ids", "attention_mask": "attention_mask", "token_type_ids": "type_ids"}
        self.inputs = {item.name: axes[item.name] for item in self.session.get_inputs()}

    def score(self, pairs):
        """Return contradiction and entailment probabilities in input order."""
        values = np.zeros((len(pairs), 2), dtype=np.float32)
        statements = tuple(dict.fromkeys(hypothesis for _, hypothesis in pairs))
        measured = self.tokenizer.encode_batch(list(statements), add_special_tokens=False) if statements else []
        eligible = {text for text, encoding in zip(statements, measured, strict=True) if sum(encoding.attention_mask) <= 96}
        order = sorted((index for index, (_, text) in enumerate(pairs) if text in eligible),
                       key=lambda index: sum(map(len, pairs[index])))
        for offset in range(0, len(order), 16):
            rows = order[offset:offset + 16]
            tokens = self.tokenizer.encode_batch([pairs[index] for index in rows])
            fields = {name: np.asarray([getattr(row, prop) for row in tokens], dtype=np.int64)
                      for name, prop in self.inputs.items()}
            logits = self.session.run(None, fields)[0]
            scores = np.exp(logits - np.max(logits, axis=1, keepdims=True))
            scores /= scores.sum(axis=1, keepdims=True)
            values[rows] = scores[:, [self.contradiction, self.entailment]]
        assert np.isfinite(values).all()
        return values.tolist()
