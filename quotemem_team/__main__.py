"""Local CLI and HTTP transport."""

import argparse
import atexit
import json
import os
import sqlite3
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from . import decision_drafts, delivery, handoff, intake, journal, lessons, memory_index, positioning
from . import receipts, rooms, semantic, verification, workspace
from .client import WorkspaceClient
from .quotemem import enqueue_withdrawal, read_quote, reconcile, run_withdrawals
from .store import Problem, Store, digest, encode, text


DSH_BUNDLE = Path(__file__).with_name("dsh_bundle").resolve()


def handler(store, *, classifier=None, embed=None, compat_workspace=None, decision_room=None, decision_model=None):
    if decision_room is not None:
        try:
            rooms.room_id(decision_room)
        except Problem as error:
            raise ValueError("Invalid --decision-room") from error
        if not compat_workspace or decision_model is None:
            raise ValueError("--decision-room requires --compat-workspace and TEAM_DECISION_MODEL_KEY")
    if embed is not None:
        from .team_evidence import configured_model
        configured_model()  # Validate the optional local checkpoint before accepting traffic.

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
            path = urlsplit(self.path).path
            if path.startswith("/join/"):
                from .invitations import preview
                try:
                    with store.transaction() as db:
                        result = preview(db, path)
                    self.reply(200, result)
                except Problem as error:
                    self.reply(error.status, {"error": error.code})
            elif path == "/health":
                self.reply(200, {"status": "ok"})
            else:
                self.reply(404, {"error": "not_found"})

        def do_POST(self):
            try:
                parts = urlsplit(self.path).path.strip("/").split("/")
                compat_route = compat_workspace is not None and parts in (["add"], ["search"])
                if not compat_route and (len(parts) < 4 or parts[:2] != ["v1", "workspaces"]):
                    raise Problem(404, "not_found")
                try:
                    size = int(self.headers.get("Content-Length", "0"))
                    if not 0 < size <= 65536:
                        raise ValueError
                    raw = self.rfile.read(size)
                    if compat_route:
                        from .compat import execute

                        result = execute(store, compat_workspace, self.headers.get("Authorization"), parts[0], raw, embed)
                        self.reply(200, result)
                        return
                    body = json.loads(raw)
                    encode(body).encode("utf-8")
                    if not isinstance(body, dict):
                        raise ValueError
                except (ValueError, RecursionError):
                    raise Problem(400, "invalid_json") from None
                route = parts[3:]
                authorization = self.headers.get("Authorization")
                if route == ["invitations", "accept"]:
                    from .invitations import accept
                    with store.transaction(write=True) as db:
                        result = accept(db, parts[2], body)
                    self.reply(200, result)
                    return
                discovery = (decision_room is not None and parts[2] == compat_workspace
                             and body.get("room_id") == decision_room)
                if route == ["handoffs", "interpret"]:
                    if not discovery or os.environ.get("TEAM_LIVE_DECISIONS") != "1":
                        raise Problem(404, "not_found")
                    from .decision_policy import interpret

                    self.reply(200, interpret(store, parts[2], authorization, body, decision_model))
                    return
                if route in (["handoffs", "discover"], ["handoffs", "changes"]):
                    if not discovery:
                        raise Problem(404, "not_found")
                    from .decision_scan import run

                    self.reply(200, run(store, parts[2], authorization, body, decision_model,
                                        changes=route[-1] == "changes"))
                    return
                if len(route) == 3 and route[0] == "rooms" and route[2] == "intake":
                    self.reply(200, intake.submit(store, parts[2], authorization, route[1], body,
                                                  self.headers.get("Idempotency-Key"), classifier))
                    return
                if len(route) == 3 and route[0] == "contexts" and route[-1] == "validate":
                    self.reply(200, store.validate(parts[2], authorization, route[1], body))
                    return
                vector = None
                if embed is not None and route == ["contexts"] and "room_id" in body and body.get("shared_only") is True:
                    vector = semantic.query_vector(store, parts[2], authorization, body, embed)
                with store.transaction(write=route[-1] not in {"validate", "read", "artifacts", "history", "list", "check",
                                                                "identity", "mine", "readers", "states"}
                                            and route[:1] != ["receipts"]) as db:
                    actor = store.authenticate(db, parts[2], authorization)
                    if vector is not None:
                        result = store.build(db, actor, body, semantic_query=vector)
                    elif route in (["evidence"], ["memories"], ["tasks"], ["proposals"], ["handoffs", "propose"]) or route[-1] in {"claim", "contribute", "adopt", "feedback"}:
                        result = self.publish_once(db, actor, route, body)
                    else:
                        result = dispatch(store, db, actor, route, body, operation_id=self.headers.get("Idempotency-Key"))
                        if (discovery and route == ["handoffs", "drafts", "list"]
                                and not store.requires_intake(db, actor, "room:" + decision_room)):
                            result["discovery_enabled"] = True
                            result["change_scan_enabled"] = True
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
            store.read_evidence(db, actor, result["evidence_id"])
        case ["memories"] | ["handoffs", "propose"]:
            store.authorized_revision(db, actor, result["revision_id"])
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


def dispatch(store, db, actor, route, body, *, operation_id=None):
    match route:
        case ["identity"]:
            return {field: actor[field] for field in ("workspace", "principal", "role")}
        case ["rooms"]:
            return rooms.create(db, actor, body)
        case ["rooms", "list"]:
            return rooms.list_rooms(db, actor)
        case ["rooms", ref, "intake", "list"]:
            return intake.list_pending(db, actor, ref)
        case ["rooms", ref, "intake", batch, "read"]:
            return intake.read(db, actor, ref, batch)
        case ["rooms", ref, "candidates", candidate, "decide"]:
            return intake.decide(db, actor, ref, candidate, body)
        case ["rooms", ref, "members"]:
            return rooms.set_member(db, actor, ref, body.get("principal"), body.get("role"))
        case ["rooms", ref, "position" | "member-position" as target, "read"]:
            return positioning.view(db, actor, ref, member=target == "member-position")
        case ["rooms", ref, "position" | "member-position" as target, "propose"]:
            return positioning.edit(db, actor, ref, body, member=target == "member-position")
        case ["rooms", ref, "member-position", "update"]:
            return positioning.edit(db, actor, ref, body, member=True, direct=True)
        case ["rooms", ref, "position" | "member-position" as target, "decide"]:
            return positioning.decide(db, actor, ref, body, member=target == "member-position")
        case ["evidence"]:
            return store.evidence(db, actor, body)
        case ["evidence", ref, "read"]:
            return store.read_evidence(db, actor, ref)
        case ["evidence", ref, "restrict"]:
            return store.restrict_evidence(db, actor, ref)
        case ["memories", ref, "history"]:
            return store.history(db, actor, ref)
        case ["memories", "mine"]:
            limit = body.get("limit", 50)
            if type(limit) is not int or not 1 <= limit <= 100:
                raise Problem(422, "invalid_limit")
            return delivery.own_shared(db, actor, limit)
        case ["memories", ref, "readers"]:
            return delivery.readers(db, actor, ref)
        case ["memories", ref, "confirm"]:
            return store.manage_version(db, actor, ref, confirm=True)
        case ["memories", ref, "withdraw"]:
            return store.manage_version(db, actor, ref, confirm=False, operation=operation_id,
                                        reason=body.get("reason_code", "requested"))
        case ["evidence", ref, "withdraw"]:
            return store.withdraw(db, actor, ref, operation=operation_id, reason=body.get("reason_code", "requested"))
        case ["receipts", ref, "read"]:
            return receipts.sign(receipts.read(db, ref, actor=actor))
        case ["receipts", ref, "verify"]:
            return receipts.verify_against_current(body.get("receipt"), receipts.read(db, ref, actor=actor))
        case ["memories"]:
            return store.publish(db, actor, body, propose_shared=True)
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
        case ["states"]:
            return store.state_view(db, actor, body)
        case ["handoffs", "read"]:
            return handoff.read(store, db, actor, body)
        case ["handoffs", "propose"]:
            return handoff.propose(store, db, actor, body)
        case ["lessons", "capture"]:
            from .auto_lessons import capture

            return capture(store, db, actor, body)
        case ["handoffs", "check"]:
            from .decision_policy import check

            return check(db, actor, body)
        case ["handoffs", "capture"]:
            return decision_drafts.capture(store, db, actor, body)
        case ["handoffs", "drafts", "list"]:
            return decision_drafts.pending(store, db, actor, body)
        case ["handoffs", "drafts", ref, "confirm" | "dismiss" as action]:
            return decision_drafts.decide(store, db, actor, body, ref, action)
        case ["contexts", ref, "validate" | "refresh" as action]:
            return store.check(db, actor, ref, body, refresh=action == "refresh")
        case _:
            raise Problem(404, "not_found")


def main():
    cli = argparse.ArgumentParser(prog="python -m quotemem_team")
    cli.add_argument("--data-dir", type=Path, help="Private QuoteMem / HeavenBase workspace")
    commands = cli.add_subparsers(dest="command", required=True)
    from . import onboarding
    onboarding.register(commands)
    member = commands.add_parser("member", help="Issue or rotate a local member credential")
    member.add_argument("workspace")
    member.add_argument("principal")
    member.add_argument("--role", default="member")
    credential = commands.add_parser("credential", help="Issue or rotate a named host or human credential")
    credential.add_argument("workspace")
    credential.add_argument("principal")
    credential.add_argument("name")
    credential.add_argument("--kind", choices=("agent", "human"), required=True)
    join = commands.add_parser("join", help="Create member credentials and print one MCP configuration per member")
    join.add_argument("workspace")
    join.add_argument("--members", nargs="+", required=True, metavar="PRINCIPAL:ROLE")
    join.add_argument("--url", default="http://127.0.0.1:8770")
    dsh = commands.add_parser("dsh-bundle", help="Print this installation's DeepSeek Harness bundle directory")
    dsh.add_argument("--native", action="store_true", help="Print the native request-time integration")
    for name in ("room-create", "room-add", "room-remove", "room-list"):
        room_command = commands.add_parser(name)
        room_command.add_argument("workspace")
        room_command.add_argument("actor")
        if name != "room-list":
            room_command.add_argument("room_id")
        if name == "room-create":
            room_command.add_argument("--name")
            room_command.add_argument("--kind", choices=("project", "external"), default="project")
        if name in ("room-add", "room-remove"):
            room_command.add_argument("principal")
        if name == "room-add":
            room_command.add_argument("--role", choices=("member", "maintainer"), default="member")
    review = commands.add_parser("review-room-intake", help="Review or approve an intake using a human credential")
    review.add_argument("workspace")
    review.add_argument("room")
    review.add_argument("intake")
    review.add_argument("--url", default="http://127.0.0.1:8770")
    review.add_argument("--ca-file")
    drafts = commands.add_parser("review-handoffs", help="Review private decision drafts from a terminal")
    drafts.add_argument("workspace")
    drafts.add_argument("room")
    drafts.add_argument("--url", default="http://127.0.0.1:8770")
    drafts.add_argument("--ca-file")
    scan = drafts.add_mutually_exclusive_group()
    scan.add_argument("--discover", action="store_true",
                      help="Send up to 12 eligible Room imports and their preceding turns to the configured model")
    scan.add_argument("--changes", action="store_true",
                      help="Compare up to 5 imports with up to 5 earlier messages each using the configured model")
    revoke = commands.add_parser("revoke-member", help="Disable a principal's workspace credential")
    revoke.add_argument("workspace")
    revoke.add_argument("principal")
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
    import_quote.add_argument("--evidence-mode", choices=("quote", "reference", "attestation"), default="reference")
    sync = commands.add_parser("reconcile-quotes", help="Check imported quotes at one upstream")
    sync.add_argument("workspace")
    sync.add_argument("--url", default="http://127.0.0.1:8765")
    withdraw = commands.add_parser("enqueue-quote-withdrawal", help="Hide and queue an imported QuoteMem memory")
    withdraw.add_argument("evidence_id")
    withdraw.add_argument("--forget-entire-upstream-memory", action="store_true", required=True)
    worker = commands.add_parser("run-quote-withdrawals", help="Run pending QuoteMem withdrawal jobs")
    worker.add_argument("--url", default="http://127.0.0.1:8765")
    receipt = commands.add_parser("receipt", help="Inspect or verify withdrawal statements")
    receipt_actions = receipt.add_subparsers(dest="receipt_action", required=True)
    keys = receipt_actions.add_parser("keygen")
    keys.add_argument("--private-key", type=Path, required=True)
    keys.add_argument("--public-key", type=Path, required=True)
    show = receipt_actions.add_parser("show")
    show.add_argument("id")
    show.add_argument("--internal", action="store_true")
    verify_receipt = receipt_actions.add_parser("verify")
    verify_receipt.add_argument("file", type=Path)
    verify_receipt.add_argument("--public-key", type=Path, required=True)
    receipt_actions.add_parser("skip-upstream").add_argument("id")
    retry = receipt_actions.add_parser("retry-upstream")
    retry.add_argument("id")
    retry.add_argument("--expected-revision")
    compact = commands.add_parser("compact-events", help="Retain the newest workspace events")
    compact.add_argument("workspace")
    compact.add_argument("--keep", type=int, default=10000)
    index = commands.add_parser("memory-index", help="Inspect or rebuild workspace search postings")
    index.add_argument("workspace")
    index.add_argument("--rebuild", action="store_true")
    semantic_index = commands.add_parser("semantic-index", help="Index confirmed shared records in one Room using QuoteMem embeddings")
    semantic_index.add_argument("workspace")
    semantic_index.add_argument("room")
    semantic_index.add_argument("--workers", type=int, choices=range(1, 5), default=semantic.INDEX_WORKERS)
    semantic_index.add_argument("--follow", action="store_true",
                                help="Keep indexing newly confirmed revisions for this Room every five seconds")
    commands.add_parser("prune-contexts", help="Remove expired local context handles")
    migration = commands.add_parser("migrate-sqlite", help="Snapshot a legacy Team SQLite file into a new HeavenBase workspace")
    migration.add_argument("source", type=Path)
    migration.add_argument("destination", type=Path)
    serve = commands.add_parser("serve")
    serve.add_argument("--compat-workspace", metavar="WORKSPACE",
                       help="Enable QuoteMem-style /add and /search. user_id names an existing Team room.")
    serve.add_argument("--port", type=int, default=8770)
    serve.add_argument("--decision-room", metavar="ROOM",
                       help="Allow explicit semantic discovery over imports in this compatibility Room")
    args = cli.parse_args()
    if args.command in onboarding.COMMANDS:
        try:
            print(json.dumps(onboarding.run(args), ensure_ascii=False, indent=2))
        except Problem as error:
            cli.exit(1, error.code + "\n")
        except (OSError, ValueError, RuntimeError) as error:
            cli.exit(1, str(error) + "\n")
        return
    if args.command == "dsh-bundle":
        print(DSH_BUNDLE.with_name("dsh_native") if args.native else DSH_BUNDLE)
        return
    if args.command in ("review-room-intake", "review-handoffs"):
        from .human_review import review_handoffs, review_intake

        try:
            if args.command == "review-handoffs":
                review_handoffs(args)
            else:
                review_intake(args)
        except (OSError, Problem, ValueError) as error:
            cli.exit(1, f"{error.code if isinstance(error, Problem) else str(error)}\n")
        return
    os.umask(0o077)
    if args.command == "receipt" and args.receipt_action in {"keygen", "verify"}:
        try:
            if args.receipt_action == "keygen":
                receipts.keygen(args.private_key, args.public_key)
                return
            result = receipts.verify(json.loads(args.file.read_text(encoding="utf-8")), args.public_key.read_bytes())
        except (OSError, ValueError) as error:
            cli.exit(1, f"{error}\n")
        print(encode(result))
        cli.exit(0 if result["verified"] else 2 if result["reason"] == "pending" else 1)
    if args.command == "migrate-sqlite":
        from .legacy_import import migrate_legacy

        try:
            print(encode(migrate_legacy(args.source, args.destination)))
        except (OSError, RuntimeError, ValueError) as error:
            cli.exit(1, f"{error}\n")
        return
    if args.data_dir is None and not Path("team-authority").exists() and Path("team.sqlite3").exists():
        cli.error("Existing team.sqlite3 found. Run migrate-sqlite team.sqlite3 team-authority first.")
    store = Store(args.data_dir or Path("team-authority"))
    atexit.register(store.close)
    if args.command == "member":
        try:
            print(store.member(args.workspace, args.principal, args.role))
        except Problem as error:
            cli.exit(1, f"{error.code}\n")
    elif args.command == "credential":
        try:
            print(store.issue_credential(args.workspace, args.principal, args.kind, args.name))
        except Problem as error:
            cli.exit(1, f"{error.code}\n")
    elif args.command == "revoke-member":
        print(encode({"revoked": store.revoke_member(args.workspace, args.principal)}))
    elif args.command == "join":
        try:
            WorkspaceClient(args.url, args.workspace, "")
            entries = store.join(args.workspace, args.members)
        except ValueError:
            cli.exit(1, "invalid_workspace_endpoint\n")
        except Problem as error:
            cli.exit(1, f"{error.code}\n")
        for principal, role, token in entries:
            env = {"TEAM_URL": args.url, "TEAM_WORKSPACE": args.workspace, "TEAM_TOKEN": token}
            config = {"serverName": "quotemem-team", "transport": "stdio", "command": "quotemem-team-mcp",
                      "failOnStartupError": True, "env": env}
            print(encode({"principal": principal, "role": role, "token": token, "mcp_config": config,
                          "dsh_bundle": str(DSH_BUNDLE)}))
    elif args.command in ("room-create", "room-add", "room-remove", "room-list"):
        try:
            with store.transaction(write=args.command != "room-list") as db:
                actor = store.local_actor(db, args.workspace, args.actor)
                if args.command == "room-create":
                    result = rooms.create(db, actor, {"room_id": args.room_id, "name": args.name or args.room_id,
                                                       "kind": args.kind})
                elif args.command == "room-list":
                    result = rooms.list_rooms(db, actor)
                else:
                    result = rooms.set_member(db, actor, args.room_id, args.principal,
                                              args.role if args.command == "room-add" else "remove")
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
                result = store.evidence(db, actor, {**quote, "scope": args.scope, "evidence_mode": args.evidence_mode})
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
    elif args.command == "receipt":
        try:
            with store.transaction(write=args.receipt_action in {"skip-upstream", "retry-upstream"}) as db:
                if args.receipt_action == "skip-upstream":
                    result = receipts.skip_upstream(db, args.id)
                elif args.receipt_action == "retry-upstream":
                    result = receipts.retry_upstream(db, args.id, args.expected_revision)
                else:
                    result = receipts.read(db, args.id, internal=args.internal)
                    if not args.internal:
                        result = receipts.sign(result)
            print(encode(result))
        except Problem as error:
            cli.exit(1, f"{error.code}\n")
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
    elif args.command == "memory-index":
        with store.transaction(write=args.rebuild) as db:
            if args.rebuild:
                memory_index.rebuild_projection(db, args.workspace)
            print(encode(memory_index.coverage(db, args.workspace)))
    elif args.command == "semantic-index":
        from quotemem.providers.adapters import ProviderError

        try:
            with semantic.open_embedder() as embed:
                if embed is None:
                    cli.exit(1, "Set TEAM_SEMANTIC_EMBED_KEY before indexing a Room.\n")
                if args.follow:
                    for result in semantic.follow_room(store, args.workspace, args.room, embed, workers=args.workers):
                        print(encode(result), flush=True)
                else:
                    print(encode(semantic.index_room(store, args.workspace, args.room, embed, workers=args.workers)))
        except KeyboardInterrupt:
            return
        except (ProviderError, Problem, ValueError) as error:
            cli.exit(1, f"{error.code if isinstance(error, Problem) else 'semantic_index_unavailable'}\n")
    elif args.command == "reconcile-quotes":
        result = reconcile(store, args.url, args.workspace)
        print(encode(result))
        if result["unavailable"]:
            cli.exit(1)
    else:
        from .sharing_model import SharingModel
        from .decision_semantics import DecisionModel

        try:
            classifier = SharingModel.from_environment()
            model = DecisionModel.from_environment() if args.decision_room is not None else None
            with semantic.open_embedder() as embed, ThreadingHTTPServer(
                ("127.0.0.1", args.port), handler(store, classifier=classifier, embed=embed,
                                                  decision_model=model, decision_room=args.decision_room,
                                                  compat_workspace=args.compat_workspace),
            ) as server:
                try:
                    server.serve_forever()
                except KeyboardInterrupt:
                    pass
        except ValueError as error:
            cli.error(str(error))


if __name__ == "__main__":
    main()
