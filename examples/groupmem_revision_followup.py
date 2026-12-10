"""Recompute the revision follow-up from fresh, visible original messages."""

import numpy as np

from examples.groupmem import CORPORA
from examples.groupmem_bge_segments import reader_packet
from examples.groupmem_claim_review import ReviewSources
from examples.groupmem_evidence_routes_trial import read, sha
from examples.groupmem_revision_documents import replacement_document
from examples.groupmem_revision_documents_trial import EVENT_BANK, complement
from examples.groupmem_subject_links_trial import DEPTH
from examples.groupmem_updates import update_query


class RevisionFollowup:
    """Index proposals separately from the Room's accepted decision state."""

    def __init__(self, assets, archive, domain, encoder, queries, pin):
        self.archive = archive
        self.visible = ReviewSources(archive)
        self.nodes = sorted(archive.transcript.by_node)
        positions = {node: index for index, node in enumerate(self.nodes)}
        root = assets / EVENT_BANK / domain
        source_index = root / "index.json"
        vectors_file = root / "event_keys.npy"
        proof = read(root / "vectors.json")
        index = read(source_index)
        assert proof["index"] == sha(source_index) and proof["vectors"]["event_keys"] == sha(vectors_file)
        assert index["source"] == CORPORA[domain.title()][0] and index["model"] == pin["model_hash"]
        assert index["tokenizer"] == pin["tokenizer_hash"]
        vectors = np.load(vectors_file, allow_pickle=False).astype(np.float32)
        owners = np.array([positions[item[0]] for item in index["events"]])
        assert vectors.shape == (len(owners), queries.shape[1]) and np.isfinite(vectors).all()
        self.event_scores = np.full((len(queries), len(self.nodes)), -np.inf, dtype=np.float32)
        for values, scores in zip(self.event_scores, queries @ vectors.T, strict=True):
            np.maximum.at(values, owners, scores)
        decisions = [(node, document) for node in self.nodes
                     if (document := replacement_document(archive.transcript.by_node[node], discourse=True))]
        self.revision_nodes = [node for node, _ in decisions]
        texts = [text for node, doc in decisions for text in doc.keys(archive.episodes[archive.membership[node]])]
        change_vectors = encoder.encode(texts)
        self.revision_scores = (queries @ change_vectors.T).reshape(len(queries), len(decisions), 3)[:, :, 2]

    def select(self, offset, question, prefix, opened, measure, policy):
        """Apply both pilot gates to the fresh context and retain every baseline passage."""
        if not update_query(question):
            return prefix, [], 0
        seen = {item["node"] for item in self.visible.packets(prefix)} | set(opened)
        revision = next((self.revision_nodes[i] for i in np.argsort(-self.revision_scores[offset], kind="stable")
                         if self.revision_nodes[i] not in seen), None)
        if revision is None:
            return prefix, [], 0
        scores = self.event_scores[offset]
        event = [self.nodes[i] for i in np.argsort(-scores, kind="stable")
                 if np.isfinite(scores[i]) and self.nodes[i] not in seen][:DEPTH + 1]
        combined = complement(question, event, [revision])
        if event[:DEPTH] == combined[:DEPTH]:
            return prefix, [], 0
        event_context, ordinary, event_tokens = reader_packet(prefix, event[:DEPTH], self.archive, measure)
        revised_context, revised, revised_tokens = reader_packet(prefix, combined[:DEPTH], self.archive, measure)
        if [item["node"] for item in ordinary] == [item["node"] for item in revised]:
            return prefix, [], 0
        if policy == "revision":
            return revised_context, [item["node"] for item in revised], revised_tokens
        return event_context, [item["node"] for item in ordinary], event_tokens
