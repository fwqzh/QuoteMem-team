"""Retrieve and diversify messages from the conversation's source links."""

from bisect import bisect_left
from collections import defaultdict
from dataclasses import dataclass
from datetime import timedelta
import re
from urllib.parse import urlsplit

from examples.groupmem_bridges import DATE_EVIDENCE, DATE_QUESTION, FACET, OWNER_EVIDENCE, OWNER_QUESTION, SEARCH_NOISE
from examples.groupmem_investigator import compact
from examples.groupmem_updates import Message, update_query
from quotemem_team.search import terms


URL = re.compile(r"https?://[^\s<>\[\]\"']+", re.I)
JOIN = re.compile(r"\b(?:and|versus|compared (?:to|with)|as well as)\b", re.I)
FIRST_PERSON = re.compile(r"\b(?:i|me|my|mine)\b", re.I)
ARTIFACT_WINDOW = timedelta(days=21)


def artifact_links(text):
    """Recover stable links from source text without opening external files."""
    links = []
    for match in URL.finditer(text):
        url = match.group().rstrip(".,:;!?")
        while url.endswith(")") and url.count(")") > url.count("("):
            url = url[:-1]
        try:
            parsed = urlsplit(url)
        except ValueError:
            continue
        if parsed.netloc and len(parsed.path) > 1:
            links.append((parsed.netloc.casefold(), parsed.path.rstrip("/"), parsed.query))
    return tuple(dict.fromkeys(links))


@dataclass(frozen=True)
class Candidate:
    message: Message
    root: str
    priority: float
    words: frozenset[str]

    def rerank_text(self):
        item = self.message
        return f"{item.channel}. {item.author}, {item.role}. {item.text}"


class EvidencePaths:
    """Follow validated replies and shared source links within a caller-scoped archive."""

    def __init__(self, transcript):
        self.transcript = transcript
        self.parent = {}
        self.roots = {}
        self.children = defaultdict(list)
        self.links = {}
        by_link = defaultdict(list)
        for item in sorted(transcript.by_node.values(), key=lambda message: (message.time, message.node)):
            upstream = transcript.by_node.get(item.parent)
            if upstream and upstream.channel == item.channel and upstream.node in self.roots:
                self.parent[item.node] = upstream
                self.roots[item.node] = self.roots[upstream.node]
                self.children[upstream.node].append(item)
            else:
                self.roots[item.node] = item.node
            found = artifact_links(item.text)
            self.links[item.node] = found
            for link in found:
                by_link[link].append((item.time, item.node))
        self.by_link = {key: value for key, value in by_link.items() if len(value) > 1}

    def linked(self, item, lexical_scores):
        """Read the local reply chain and nearby uses of the same reference."""
        parent = self.parent
        ancestor = parent.get(item.node)
        for _ in range(4):
            if ancestor is None:
                break
            yield ancestor.node, 0.86
            ancestor = parent.get(ancestor.node)

        def local_rank(message):
            return -lexical_scores.get(message.node, 0), abs(message.time - item.time), message.node

        for child in sorted(self.children[item.node], key=local_rank)[:8]:
            yield child.node, 0.79
        for link in self.links[item.node]:
            if link not in self.by_link:
                continue
            members = self.by_link[link]
            pos = bisect_left(members, (item.time, item.node))
            nearby = [self.transcript.by_node[node] for time, node in members[max(0, pos - 24):pos + 25]
                      if node != item.node and abs(time - item.time) <= ARTIFACT_WINDOW]
            for related in sorted(nearby, key=local_rank)[:8]:
                yield related.node, 0.73

    def candidates(self, question, asker, original, episode_candidates=(), *, limit=80):
        """Build a query-specific bank from independent searches and their source paths."""
        index = self.transcript
        query = terms(question) - SEARCH_NOISE
        if not query:
            return []
        lexical = index.scores(query)
        scale = max(lexical.values(), default=1) or 1
        desired = DATE_EVIDENCE if DATE_QUESTION.search(question) else (
            OWNER_EVIDENCE if OWNER_QUESTION.search(question) else None)
        personal = bool(asker and FIRST_PERSON.search(question))
        current = update_query(question)
        priority = {}

        def offer(nodes, weight):
            for rank, node in enumerate(nodes):
                priority[node] = max(priority.get(node, 0), weight / (1 + rank / 18))

        global_hits = sorted(lexical, key=lambda node: (-lexical[node], node))[:64]
        offer(global_hits, 1)
        offer((item.node for item in episode_candidates), 1.06)
        for phrase in [*FACET.split(question, maxsplit=4), *JOIN.split(question, maxsplit=4)]:
            words = terms(phrase) - SEARCH_NOISE
            if 2 <= len(words) < len(query):
                scores = index.scores(words)
                offer(sorted(scores, key=lambda node: (-scores[node], node))[:9], 0.89)
        visible = sorted(index.passage_nodes(original[:7]))
        seeds = list(dict.fromkeys([*global_hits[:12], *visible[:12], *(p.node for p in episode_candidates[:8])]))
        for node in seeds:
            for linked, weight in self.linked(index.by_node[node], lexical):
                priority[linked] = max(priority.get(linked, 0), weight)

        def score(item):
            coverage = len(item.words & query) / len(query)
            intent = 0.17 * bool(desired and desired.search(item.text))
            authority = 0.19 * (personal and item.author == asker)
            revision = 0.15 * current * (item.revision + item.committed - (item.tentative and not item.committed))
            return priority[item.node] + 0.47 * lexical.get(item.node, 0) / scale + 0.25 * coverage + intent + authority + revision

        candidates = [Candidate(item, self.roots[item.node], score(item), item.words - SEARCH_NOISE)
                      for item in index.unseen(priority, original[:3])]
        return sorted(candidates, key=lambda card: (-card.priority, card.message.node))[:limit]


def select(candidates, rerank=None, *, limit=26):
    """Discount redundant passages while retaining updates and distinct speakers."""
    if not candidates or limit <= 0:
        return []
    pair_rank = {}
    if rerank is not None:
        scores = rerank([entry.rerank_text() for entry in candidates])
        if len(scores) != len(candidates):
            raise ValueError("Reranker did not score every candidate")
        ids = sorted(range(len(candidates)), key=lambda n: (-scores[n], n))
        pair_rank = {n: rank for rank, n in enumerate(ids)}

    weights = [(0.53 / (1 + n / 13) + 0.47 / (1 + pair_rank[n] / 13))
               if pair_rank else 1 / (1 + n / 13) for n in range(len(candidates))]
    picked, remaining = [], list(range(len(candidates)))
    redundancy = [0.0] * len(candidates)
    while remaining and len(picked) < limit:
        selected = max(remaining, key=lambda n: (weights[n] - 0.34 * redundancy[n], -n))
        picked.append(selected)
        remaining.remove(selected)
        prior = candidates[selected]
        for n in remaining:
            candidate = candidates[n]
            if (prior.message.committed != candidate.message.committed
                    or prior.message.revision != candidate.message.revision
                    or prior.message.author != candidate.message.author):
                continue
            overlap = len(prior.words & candidate.words) / max(1, len(prior.words | candidate.words))
            if overlap >= 0.48:
                penalty = overlap + 0.12 * (prior.root == candidate.root)
                redundancy[n] = max(redundancy[n], penalty)
    return [candidates[n].message for n in picked]


def assemble(original, matches, count, budget, *, anchor_count=3):
    """Build a bounded reader context with exact original passages and archive messages."""
    anchors = original[:anchor_count]
    ranked = [item.render() for item in matches]
    return compact(anchors, [*ranked, *original[anchor_count:]], count, budget)


def order_sources(archive, messages):
    """Expose reply or shared-reference relations between the selected messages."""
    earlier = {}
    selected = set(item.node for item in messages)
    groups = defaultdict(list)
    labels = {}
    roots = {}
    for item in sorted(messages, key=lambda value: (value.time, value.node)):
        upstream = archive.parent.get(item.node)
        link = next((earlier[url] for url in archive.links[item.node] if url in earlier), None)
        if upstream is not None and upstream.node in selected:
            parent, title = upstream.node, "Reply to"
        elif link is not None:
            parent, title = link, "Shared reference with"
        else:
            parent, title = None, None
        roots[item.node] = roots.get(parent, item.node)
        groups[roots[item.node]].append(item.node)
        if parent:
            if title == "Reply to" and item.revision and item.committed and not item.tentative:
                title = "Reply with change cue to"
            labels[item.node] = f"{title} {parent}"
        for url in archive.links[item.node]:
            earlier[url] = item.node
    by_rank = dict.fromkeys(roots[item.node] for item in messages)
    return [(node, labels.get(node)) for root in by_rank for node in groups[root]]
