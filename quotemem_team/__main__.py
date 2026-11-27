"""Local CLI and HTTP transport."""

import argparse
import json
import os
import sqlite3
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

from . import journal, lessons, publications, rooms, verification, workspace
from .quotemem import enqueue_withdrawal, read_quote, reconcile, run_withdrawals
from .store import Problem, Store, digest, encode, text


IDEMPOTENT_CREATES = {"evidence", "memories", "tasks", "proposals", "publications"}
IDEMPOTENT_ACTIONS = {"claim", "contribute", "adopt", "feedback", "confirm"}


def handler(store):
    class Handler(BaseHTTPRequestHandler):
        timeout = 15

        def log_message(self, *args):
            pass

        def reply(self, status, body):
            payload = encode(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def do_GET(self):
            if urlsplit(self.path).path == "/health":
                self.reply(200, {"status": "ok"})
            else:
                self.reply(404, {"error": "not_found"})

        def do_POST(self):
            try:
                parts = urlsplit(self.path).path.strip("/").split("/")
                if len(parts) < 4 or parts[:2] != ["v1", "workspaces"]:
                    raise Problem(404, "not_found")
                try:
                    size = int(self.headers.get("Content-Length", "0"))
                    if not 0 < size <= 65536:
                        raise ValueError
                    body = json.loads(self.rfile.read(size))
                    encode(body).encode("utf-8")
                    if not isinstance(body, dict):
                        raise ValueError
                except (ValueError, RecursionError):
                    raise Problem(400, "invalid_json") from None
                route = parts[3:]
                authorization = self.headers.get("Authorization")
                if len(route) == 3 and route[0] == "contexts" and route[-1] == "validate":
                    result = store.validate(parts[2], authorization, route[1], body)
                    self.reply(200, result)
                    return
                with store.transaction(write=route[-1] not in {"validate", "read", "artifacts", "history", "list", "identity"}) as db:
                    actor = store.authenticate(db, parts[2], authorization)
                    if route == ["memories"] and body.get("scope", "private") != "private":
                        raise Problem(422, "use_room_publication")
                    if (len(route) == 1 and route[0] in IDEMPOTENT_CREATES) or route[-1] in IDEMPOTENT_ACTIONS:
                        result = self.publish_once(db, actor, route, body)
                    else:
                        result = dispatch(store, db, actor, route, body)
                self.reply(200, result)
            except Problem as error:
                self.reply(error.status, {"error": error.code})
            except sqlite3.OperationalError as error:
                if error.sqlite_errorcode not in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
                    raise
                self.reply(503, {"error": "store_busy"})

        def publish_once(self, db, actor, route, body):
            operation_id = self.headers.get("Idempotency-Key")
            if operation_id is None:
                return dispatch(store, db, actor, route, body)
            key = (actor["workspace"], actor["principal"], "/".join(route), text(operation_id, 128))
            fingerprint = digest(body)
            existing = db.execute(
                "SELECT fingerprint,result FROM operations WHERE workspace=? AND owner=? AND route=? AND id=?",
                key,
            ).fetchone()
            if existing:
                result = json.loads(existing["result"])
                authorize_receipt(store, db, actor, route, result)
                if existing["fingerprint"] != fingerprint:
                    raise Problem(409, "idempotency_conflict")
                return result
            result = dispatch(store, db, actor, route, body)
            db.execute(
                "INSERT INTO operations VALUES (?,?,?,?,?,?)", (*key, fingerprint, encode(result))
            )
            return result

    return Handler


def authorize_receipt(store, db, actor, route, result):
    match route:
        case ["evidence"]:
            store.read_evidence(db, actor, result["evidence_id"], owner_only=True)
        case ["memories"]:
            store.authorized_revision(db, actor, result["revision_id"])
        case ["publications"] | ["publications", _, "confirm"] | ["publications", "versions", _, "confirm"]:
            publications.version(db, actor, result["version_id"])
        case ["proposals"]:
            workspace.visible_proposal(db, actor, result["proposal_id"])
        case ["proposals", _, "adopt"]:
            workspace.get_task(db, actor, result["id"])
        case ["lessons", revision, "feedback"]:
            visible = lessons.feedback(db, actor, revision, workspace.get_task,
                                       only=result["feedback_id"])
            if not visible["items"]:
                raise Problem(404, "not_found")
        case ["tasks", *_]:
            workspace.get_task(db, actor, result.get("task", result)["id"])
            for memory in result.get("memories", []):
                store.authorized_revision(db, actor, memory["revision_id"])


def dispatch(store, db, actor, route, body):
    match route:
        case ["identity"]:
            return dict(actor)
        case ["rooms"]:
            return rooms.create_room(db, actor, body)
        case ["rooms", "list"]:
            return rooms.list_rooms(db, actor)
        case ["publications"]:
            return publications.publish(db, actor, body)
        case ["publications", ref, "read"]:
            return publications.read(db, actor, ref)
        case ["publications", ref, "history"]:
            return publications.history(db, actor, ref)
        case ["publications", ref, "confirm" | "withdraw" as action] | [
            "publications", "versions", ref, "confirm" | "withdraw" as action,
        ]:
            return publications.manage(db, actor, ref, confirm=action == "confirm",
                                       by_publication=action == "withdraw" and len(route) == 3)
        case ["credentials"] | ["credentials", "revoke"]:
            if actor["role"] != "admin":
                raise Problem(403, "credential_admin_required")
            if len(route) == 1:
                return store.issue_credential(db, actor["workspace"], body.get("principal"), body.get("label"))
            return store.revoke_credential(db, actor["workspace"], body.get("credential_id"))
        case ["evidence"]:
            return store.evidence(db, actor, body)
        case ["evidence", ref, "read"]:
            return store.read_evidence(db, actor, ref, owner_only=True)
        case ["evidence", ref, "restrict"]:
            return store.restrict_evidence(db, actor, ref)
        case ["memories", ref, "history"]:
            return store.history(db, actor, ref)
        case ["evidence", ref, "withdraw"]:
            return store.withdraw(db, actor, ref)
        case ["memories"]:
            return store.publish(db, actor, body, owner_evidence=True)
        case ["proposals"]:
            return workspace.propose(db, actor, body, store)
        case ["proposals", ref, "adopt"]:
            return workspace.adopt(db, actor, ref)
        case ["lessons", revision, "feedback"]:
            return lessons.publish_feedback(db, actor, revision, body, store, workspace.get_task)
        case ["lessons", revision, "feedback", "read"]:
            return lessons.feedback(db, actor, revision, workspace.get_task)
        case ["rules", "verification"]:
            return verification.set_rule(db, actor, body)
        case ["tasks", task_id, "verify"]:
            verification.require_admin(actor)
            workspace.get_task(db, actor, task_id)
            return verification.attest(db, actor, task_id, body)
        case ["tasks"]:
            return workspace.create_task(db, actor, body)
        case ["tasks", "list"]:
            return workspace.list_tasks(db, actor, body)
        case ["tasks", task_id, "read"]:
            return workspace.get_task(db, actor, task_id)
        case ["tasks", task_id, "renew"]:
            return workspace.renew(db, actor, task_id, body)
        case ["tasks", task_id, "claim"]:
            return workspace.claim(db, actor, task_id, body)
        case ["tasks", task_id, "artifacts"]:
            return {"items": workspace.artifacts(db, actor, task_id)}
        case ["tasks", task_id, "retire-artifact"]:
            return workspace.retire_artifact(db, actor, task_id, body)
        case ["tasks", task_id, "contribute"]:
            return workspace.contribution(db, actor, task_id, body, store)
        case ["contexts"]:
            return store.build(db, actor, body)
        case ["contexts", ref, "refresh"]:
            return store.check(db, actor, ref, body, refresh=True)
        case _:
            raise Problem(404, "not_found")


def main():
    cli = argparse.ArgumentParser(prog="python -m quotemem_team")
    cli.add_argument("--db", default="team.sqlite3")
    commands = cli.add_subparsers(dest="command", required=True)
    member = commands.add_parser("member", help="Issue or rotate a local member credential")
    member.add_argument("workspace")
    member.add_argument("principal")
    member.add_argument("--role", default="member")
    revoke = commands.add_parser("revoke-member", help="Disable a principal's workspace credential")
    revoke.add_argument("workspace")
    revoke.add_argument("principal")
    device = commands.add_parser("issue-credential", help="Add a device credential for an existing member")
    device.add_argument("workspace")
    device.add_argument("principal")
    device.add_argument("label")
    device_revoke = commands.add_parser("revoke-credential", help="Revoke a single device credential")
    device_revoke.add_argument("workspace")
    device_revoke.add_argument("credential_id")
    room_new = commands.add_parser("room-create", help="Create a managed room")
    room_new.add_argument("workspace")
    room_new.add_argument("actor")
    room_new.add_argument("name")
    room_new.add_argument("--kind", choices=["team", "project", "external"], default="project")
    room_list = commands.add_parser("room-list", help="List rooms for a local principal")
    room_list.add_argument("workspace")
    room_list.add_argument("actor")
    room_member = commands.add_parser("room-member", help="Set or remove a room member")
    for name in ("workspace", "actor", "room_id", "principal"):
        room_member.add_argument(name)
    room_member.add_argument("room_role", choices=["member", "maintainer", "remove"])
    attest = commands.add_parser("attest-local-artifacts", help="Verify content-addressed files and issue a receipt")
    for name in ("workspace", "principal", "task_id", "rule_version", "contribution"):
        attest.add_argument(name)
    attest.add_argument("--artifact-dir", required=True)
    attest.add_argument("--max-bytes", type=int, default=128 * 1024 * 1024)
    import_quote = commands.add_parser("import-quote", help="Import an exact QuoteMem revision")
    for name in ("workspace", "principal", "user_id", "memory_id", "revision_id"):
        import_quote.add_argument(name)
    import_quote.add_argument("--url", default="http://127.0.0.1:8765")
    import_quote.add_argument("--index", type=int, default=0)
    import_quote.add_argument("--scope", default="private")
    sync = commands.add_parser("reconcile-quotes", help="Check imported quotes at one upstream")
    sync.add_argument("workspace")
    sync.add_argument("--url", default="http://127.0.0.1:8765")
    withdraw = commands.add_parser("enqueue-quote-withdrawal", help="Hide and queue an imported QuoteMem memory")
    withdraw.add_argument("evidence_id")
    withdraw.add_argument("--forget-entire-upstream-memory", action="store_true", required=True)
    worker = commands.add_parser("run-quote-withdrawals", help="Run pending QuoteMem withdrawal jobs")
    worker.add_argument("--url", default="http://127.0.0.1:8765")
    compact = commands.add_parser("compact-events", help="Retain the newest workspace events")
    compact.add_argument("workspace")
    compact.add_argument("--keep", type=int, default=10000)
    commands.add_parser("prune-contexts", help="Remove expired local context handles")
    serve = commands.add_parser("serve")
    serve.add_argument("--port", type=int, default=8770)
    args = cli.parse_args()
    os.umask(0o077)
    store = Store(args.db)
    if args.command == "member":
        try:
            print(store.member(args.workspace, args.principal, args.role))
        except Problem as error:
            cli.exit(1, f"{error.code}\n")
    elif args.command == "revoke-member":
        print(encode({"revoked": store.revoke_member(args.workspace, args.principal)}))
    elif args.command in {"issue-credential", "revoke-credential"}:
        try:
            with store.transaction(write=True) as db:
                if args.command == "issue-credential":
                    result = store.issue_credential(db, args.workspace, args.principal, args.label)
                else:
                    result = store.revoke_credential(db, args.workspace, args.credential_id)
            print(encode(result))
        except Problem as error:
            cli.exit(1, f"{error.code}\n")
    elif args.command in {"room-create", "room-member", "room-list"}:
        try:
            with store.transaction(write=args.command != "room-list") as db:
                actor = store.local_actor(db, args.workspace, args.actor)
                if args.command == "room-create":
                    result = rooms.create_room(db, actor, {"name": args.name, "kind": args.kind})
                elif args.command == "room-list":
                    result = rooms.list_rooms(db, actor)
                else:
                    result = rooms.set_room_member(db, actor, args.room_id, args.principal, args.room_role)
            print(encode(result))
        except Problem as error:
            cli.exit(1, f"{error.code}\n")
    elif args.command == "attest-local-artifacts":
        if not hasattr(os, "O_NOFOLLOW"):
            cli.error("attest-local-artifacts requires a Unix host")
        if args.max_bytes < 1:
            cli.error("--max-bytes must be positive")
        try:
            with open(args.contribution, "rb") as source:
                data = source.read(65537)
            if len(data) > 65536:
                raise ValueError
            contribution = json.loads(data)
            if not isinstance(contribution, dict):
                raise ValueError
            encode(contribution).encode("utf-8")
        except (OSError, ValueError, UnicodeError, RecursionError):
            cli.exit(1, "invalid_contribution_file\n")
        try:
            requirements = contribution.get("requires_artifacts", [])
            with store.transaction() as db:
                actor = store.local_actor(db, args.workspace, args.principal)
                verification.require_admin(actor)
                workspace.get_task(db, actor, args.task_id)
                inputs = workspace.required_artifacts(db, actor, requirements)
            verification.check_local_artifacts(args.artifact_dir, contribution, args.max_bytes, inputs.values())
            with store.transaction(write=True) as db:
                actor = store.local_actor(db, args.workspace, args.principal)
                verification.require_admin(actor)
                workspace.get_task(db, actor, args.task_id)
                workspace.required_artifacts(db, actor, requirements)
                result = verification.attest(db, actor, args.task_id, {
                    "rule_version": args.rule_version, "contribution": contribution,
                })
            print(encode(result))
        except Problem as error:
            cli.exit(1, f"{error.code}\n")
    elif args.command == "import-quote":
        try:
            quote = read_quote(args.url, args.user_id, args.memory_id, args.revision_id, args.index)
            with store.transaction(write=True) as db:
                actor = store.local_actor(db, args.workspace, args.principal)
                target = (args.url.rstrip("/"), args.user_id, args.memory_id)
                withdrawal = db.execute(
                    "SELECT 1 FROM quote_withdrawals WHERE endpoint=? AND user_id=? AND memory_id=?",
                    target,
                ).fetchone()
                if withdrawal:
                    raise Problem(409, "quotemem_withdrawal_exists")
                result = store.evidence(db, actor, {**quote, "scope": args.scope})
                db.execute("INSERT INTO quotemem_bindings VALUES (?,?,?,?,?,?)",
                           (result["evidence_id"], args.url.rstrip("/"), args.user_id,
                            args.memory_id, args.revision_id, args.index))
            print(encode(result))
        except Problem as error:
            cli.exit(1, f"{error.code}\n")
    elif args.command == "enqueue-quote-withdrawal":
        try:
            print(encode(enqueue_withdrawal(store, args.evidence_id)))
        except Problem as error:
            cli.exit(1, f"{error.code}\n")
    elif args.command == "run-quote-withdrawals":
        result = run_withdrawals(store, args.url)
        print(encode(result))
        if result["outstanding"]:
            cli.exit(1)
    elif args.command == "prune-contexts":
        with store.transaction(write=True) as db:
            removed = store.prune_contexts(db)
        print(encode({"removed": removed}))
    elif args.command == "compact-events":
        if args.keep < 0:
            cli.error("--keep cannot be negative")
        with store.transaction(write=True) as db:
            removed = journal.compact(db, args.workspace, args.keep)
        print(encode({"removed": removed}))
    elif args.command == "reconcile-quotes":
        result = reconcile(store, args.url, args.workspace)
        print(encode(result))
        if result["unavailable"]:
            cli.exit(1)
    else:
        with ThreadingHTTPServer(("127.0.0.1", args.port), handler(store)) as server:
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass


if __name__ == "__main__":
    main()
