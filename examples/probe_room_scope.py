"""Exercise Team grants against the QuoteMem Writer and bundled HeavenBase.

Run in the pinned QuoteMem environment with this repository on PYTHONPATH.
Creates only disposable databases and makes no provider calls.
"""

import os
import tempfile
import time
from pathlib import Path

from quotemem.core.errors import QuoteMemError
from quotemem.core.identity import new_ulid
from quotemem.providers.auth import AuthRequest
from quotemem.providers.keyring import LocalKeyring
from quotemem.store.hb_runtime import open_runtime
from quotemem.store.writer import Writer

from quotemem_team.room_scope import RoomGrantProvider, RoomScope
from quotemem_team.rooms import create, set_member
from quotemem_team.store import Store


def clock():
    return time.time_ns() // 1_000_000


def resolve(db, workspace, token, binding, keyring):
    actor = Store.authenticate(db, workspace, f"Bearer {token}")
    return RoomGrantProvider(db, actor, binding, keyring).resolve(
        AuthRequest(requested_scope=binding.scope, now_ms=clock())
    )


def register(writer, binding, grant):
    scope = binding.scope
    writer.register_scope(scope.scope_kind, scope.scope_id, binding.identity, clock(), grant=grant, clock=clock)


def must_deny(operation):
    try:
        operation()
    except QuoteMemError as exc:
        if exc.code == "scope_denied":
            return
        raise
    raise AssertionError("QuoteMem unexpectedly granted a Room scope")


def main():
    keyring = LocalKeyring(os.urandom(32))
    room = RoomScope("scope-probe", "dfx", "room")
    other = RoomScope(room.workspace, "unrelated", "room")
    private = RoomScope(room.workspace, room.room, "private", "alice")
    maintainer = RoomScope(room.workspace, room.room, "maintainers")
    with tempfile.TemporaryDirectory(prefix="qm-team-project-scope-") as tmp:
        team = Store(Path(tmp) / "team-authority")
        lead = team.member(room.workspace, "lead", "admin")
        alice = team.member(room.workspace, "alice", "member")
        codex = team.issue_credential(room.workspace, "alice", "agent", "codex")
        pi = team.issue_credential(room.workspace, "alice", "agent", "pi")
        outsider = team.member(room.workspace, "outsider", "member")
        with team.transaction(write=True) as db:
            owner = Store.authenticate(db, room.workspace, f"Bearer {lead}")
            create(db, owner, {"room_id": room.room})
            set_member(db, owner, room.room, "alice", "member")
        with open_runtime(Path(tmp) / "store", "team") as runtime, team.transaction() as db:
            writer = Writer(runtime, new_ulid(), 1024, keyring.digest)
            grant = resolve(db, room.workspace, codex, room, keyring)
            assert resolve(db, room.workspace, pi, room, keyring).principal_id == grant.principal_id
            register(writer, room, grant)
            with writer.write_scope():
                initial = writer.read_initial_scope_registration(room.scope, room.identity)
            assert len(initial) == 5
            register(writer, room, grant)
            with writer.write_scope():
                assert initial == writer.read_initial_scope_registration(room.scope, room.identity)
            must_deny(lambda: register(writer, other, grant))
            must_deny(lambda: resolve(db, room.workspace, outsider, room, keyring))
            must_deny(lambda: resolve(db, room.workspace, lead, private, keyring))
            must_deny(lambda: resolve(db, room.workspace, alice, maintainer, keyring))
            assert writer.get_control(f"scope:{other.scope.scope_id}") is None
        with team.transaction(write=True) as db:
            owner = Store.authenticate(db, room.workspace, f"Bearer {lead}")
            set_member(db, owner, room.room, "alice", "remove")
        with team.transaction() as db:
            must_deny(lambda: resolve(db, room.workspace, codex, room, keyring))
    print("Native project scope: grant checked, two devices linked, replay unchanged, cross-scope and revoked grants denied")


if __name__ == "__main__":
    main()
