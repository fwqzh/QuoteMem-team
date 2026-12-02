"""Index one Room with the benchmark-only local embedder."""

import argparse
import time
from pathlib import Path

from quotemem_team import semantic
from quotemem_team.store import Store

from examples.local_embed import open_local


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state-dir", type=Path, required=True)
    parser.add_argument("--workspace", required=True)
    parser.add_argument("--room", required=True)
    parser.add_argument("--model", default=None)
    parser.add_argument("--workers", type=int, default=1)
    args = parser.parse_args()

    store = Store(args.state_dir / "authority")
    embed = open_local(args.model)
    started = time.perf_counter()
    result = semantic.index_room(store, args.workspace, args.room, embed, workers=args.workers)
    print({"space": embed.space, "result": result, "seconds": round(time.perf_counter() - started, 1)})
    store.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
