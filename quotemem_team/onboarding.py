"""Local operator commands. The network API cannot issue invitations or stop a host."""
from contextlib import closing
from http.server import ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import secrets
import socket
import ssl
import subprocess
import sys
import time
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, HTTPSHandler, ProxyHandler, Request, build_opener

from . import invitations, lan, rooms
from .store import Problem, Store

COMMANDS = ("host", "invite", "revoke-invite", "host-stop")
GUIDE = "https://github.com/fwqzh/QuoteMem-team/blob/main/docs/onboarding.md"


def register(commands):
    for name in COMMANDS:
        cmd = commands.add_parser(name)
        cmd.add_argument("workspace")
        if name == "host":
            cmd.add_argument("--port", type=int)
            cmd.add_argument("--lan", type=lan.address, help="Private IPv4 address or auto (default route)")
        if name == "revoke-invite":
            cmd.add_argument("id")
        if name in ("host", "invite"):
            cmd.add_argument("--url", help="Existing HTTPS origin forwarding to this server")
            cmd.add_argument("--room", help="Default: the host's original Room")
            cmd.add_argument("--uses", type=int, default=1, help="Default 1, 0 for no cap")
            cmd.add_argument("--hours", type=int, default=24, help="Default 24, 0 for no expiry")


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def probe(url, invite_id, cert=None):
    try:
        tls = HTTPSHandler(context=ssl.create_default_context(cafile=cert)) if cert else HTTPSHandler()
        with build_opener(ProxyHandler({}), NoRedirect(), tls).open(
                Request(url, headers={"Accept": "application/json"}), timeout=5) as response:
            result = json.loads(response.read(4096))
            return (isinstance(result, dict) and result.get("id") == invite_id
                    and result.get("protocol") == "quotemem-team/1" and result.get("available") is True)
    except (OSError, ValueError):
        return False


def public_origin(value):
    url = urlsplit(value)
    if (url.scheme != "https" or not url.hostname or url.username is not None
            or url.path not in ("", "/") or url.port == 0
            or not re.fullmatch(r"https://[a-zA-Z0-9._:\[\]-]+/?", value)):
        raise ValueError("--url must be an HTTPS origin without a path, query or credentials")
    return value.rstrip("/").lower().removesuffix(":443")


def initialize(store, workspace, room, create):
    with store.transaction(write=True) as db:
        if not db.execute("SELECT 1 FROM members WHERE workspace=?", (workspace,)).fetchone() and create:
            db.execute("INSERT INTO members VALUES (?,'operator',?,'admin')", (workspace, secrets.token_hex(32)))
            rooms.enroll_team(db, workspace, "operator")
        actor = store.local_actor(db, workspace, "operator")
        if create and not db.execute("SELECT 1 FROM rooms WHERE workspace=? AND id=?",
                                     (workspace, room)).fetchone():
            rooms.create(db, actor, {"room_id": room})


def revoke(store, workspace, ref):
    with store.transaction(write=True) as db:
        if not db.execute("UPDATE team_invites SET revoked=1 WHERE workspace=? AND id=?",
                          (workspace, ref)).rowcount:
            raise Problem(404, "invalid_invite")


def start(root, port):
    nonce = secrets.token_hex(16)
    marker = root / "running"
    # Child publishes the marker only after it owns the listening socket.
    with (root / "service.log").open("ab") as log:
        process = subprocess.Popen(
            [sys.executable, "-B", "-m", "quotemem_team.onboarding", str(root), str(port), nonce],
            cwd=root, env={**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1])},
            stdout=log, stderr=log, stdin=subprocess.DEVNULL, start_new_session=True)
    for _ in range(200):
        if process.poll() is not None:
            raise RuntimeError(f"Could not start host on {port}. Check {root / 'service.log'}")
        if marker.exists() and marker.read_text() == nonce:
            return
        time.sleep(.05)
    process.terminate()
    process.wait(timeout=5)
    raise RuntimeError("Host startup timed out")


def serve(root, port, nonce):
    from .__main__ import handler
    marker = root / "running"
    ip = json.loads((root / "host.json").read_text()).get("lan")
    with closing(Store(root / "authority")) as store:
        base = handler(store)
        with ThreadingHTTPServer((ip or "127.0.0.1", port), lan.wrap(base, root) if ip else base) as http:
            http.timeout = .25
            http.daemon_threads = False
            ready = root / nonce
            ready.write_text(nonce)
            ready.replace(marker)
            while True:
                try:
                    if marker.read_text() != nonce:
                        break
                except FileNotFoundError:
                    break
                http.handle_request()
    (root / ("stopped-" + nonce)).touch()


def stop(root):
    marker = root / "running"
    if marker.exists():
        nonce = marker.read_text()
        if not invitations.ID.fullmatch(nonce):
            raise ValueError("Invalid host state")
        marker.unlink()
        ack = root / ("stopped-" + nonce)
        for _ in range(60):
            if ack.exists():
                ack.unlink()
                return {"status": "stopped"}
            time.sleep(.05)
        return {"status": "no_stop_acknowledgement"}
    return {"status": "not_running"}


def run(args):
    if os.name != "posix":
        raise ValueError("Managed host currently requires macOS or Linux")
    import fcntl

    if not invitations.NAME.fullmatch(args.workspace):
        raise ValueError("Invalid workspace name")
    root = (args.data_dir or Path.home() / ".quotemem-team" / "hosts" / args.workspace).absolute()
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    if root.is_symlink() or root.stat().st_uid != os.getuid() or root.stat().st_mode & 0o077:
        raise ValueError("Use a private host directory (mode 0700)")
    with (root / "operator.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        return manage(root, args)


def manage(root, args):
    config = root / "host.json"
    setup = args.command == "host"
    if config.exists():
        saved = json.loads(config.read_text())
        if saved["workspace"] != args.workspace:
            raise ValueError("Different workspace already configured here")
    elif not setup:
        raise ValueError("Run host first")
    else:
        saved = {"workspace": args.workspace, "port": 8770 if args.port is None else args.port,
                 "lan": args.lan, "room": args.room or "team"}
    if args.command == "host-stop":
        return stop(root)
    if args.command == "revoke-invite":
        with closing(Store(root / "authority")) as store:
            revoke(store, args.workspace, args.id)
        return {"revoked": args.id}
    port = saved["port"]
    if not 1 <= port <= 65535:
        raise ValueError("Invalid TCP port")
    if setup and args.port is not None and args.port != port:
        raise ValueError(f"Use the original host port ({port}) or another host directory")
    ip = saved.get("lan")
    if setup and args.lan and args.lan != ip:
        raise ValueError("Use a new host directory to switch interfaces")
    if ip and args.url:
        raise ValueError("Choose either --lan or --url")
    local = f"https://{ip}:{port}" if ip else f"http://127.0.0.1:{port}"
    origin = public_origin(args.url) if args.url else saved.get("url", local)
    room = rooms.room_id(args.room if args.room is not None else saved.get("room", "team"))
    if not config.exists():
        with socket.socket() as listener:
            listener.bind((ip or "127.0.0.1", port))
    cert = root / "lan.pem" if ip else None
    suffix = "." + lan.prepare(root, ip) if ip else ""
    with closing(Store(root / "authority")) as store:
        initialize(store, args.workspace, room, setup)
        with store.transaction(write=True) as db:
            actor = store.local_actor(db, args.workspace, "operator")
            info = invitations.issue(db, actor, room, uses=args.uses, hours=args.hours)
    path = f"/join/{args.workspace}/{info['id']}"
    try:
        if not config.exists():
            config.write_text(json.dumps(saved))
        if not probe(local + path, info["id"], cert):
            if not setup:
                raise ValueError("Host offline. Run host to restart it")
            start(root, port)
            if not probe(local + path, info["id"], cert):
                raise ValueError("Local host verification failed")
        if origin != local and not probe(origin + path, info["id"]):
            raise ValueError(f"HTTPS verification failed. Host running at {local}. Check proxy and retry with --url")
    except BaseException:
        with closing(Store(root / "authority")) as store:
            revoke(store, args.workspace, info["id"])
        raise
    if args.url:
        saved["url"] = origin
        config.write_text(json.dumps(saved))
    link = origin + path + "#" + info.pop("secret") + suffix
    prompt = (f"按 {GUIDE} 的客户端步骤，在独立 DSH 环境加入这个团队，检查连接并告诉我启动方式。"
              f"请通过标准输入传完整链接，保留 # 后的内容，不要复述链接。\n{link}")
    return {"status": "running", "workspace": args.workspace, "room": room, "directory": str(root),
            "reachability": "lan_https" if ip else "local_only" if origin == local else "https_checked_from_host",
            "invite": info, "url": link, "prompt": prompt}


if __name__ == "__main__":
    serve(Path(sys.argv[1]), int(sys.argv[2]), sys.argv[3])
