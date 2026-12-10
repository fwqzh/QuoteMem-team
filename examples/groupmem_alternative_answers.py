"""Load only answer text for the disagreement check from audited GroupMemBench runs."""

from hashlib import sha256
import json


def checksum(path):
    h = sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def load_alternatives(folders, reference_protocol):
    cases = set(reference_protocol["cases"])
    answers = {case: [] for case in cases}
    manifests = {}
    if len(folders) != 3:
        raise ValueError("The evaluated guard uses three alternative answer archives")
    for folder in folders:
        archive = folder / "pairs.jsonl"
        audit = json.loads((folder / "audit.json").read_text())
        protocol_file = folder / "protocol.json"
        signature = checksum(archive)
        if (signature in manifests or signature != audit["file_hashes"][archive.name]
                or checksum(protocol_file) != audit["protocol_sha256"]):
            raise ValueError(f"Duplicate or unverified alternative answers at {folder}")
        protocol = json.loads(protocol_file.read_text())
        if (any(protocol[k] != reference_protocol[k] for k in ("model", "dataset_commit", "prompts_sha256"))
                or set(protocol["cases"]) != cases or len(protocol["cases"]) != len(cases)):
            raise ValueError(f"Incompatible alternative answer protocol at {folder}")
        seen = set()
        with archive.open(encoding="utf-8") as stream:
            for line in stream:
                row = json.loads(line)
                case, answer = row["case"], row["answer"]
                if case not in cases or case in seen or not isinstance(answer, str) or not answer.strip():
                    raise ValueError(f"Invalid alternative answer at {folder}")
                seen.add(case)
                answers[case].append(answer)
        if seen != cases:
            raise ValueError(f"Incomplete alternative answers at {folder}")
        manifests[signature] = audit["protocol_sha256"]
    return answers, manifests
