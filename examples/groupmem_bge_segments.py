"""Keep BGE's original leading vector and index overlapping continuation spans."""

from dataclasses import dataclass

import numpy as np

from examples.groupmem_source_spans import SourceSpan


TOKEN_LIMIT = 112
OVERLAP = 24
DIMENSIONS = 384
READ_TOKENS = 1600
READ_SOURCES = 10


@dataclass(frozen=True)
class Segment:
    start: int
    end: int
    tokens: tuple


def continuations(tokenizer, message):
    """Cover every body token after the original leading vector's boundary."""
    prefix = f"{message.channel}. {message.role}. "
    encoding = tokenizer.encode(prefix + message.text, add_special_tokens=False)
    metadata = sum(right <= len(prefix) for _, right in encoding.offsets)
    assert all(left >= len(prefix) for left, _ in encoding.offsets[metadata:])
    if len(encoding.ids) <= TOKEN_LIMIT - 2:
        return []
    capacity = TOKEN_LIMIT - 2 - metadata
    if capacity <= OVERLAP:
        raise ValueError("Source metadata leaves insufficient room for a continuation")
    cls = tokenizer.token_to_id("[CLS]")
    sep = tokenizer.token_to_id("[SEP]")
    assert cls is not None and sep is not None
    body = encoding.ids[metadata:]
    offsets = encoding.offsets[metadata:]
    output = []
    start = capacity - OVERLAP
    while start < len(body):
        stop = min(start + capacity, len(body))
        left, right = offsets[start][0] - len(prefix), offsets[stop - 1][1] - len(prefix)
        tokens = (cls, *encoding.ids[:metadata], *body[start:stop], sep)
        assert 0 <= left < right <= len(message.text) and len(tokens) <= TOKEN_LIMIT
        output.append(Segment(left, right, tokens))
        if stop == len(body):
            break
        start = stop - OVERLAP
    return output


def encode_segments(encoder, spans):
    """Use the original BGE session with canonical integer inputs and padding."""
    result = np.empty((len(spans), DIMENSIONS), dtype=np.float32)
    ordered = sorted(range(len(spans)), key=lambda index: len(spans[index].tokens))
    for start in range(0, len(spans), 32):
        chosen = ordered[start:start + 32]
        if not chosen:
            continue
        width = (len(spans[chosen[-1]].tokens) + 7) // 8 * 8
        ids = np.zeros((len(chosen), width), dtype=np.int64)
        mask = np.zeros_like(ids)
        for number, index in enumerate(chosen):
            tokens = spans[index].tokens
            ids[number, :len(tokens)] = tokens
            mask[number, :len(tokens)] = 1
        fields = {"ids": ids, "attention_mask": mask, "type_ids": np.zeros_like(ids)}
        output = encoder.session.run(None, {name: fields[field] for name, field in encoder.inputs.items()})[0]
        vectors = output[:, 0, :] if output.ndim == 3 else output
        result[chosen] = vectors / np.linalg.norm(vectors, axis=1, keepdims=True)
    assert np.isfinite(result).all()
    return result


def render_selection(archive, node, offsets=None):
    message = archive.transcript.by_node[node]
    span = SourceSpan(message, *offsets) if offsets else None
    text = span.render() if span else message.render()
    phase = archive.episodes[archive.membership[node]].phase
    if phase:
        text += f"\nConversation phase: {phase}"
    return text, span.quote if span else message.text


def reader_packet(prefix, nodes, archive, measure, ranges=None):
    """Keep the frozen context and append either complete originals or exact winning spans."""
    before = measure(prefix)
    context, selected = list(prefix), []
    for node in nodes:
        if len(selected) == READ_SOURCES:
            break
        offsets = ranges.get(node) if ranges else None
        passage, _ = render_selection(archive, node, offsets)
        if measure([*context, passage]) <= before + READ_TOKENS:
            context.append(passage)
            selected.append({"node": node, "range": offsets})
    return context, selected, measure(context) - before
