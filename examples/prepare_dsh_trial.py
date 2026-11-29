"""Create a disposable two-person DSH trial on the QuoteMem/HeavenBase store."""

import argparse
import os
from contextlib import closing
from pathlib import Path

from quotemem_team import positioning, rooms
from quotemem_team.store import Store, encode


WORKSPACE = "dsh-trial"
ROOM = "dfx"
CONCLUSION = "DFX 连接池耗尽导致灰度请求排队"


def prepare(store):
    store.member(WORKSPACE, "alice", "admin")
    store.member(WORKSPACE, "bob", "member")
    with store.transaction(write=True) as db:
        alice = store.local_actor(db, WORKSPACE, "alice")
        rooms.create(db, alice, {"room_id": ROOM, "position": {
            "purpose": "Share verified DFX troubleshooting conclusions",
            "categories": ["root_cause"],
        }})
        rooms.set_member(db, alice, ROOM, "bob", "member")
        positioning.edit(db, alice, ROOM, {"expected_version": 1,
            "profile": {"grants": {"root_cause": "room"}, "private_categories": ["personal_note"]},
            "reason": "Authorize verified root causes for the trial"}, member=True, direct=True)
        source = store.evidence(db, alice, {"scope": f"room:{ROOM}", "evidence_mode": "quote",
                                           "source": "demo:dfx-observation", "quote": CONCLUSION})
    return {"workspace": WORKSPACE, "room": ROOM, "conclusion": CONCLUSION, **source,
            "author_agent_token": store.issue_credential(WORKSPACE, "alice", "agent", "dsh"),
            "reader_agent_token": store.issue_credential(WORKSPACE, "bob", "agent", "dsh")}


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("authority_dir", type=Path)
    args = cli.parse_args()
    os.umask(0o077)
    try:
        args.authority_dir.mkdir(mode=0o700)
    except FileExistsError:
        cli.error("Choose a new directory for the disposable trial")
    with closing(Store(args.authority_dir)) as store:
        print(encode(prepare(store)))


if __name__ == "__main__":
    main()
