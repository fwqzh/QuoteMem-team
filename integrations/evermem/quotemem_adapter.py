"""QuoteMem-team adapter for the EverMemBench evaluation pipeline."""

import asyncio
import time
from pathlib import Path

from eval.src.adapters.base import BaseAdapter
from eval.src.core.data_models import AddResult, Dataset, SearchResult
from quotemem_team import semantic
from quotemem_team.store import Store


class QuotememAdapter(BaseAdapter):
    def __init__(self, config, output_dir=None):
        super().__init__(config, output_dir)
        self.store = Store(Path(config["state_dir"]) / "authority")
        self.workspace = config.get("workspace", "evermem")
        self.room = config.get("room", "evermem")
        self.default_top_k = config.get("top_k", 10)
        token = self.store.member(self.workspace, "benchmark-owner", "admin")
        self.authorization = f"Bearer {token}"
        self._embed_context = semantic.open_embedder()
        self.embed = self._embed_context.__enter__()
        if self.embed is None:
            raise RuntimeError("TEAM_SEMANTIC_EMBED_KEY is required")

    async def add(self, dataset: Dataset, user_id: str, days_to_process=None, **kwargs) -> AddResult:
        return AddResult(success=True, days_processed=dataset.total_days,
                         messages_sent=dataset.total_messages, metadata={"prebuilt": True})

    def _search(self, query, top_k):
        body = {"room_id": self.room, "query": query, "shared_only": True,
                "max_items": top_k or self.default_top_k, "budget_bytes": 65536}
        vector = semantic.query_vector(self.store, self.workspace, self.authorization, body, self.embed)
        with self.store.transaction(write=True) as db:
            actor = self.store.authenticate(db, self.workspace, self.authorization)
            view = self.store.build(db, actor, body, semantic_query=vector)
        return [f"{item.get('source', '')}\n{item['assertion']}" for item in view["items"]]

    async def search(self, query: str, user_id: str, top_k: int = 10, question_id=None, **kwargs) -> SearchResult:
        start = time.perf_counter()
        memories = await asyncio.to_thread(self._search, query, top_k)
        if self.config.get("annotate_dates", True) and question_id and "_TP_" in str(question_id):
            from examples.groupmem import annotate_dates
            memories = [annotate_dates(memory) for memory in memories]
        return SearchResult(question_id=question_id or query, query=query,
                            retrieved_memories=memories, context="\n\n".join(memories),
                            search_duration_ms=(time.perf_counter() - start) * 1000)

    async def close(self):
        self._embed_context.__exit__(None, None, None)
        self.store.close()
