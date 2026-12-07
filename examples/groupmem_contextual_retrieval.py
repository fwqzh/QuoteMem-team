"""Compare contextual indexing of original messages in GroupMemBench."""

import sqlite3
from contextlib import closing
from dataclasses import dataclass

from examples.groupmem_bridges import SEARCH_NOISE
from quotemem_team.search import terms


CONTEXT_WORDS = 48
INDEX_VIEWS = ("original", "metadata", "previous", "reply")


@dataclass(frozen=True)
class Context:
    """Keep an added search excerpt attributable to its own source."""

    node: str
    text: str


def context_for(message):
    if message is None:
        return None
    return Context(message.node, " ".join(message.text.split(maxsplit=CONTEXT_WORDS)[:CONTEXT_WORDS]))


def contexts(index):
    """Return explicit reply parents and earlier chronological controls."""
    reply, previous = {}, {}
    for messages in index.by_channel.values():
        for offset, message in enumerate(messages):
            parent = index.by_node.get(message.parent)
            if parent is None or parent.channel != message.channel or parent.time >= message.time:
                continue
            reply[message.node] = context_for(parent)
            # The control adds earlier text from the same conversation. It
            # excludes the actual parent and uses the same excerpt length cap.
            prior = next(
                (item for i in range(offset - 1, max(-1, offset - 5), -1)
                 if (item := messages[i]).node != parent.node and item.time < message.time),
                None,
            )
            if prior is not None:
                previous[message.node] = context_for(prior)
    return reply, previous


def metadata_text(message):
    return f"{message.channel}. {message.role}."


def indexed_text(message, context):
    if context is None:
        return f"{metadata_text(message)} {message.text}"
    return f"{metadata_text(message)} Previous message: {context.text}\nMessage: {message.text}"


class ContextualSearch:
    """Attach context only in the index. Returned IDs identify original messages."""

    def __init__(self, index):
        self.nodes = sorted(index.by_node)
        self.replies, self.previous = contexts(index)
        self.records = [
            (i, message.text, indexed_text(message, None),
             indexed_text(message, self.previous.get(node)),
             indexed_text(message, self.replies.get(node)))
            for i, node in enumerate(self.nodes, 1)
            for message in (index.by_node[node],)
        ]

    def run(self, requests, *, limit):
        with closing(sqlite3.connect(":memory:")) as db:
            for view in INDEX_VIEWS:
                db.execute(f"CREATE VIRTUAL TABLE {view} USING fts5(body, tokenize='porter unicode61')")
            for column, view in enumerate(INDEX_VIEWS, 1):
                db.executemany(f"INSERT INTO {view}(rowid,body) VALUES (?,?)",
                               ((row[0], row[column]) for row in self.records))
            db.commit()
            return {
                case: self.rank(db, question, shown, limit)
                for case, (question, shown) in requests.items()
            }

    def rank(self, db, question, shown, limit):
        vocabulary = sorted(terms(question) - SEARCH_NOISE)
        if not vocabulary:
            return {view: [] for view in INDEX_VIEWS}
        pattern = " OR ".join(f'"{part.replace(chr(34), chr(34) * 2)}"' for part in vocabulary)
        results = {}
        for view in INDEX_VIEWS:
            rows = db.execute(f"SELECT rowid FROM {view} WHERE {view} MATCH ? "
                              f"ORDER BY bm25({view}), rowid LIMIT ?", (pattern, limit + len(shown)))
            results[view] = [self.nodes[i - 1] for (i,) in rows if self.nodes[i - 1] not in shown][:limit]
        return results
