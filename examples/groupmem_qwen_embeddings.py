"""Encode sealed Qwen3 benchmark inputs locally with an Apple Metal backend."""

import argparse
import fcntl
from hashlib import sha256
from importlib.metadata import version
import json
from pathlib import Path
from time import perf_counter

import mlx.core as mx
from mlx_lm.utils import load_model
import numpy as np
from tokenizers import Tokenizer


MODEL_REVISION = "6c3ae70858513f1a78e9cdca3cae330d9075cd2a"
MODEL_FILES = {
    "config.json": "e7dfa5b73fb2a03cbc8fb40c394e95b99f03348e237f7f28e7a1daf56a2169bb",
    "tokenizer.json": "def76fb086971c7867b829c23a26261e38d9d74e02139253b38aeb9df8b4b50a",
    "model.safetensors": "3d773d5ee582eda445daeee23f7a2b76124011796df244ddb45e22638fdb7cde",
}
DIMS = 1024
SHARD_ROWS = 1500
MAX_TOKENS = 384


def hash_file(path):
    with path.open("rb") as file:
        result = sha256()
        for chunk in iter(lambda: file.read(1024 * 1024), b""):
            result.update(chunk)
    return result.hexdigest()


def save_state(path, data):
    scratch = path.with_suffix(".tmp")
    scratch.write_text(json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n")
    scratch.replace(path)


class Encoder:
    def __init__(self, weights, batch_size):
        model, config = load_model(weights)
        assert config["model_type"] == "qwen3" and config["hidden_size"] == DIMS
        self.decoder = model.model
        self.tokenizer = Tokenizer.from_file(str(weights / "tokenizer.json"))
        self.pad = self.tokenizer.token_to_id("<|endoftext|>")
        self.batch_size = batch_size
        assert self.pad == config["eos_token_id"]

    def encode(self, texts):
        token_rows = [entry.ids for entry in self.tokenizer.encode_batch(texts)]
        sizes = [len(tokens) for tokens in token_rows]
        if not all(0 < length <= MAX_TOKENS for length in sizes):
            raise ValueError("Source or query exceeds the declared embedding input limit")
        if any(tokens[-1] != self.pad for tokens in token_rows):
            raise ValueError("The Qwen tokenizer must append its document boundary token")
        ordered = sorted(range(len(token_rows)), key=sizes.__getitem__)
        output = np.empty((len(texts), DIMS), dtype=np.float16)
        for start in range(0, len(ordered), self.batch_size):
            indices = ordered[start:start+self.batch_size]
            width = sizes[indices[-1]]
            inputs = mx.array([token_rows[n] + [self.pad] * (width - sizes[n]) for n in indices])
            # The decoder is causal. Right padding cannot affect the last real token.
            states = self.decoder(inputs)
            pooled = states[mx.arange(len(indices)), mx.array([sizes[n] - 1 for n in indices])].astype(mx.float32)
            normalized = pooled / mx.linalg.norm(pooled, axis=1, keepdims=True)
            output[indices] = np.asarray(normalized.astype(mx.float16))
        if not np.isfinite(output).all():
            raise ValueError("The encoder returned a non-finite vector")
        return output, sum(sizes)


def smoke(encoder, path):
    documents = json.loads((path / "documents.json").read_text())
    lines = [documents[key] for key in sorted(documents)[:512]]
    short = "The capital of China is Beijing."
    control, _ = encoder.encode([short])
    mixed, _ = encoder.encode([short, *lines[:8]])
    agreement = float(control[0].astype(np.float32) @ mixed[0].astype(np.float32))
    assert agreement > 0.999
    q = "Instruct: Given a web search query, retrieve relevant passages that answer the query\nQuery:"
    standard = [q + "What is the capital of China?", q + "Explain gravity",
                short, "Gravity attracts two bodies and gives weight to physical objects."]
    vectors, _ = encoder.encode(standard)
    similarities = vectors[:2].astype(np.float32) @ vectors[2:].astype(np.float32).T
    assert np.all(similarities.diagonal() > similarities[::-1].diagonal())
    started = perf_counter()
    _, tokens = encoder.encode(lines)
    took = perf_counter() - started
    print(json.dumps({"vectors": len(lines), "tokens": tokens, "seconds": round(took, 3),
                      "tokens_per_second": round(tokens / took), "batch_agreement": agreement,
                      "public_smoke_similarities": similarities.tolist()}), flush=True)


def encode_domain(encoder, path):
    specs = {
        "model_revision": MODEL_REVISION,
        "model_files": MODEL_FILES,
        "software": {name: version(name) for name in ("mlx", "mlx-lm", "numpy", "tokenizers")},
        "dimensions": DIMS, "max_tokens": MAX_TOKENS, "batch_size": encoder.batch_size,
        "inputs": {name: hash_file(path / f"{name}.json") for name in ("documents", "queries")},
    }
    provenance_path = path / "embedding-input.json"
    if provenance_path.exists():
        assert json.loads(provenance_path.read_text()) == specs
    else:
        save_state(provenance_path, specs)
    progress_path = path / "embedding-progress.json"
    progress = json.loads(progress_path.read_text()) if progress_path.exists() else {"documents": {}, "queries": {}}
    for name in specs["inputs"]:
        pending = json.loads((path / f"{name}.json").read_text())
        rows = [pending[key] for key in sorted(pending)]
        folder = path / name
        folder.mkdir(exist_ok=True)
        for start in range(0, len(rows), SHARD_ROWS):
            end = min(start + SHARD_ROWS, len(rows))
            shard = folder / f"{start:06}.npy"
            if shard.name in progress[name]:
                previous = progress[name][shard.name]
                assert hash_file(shard) == previous["sha256"] and previous["rows"] == end - start
                continue
            started = perf_counter()
            values, tokens = encoder.encode(rows[start:end])
            temp = shard.with_suffix(".tmp")
            with temp.open("wb") as output:
                np.save(output, values, allow_pickle=False)
            temp.replace(shard)
            took = perf_counter() - started
            progress[name][shard.name] = {"rows": len(values), "tokens": tokens, "sha256": hash_file(shard),
                                           "seconds": round(took, 3)}
            save_state(progress_path, progress)
            print(f"{path.name}: {name} {end}/{len(rows)}, {tokens / took:.0f} tokens/s.", flush=True)
    save_state(path / "embedding-audit.json", {**specs, "vectors": progress})


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("mode", choices=("smoke", "encode"))
    cli.add_argument("--weights", type=Path, required=True)
    cli.add_argument("--inputs", type=Path, required=True)
    cli.add_argument("--batch", type=int, default=96)
    args = cli.parse_args()
    if args.batch < 1:
        cli.error("--batch must be positive")
    if any(hash_file(args.weights / name) != expected for name, expected in MODEL_FILES.items()):
        raise ValueError("The Qwen model files differ from the pinned conversion")
    with (args.inputs / ".embedding.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        encoder = Encoder(args.weights, args.batch)
        if args.mode == "smoke":
            smoke(encoder, args.inputs)
        else:
            encode_domain(encoder, args.inputs)


if __name__ == "__main__":
    main()
