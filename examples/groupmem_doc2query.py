"""Generate source-only search keys from an authorized GroupMemBench archive."""

import argparse
import json
from pathlib import Path
from time import perf_counter

from examples.groupmem import CORPORA, verified
from examples.groupmem_episode_index import EpisodeIndex
from examples.groupmem_evidence_routes_trial import read, sha, write
from quotemem_team.store import digest


REVISION = "eb04306040c87ff35caa4c87078dfd94a6b7b64e"
MODEL_SHA = {
    "config.json": "40f98f011f6d73e1e2f92f3850e3029eb6b9890e128cfbe1db404e38f972d407",
    "pytorch_model.bin": "e70479fde0478b478ba9ba05d071ccf4eea2bfae51215166ef94ee918837f4d0",
    "special_tokens_map.json": "4720c0fddbe4c5991334f85ad7073d9bd0a294a8ba4641a2f8dab614ca825949",
    "spiece.model": "d60acb128cf7b7f2536e8f38a5b18a05535c9e14c7a355904270e15b0945ea86",
    "tokenizer.json": "05c00938fe5bc2e6d9c0435906d1cf8a406ccf26b31a2e19d738922e4e7d8f9e",
    "tokenizer_config.json": "02acf68928f8272247f273c99ba40aceae2f3f51e15411f9fd842f576d9987bc",
}
BATCH = 64
CHUNK = 512
SOURCE_TOKENS = 192
QUERY_TOKENS = 24


def archive_from(dataset, domain):
    source = dataset / "data" / "final" / domain / f"synthetic_domain_channels_rolevariants_{domain}.json"
    return EpisodeIndex(json.loads(verified(source, CORPORA[domain][0])), declared=True)


def load_model(path):
    from transformers import AutoModelForSeq2SeqLM, AutoTokenizer
    import torch

    for name, expected in MODEL_SHA.items():
        if sha(path / name) != expected:
            raise ValueError(f"{name} does not match the pinned doc2query checkpoint")
    device = "mps" if torch.backends.mps.is_available() else "cpu"
    dtype = torch.float16 if device == "mps" else torch.float32
    tokenizer = AutoTokenizer.from_pretrained(path, local_files_only=True, trust_remote_code=False)
    model = AutoModelForSeq2SeqLM.from_pretrained(
        path, local_files_only=True, trust_remote_code=False, torch_dtype=dtype, weights_only=True,
    ).to(device).eval()
    return tokenizer, model, device, str(dtype)


def generate(tokenizer, model, device, rows):
    import torch

    texts = [message.text for message in rows]
    # Limit padding variance and retain the original message ordering.
    order = sorted(range(len(rows)), key=lambda i: (len(texts[i]), rows[i].node))
    expansions = [""] * len(rows)
    for start in range(0, len(order), BATCH):
        positions = order[start:start + BATCH]
        encoded = tokenizer([texts[i] for i in positions], max_length=SOURCE_TOKENS,
                            truncation=True, padding=True, return_tensors="pt").to(device)
        with torch.inference_mode():
            result = model.generate(**encoded, max_new_tokens=QUERY_TOKENS, do_sample=False, use_cache=True)
        for index, query in zip(positions, tokenizer.batch_decode(result, skip_special_tokens=True), strict=True):
            expansions[index] = " ".join(query.split())
    return dict(zip((row.node for row in rows), expansions, strict=True))


def index(args):
    import torch
    from transformers import __version__ as transformers_version

    tokenizer, model, device, dtype = load_model(args.output / "model")
    for domain in args.domains:
        archive = archive_from(args.dataset_dir, domain)
        messages = archive.transcript.by_node
        nodes = sorted(messages)
        root = args.output / domain.lower()
        root.mkdir(exist_ok=True, parents=True)
        protocol = {
            "domain": domain, "source": CORPORA[domain][0],
            "model": "doc2query/msmarco-t5-small-v1", "model_revision": REVISION, "files": MODEL_SHA,
            "backend": device, "dtype": dtype, "torch": torch.__version__, "transformers": transformers_version,
            "max_source_tokens": SOURCE_TOKENS, "max_query_tokens": QUERY_TOKENS, "sourced_nodes": len(nodes),
            "batch": BATCH, "chunk": CHUNK, "decode": "one greedy search query per original message",
        }
        write(root / "index.json", protocol)
        proof = digest(protocol)
        started = perf_counter()
        recorded = {}
        for start in range(0, len(nodes), CHUNK):
            current = nodes[start:start + CHUNK]
            path = root / f"chunk-{start:05}.json"
            if path.exists():
                stored = read(path)
                assert stored["input"] == proof and stored["texts"].keys() == set(current)
            else:
                expansions = generate(tokenizer, model, device, [messages[node] for node in current])
                payload = {"input": proof, "texts": expansions}
                scratch = path.with_suffix(".tmp")
                scratch.write_text(json.dumps(payload, ensure_ascii=False, sort_keys=True) + "\n")
                scratch.replace(path)
                if (start // CHUNK + 1) % 4 == 0 or start + len(current) == len(nodes):
                    print(domain, start + len(current), "/", len(nodes), round(perf_counter() - started, 1),
                          "seconds", flush=True)
            recorded[path.name] = sha(path)
        write(root / "seal.json", {"index": sha(root / "index.json"), "chunks": recorded,
                                   "documents": len(nodes), "api_calls": 0})


def load_expansions(root, domain, nodes):
    protocol, seal = read(root / "index.json"), read(root / "seal.json")
    assert protocol["source"] == CORPORA[domain][0] and protocol["model_revision"] == REVISION
    assert protocol["files"] == MODEL_SHA and seal["index"] == sha(root / "index.json")
    emitted = {}
    for start in range(0, len(nodes), CHUNK):
        name = f"chunk-{start:05}.json"
        assert seal["chunks"][name] == sha(root / name)
        data = read(root / name)
        assert data["input"] == digest(protocol) and data["texts"].keys() == set(nodes[start:start + CHUNK])
        emitted.update(data["texts"])
    assert emitted.keys() == set(nodes) and seal["documents"] == len(nodes)
    return emitted, seal


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset-dir", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--domains", nargs="+", choices=CORPORA, default=["Technology"])
    index(parser.parse_args())


if __name__ == "__main__":
    main()
