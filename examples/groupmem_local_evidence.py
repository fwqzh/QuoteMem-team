"""Score and highlight original Team messages with local evidence models."""

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Highlight:
    start: int
    end: int
    score: float


def highlights(offsets, sequence, probabilities, *, threshold=0.2, gap=20, minimum=12):
    """Return merged ranges over document tokens only."""
    parts = []
    for (left, right), side, value in zip(offsets, sequence, probabilities, strict=True):
        if side != 1 or left >= right or value < threshold:
            continue
        if parts and left <= parts[-1].end + gap:
            previous = parts[-1]
            parts[-1] = Highlight(previous.start, max(previous.end, right), max(previous.score, float(value)))
        else:
            parts.append(Highlight(left, right, float(value)))
    return [part for part in parts if part.end - part.start >= minimum]


class LocalRelevance:
    """Run the pinned ONNX ranking checkpoint on message/question pairs."""

    def __init__(self, directory, *, threads=6):
        import numpy as np
        import onnxruntime as ort
        from tokenizers import Tokenizer

        directory = Path(directory)
        self.np = np
        config = ort.SessionOptions()
        config.intra_op_num_threads = threads
        config.inter_op_num_threads = 1
        self.session = ort.InferenceSession(str(directory / "onnx/model_int8.onnx"), sess_options=config,
                                            providers=["CPUExecutionProvider"])
        self.tokenizer = Tokenizer.from_file(str(directory / "tokenizer.json"))
        self.tokenizer.enable_truncation(max_length=384)
        fields = {"input_ids": "ids", "attention_mask": "attention_mask", "token_type_ids": "type_ids"}
        self.fields = {item.name: fields[item.name] for item in self.session.get_inputs()}
        self.pad_id = self.tokenizer.token_to_id("[PAD]")
        if self.pad_id is None:
            raise ValueError("Tokenizer has no padding token")

    def score(self, question, messages):
        order = sorted(range(len(messages)), key=lambda index: len(messages[index]))
        scores = [0.0] * len(messages)
        self.tokenizer.enable_padding(pad_id=self.pad_id, pad_to_multiple_of=8)
        for start in range(0, len(order), 16):
            selected = order[start:start + 16]
            entries = self.tokenizer.encode_batch([(question, messages[index]) for index in selected])
            inputs = {name: self.np.asarray([getattr(entry, field) for entry in entries], dtype=self.np.int64)
                      for name, field in self.fields.items()}
            logits = self.session.run(None, inputs)[0].ravel().tolist()
            for index, score in zip(selected, logits, strict=True):
                scores[index] = score
        return scores


class LocalHighlight:
    """Use the native Transformers model class without executing checkpoint code."""

    def __init__(self, directory):
        import torch
        from tokenizers import Tokenizer
        from transformers import ModernBertForTokenClassification

        directory = Path(directory)
        self.torch = torch
        torch.set_num_threads(6)
        self.device = "mps" if torch.backends.mps.is_available() else "cpu"
        model, state = ModernBertForTokenClassification.from_pretrained(
            directory, local_files_only=True, use_safetensors=True, output_loading_info=True,
            attn_implementation="eager",
        )
        if any(state[key] for key in ("missing_keys", "unexpected_keys", "mismatched_keys", "error_msgs")):
            raise ValueError("The token classifier weights do not match the native model")
        self.model = model.to(self.device).eval()
        self.tokenizer = Tokenizer.from_file(str(directory / "tokenizer.json"))
        self.tokenizer.enable_truncation(max_length=512)
        self.tokenizer.enable_padding(pad_id=model.config.pad_token_id, pad_to_multiple_of=8)

    def score(self, question, messages):
        torch = self.torch
        scores = []
        with torch.inference_mode():
            for start in range(0, len(messages), 12):
                subset = messages[start:start + 12]
                batch = self.tokenizer.encode_batch([(question, text) for text in subset])
                ids = torch.tensor([entry.ids for entry in batch], device=self.device)
                mask = torch.tensor([entry.attention_mask for entry in batch], device=self.device)
                outputs = self.model(input_ids=ids, attention_mask=mask).logits.softmax(-1)[..., 1].cpu().tolist()
                for entry, values in zip(batch, outputs, strict=True):
                    scores.append(highlights(entry.offsets, entry.sequence_ids, values))
        return scores
