"""Compatibility package for the source-grounded memory layer."""

from examples.memory_store import MemoryRecord, MemoryStore
from examples.memory_ingest import ingest_dialogue
from examples.memory_router import select_records
from examples.memory_synthesize import append_records, compose_context

__all__ = ["MemoryRecord", "MemoryStore", "ingest_dialogue", "select_records",
           "append_records", "compose_context"]
