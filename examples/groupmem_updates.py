"""Recover quoted decision evidence near GroupMemBench search anchors."""

import argparse
import html
import json
import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta
from math import log1p
from pathlib import Path

from quotemem_team.search import terms
from quotemem_team.semantic import STOP_WORDS


UPDATE_QUERY = re.compile(
    r"\b(?:current(?:ly)?|latest|most recent|new(?:est)?|now|revis(?:ed|ion)|updat(?:ed|e)|"
    r"final|decided|agreed|(?:team|we) (?:using|handling|following|doing))\b", re.I,
)
REVISION = re.compile(
    r"\b(?:instead|going forward|as of now|no longer|switch(?:ing|ed|es)?|replac(?:e|ing|ed)|"
    r"roll(?:ing)? back|revert(?:ing|ed)?|revis(?:ed|ing)|chang(?:e|ed|ing) (?:to|from)|"
    r"updat(?:e|ed|ing) (?:to|from)|mov(?:e|ed|ing) (?:to|from)|"
    r"revers(?:e|ed|ing)|shift(?:ed|ing)? to)\b", re.I,
)
COMMIT = re.compile(
    r"\b(?:confirmed|approved|agreed|decided|decision|locked|signed off|go ahead|"
    r"we(?:'ll| will)|proceed(?:ing)? with|stick(?:ing)? with)\b", re.I,
)
TENTATIVE = re.compile(r"\b(?:maybe|perhaps|proposal|propos(?:e|ed)|option|suggest(?:ed)?|"
                       r"could we|what if|consider(?:ing)?)\b", re.I)
QUERY_NOISE = {"current", "currently", "approach", "latest", "team", "process", "change",
               "happening", "update", "updated", "final", "plan", "status", "now",
               "using", "handling", "following"}
THREAD_SPAN = timedelta(hours=24)
SINGLE_ANCHOR = re.compile(r"(?:^| / )msg_node=([^\s/\]]+)")


@dataclass(frozen=True)
class Message:
    node: str
    channel: str
    timestamp: str
    time: datetime
    author: str
    role: str
    parent: str | None
    text: str
    words: frozenset
    revision: bool
    committed: bool
    tentative: bool

    def render(self):
        return f"[{self.channel} / {self.timestamp} / {self.author} ({self.role}) / {self.node}]\n{self.text}"


def update_query(question):
    return bool(UPDATE_QUERY.search(question))


def pack(passages, additions):
    """Keep the first evidence and fit whole tagged quotes in the original budget."""
    budget = len("\n\n".join(passages).encode())
    if not passages:
        return passages
    protected = min(3, len(passages))
    selected = []
    for passage in additions:
        trial = "\n\n".join([*passages[:protected], *selected, passage])
        if len(trial.encode()) <= budget and protected + len(selected) < 10:
            selected.append(passage)
    if not selected:
        return passages
    output = [*passages[:protected], *selected]
    size = len("\n\n".join(output).encode())
    for passage in passages[protected:]:
        extra = len(passage.encode()) + 2
        if len(output) == 10 or size + extra > budget:
            break
        output.append(passage)
        size += extra
    return output


class TranscriptIndex:
    def __init__(self, transcripts):
        self.by_node = {}
        self.children = defaultdict(list)
        self.by_channel = {}
        self.local_positions = {}
        self.postings = defaultdict(list)
        for channel, rows in sorted(transcripts.items()):
            window = []
            for row in sorted(rows, key=lambda item: (item["timestamp"], item["msg_node"])):
                text = html.unescape(row["content"]).strip()
                if not text:
                    continue
                message = Message(
                    row["msg_node"], channel, row["timestamp"], datetime.fromisoformat(row["timestamp"]),
                    row["author"], row["role"], row.get("reply_to"), text, frozenset(terms(text)),
                    bool(REVISION.search(text)), bool(COMMIT.search(text)), bool(TENTATIVE.search(text)),
                )
                if message.node in self.by_node:
                    raise ValueError(f"Duplicate transcript message identifier: {message.node}")
                self.by_node[message.node] = message
                self.local_positions[message.node] = len(window)
                window.append(message)
                if message.parent:
                    self.children[message.parent].append(message)
                for word in message.words:
                    self.postings[word].append(message.node)
            self.by_channel[channel] = window
        size = len(self.by_node)
        average = sum(len(item.words) for item in self.by_node.values()) / max(1, size)
        # BM25 on distinct terms, with the positive IDF used by Lucene.
        self.length_weights = {node: 2.5 / (1 + 1.5 * (0.25 + 0.75 * len(item.words) / max(1, average)))
                               for node, item in self.by_node.items()}
        self.term_weights = {word: log1p((size - len(nodes) + 0.5) / (len(nodes) + 0.5))
                             for word, nodes in self.postings.items()}

    def passage_nodes(self, passages):
        nodes = set()
        for passage in passages:
            head = passage.split("\n", 1)[0]
            match = SINGLE_ANCHOR.search(head.lstrip("["))
            if match:
                nodes.add(match.group(1))
            else:
                pieces = head.rsplit(" / ", 2)
                if len(pieces) == 3:
                    nodes.update(pieces[1:])
        return nodes & self.by_node.keys()

    def neighbors(self, anchor):
        if (parent := self.by_node.get(anchor.parent)) is not None:
            yield parent
        yield from self.children[anchor.node]
        offset = self.local_positions[anchor.node]
        for item in self.by_channel[anchor.channel][max(0, offset - 2):offset + 3]:
            if abs(item.time - anchor.time) <= THREAD_SPAN:
                yield item

    def scores(self, query):
        scores = defaultdict(float)
        for word in sorted(query & self.term_weights.keys()):
            for node in self.postings[word]:
                scores[node] += self.term_weights[word] * self.length_weights[node]
        return scores

    def unseen(self, nodes, passages):
        existing = [" ".join(passage.split()) for passage in passages]
        original = self.passage_nodes(passages)
        return [self.by_node[node] for node in nodes
                if node not in original
                and not any(" ".join(self.by_node[node].text.split()) in passage for passage in existing)]


class UpdateIndex(TranscriptIndex):
    def retrieve(self, question, passages):
        query = terms(question) - STOP_WORDS - QUERY_NOISE
        if not query or not update_query(question):
            return []
        scores = self.scores(query)
        ranked = sorted(scores, key=lambda node: (-scores[node], node))[:32]
        seeds = [self.by_node[node] for node in ranked]
        original = self.passage_nodes(passages)
        if not (seeds or original):
            return []
        lexical = {node: scores[node] / scores[ranked[0]] for node in ranked}
        anchors = seeds[:12] + [self.by_node[node] for node in sorted(original)]
        related = {}
        for anchor in anchors:
            weight = lexical.get(anchor.node, 0.5)
            for item in self.neighbors(anchor):
                related[item.node] = max(weight, related.get(item.node, 0))
        candidates = [item for item in self.unseen(dict.fromkeys([*ranked, *related]), passages)
                      if query & item.words]

        def order(item):
            overlap = len(query & item.words) / len(query)
            score = (2 * lexical.get(item.node, 0) + 2 * overlap
                     + 0.6 * related.get(item.node, 0) + 0.8 * item.revision
                     + 0.35 * item.committed - 0.65 * (item.tentative and not item.committed))
            return -score, item.node

        ranked_candidates = sorted(candidates, key=order)
        primary = next((item for item in ranked_candidates if (item.revision or item.committed)
                        and len(query & item.words) >= min(2, len(query))), None)
        if primary is None:
            return []
        close = {item.node for item in self.neighbors(primary)}
        companion = [item for item in ranked_candidates if item.node != primary.node
                     and (item.node in close or item.channel == primary.channel and item.time < primary.time)
                     and ((query & item.words) - QUERY_NOISE)]
        selected = [primary, *companion[:1]]
        return sorted(selected, key=lambda item: (item.time, item.node))

    def augment(self, question, passages):
        return pack(passages, [item.render() for item in self.retrieve(question, passages)])


def main():
    from examples.groupmem import CORPORA, REVISION, verified
    from examples.groupmem_judge import prepare_replay

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset-dir", type=Path, required=True)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--arm", default="message_thread_hybrid")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    bundle = json.loads(args.baseline.read_text())
    domain = bundle.get("domain")
    if bundle.get("revision") != REVISION or domain not in CORPORA:
        parser.error("Use a passage bundle for the pinned GroupMemBench domain.")
    rows, _, _ = prepare_replay(args.dataset_dir, bundle, args.arm)
    path = args.dataset_dir / "data" / "final" / domain / f"synthetic_domain_channels_rolevariants_{domain}.json"
    index = UpdateIndex(json.loads(verified(path, CORPORA[domain][0])))
    baseline = bundle[args.arm]
    contexts = {row["id"]: index.augment(row["question"], baseline[row["id"]]) for row in rows}
    result = {key: bundle[key] for key in ("revision", "domain", "metric", "question_count", "per_type")}
    result["update_trails"] = contexts
    with args.output.open("x", encoding="utf-8") as output:
        json.dump(result, output, ensure_ascii=False)
        output.write("\n")
    print(f"{domain}: {sum(contexts[id] != baseline[id] for id in contexts)}/{len(contexts)} changed", flush=True)


if __name__ == "__main__":
    main()
