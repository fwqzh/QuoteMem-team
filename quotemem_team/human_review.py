"""Interactive Room approval over the human's separate credential."""

import getpass
import json
import re
import sys
from urllib.error import HTTPError

from .client import WorkspaceClient
from .rooms import room_id
from .store import encode


def review_intake(args):
    if not sys.stdin.isatty():
        raise ValueError("Human review requires an interactive terminal")
    room = room_id(args.room)
    if not re.fullmatch(r"[0-9a-f]{32}", args.intake):
        raise ValueError("Invalid intake ID")
    token = getpass.getpass("Team human credential: ")
    client = WorkspaceClient(args.url, args.workspace, token, args.ca_file)
    path = f"rooms/{room}/intake/{args.intake}/read"
    view = client.post(path, {})
    pending = [row for row in view["candidates"] if row["state"] == "pending"]
    print(encode({"room_id": room, "intake_id": args.intake, "pending": pending}))
    for row in pending:
        decision = input(f"{row['id']} [once/always/dismiss/skip]: ").strip().lower()
        if decision not in {"once", "always", "dismiss"}:
            continue
        body = {"choice": decision}
        if decision != "dismiss":
            excerpt = input("Shorter exact excerpt, or Enter to keep the displayed draft: ").strip()
            if excerpt:
                body["excerpt"] = excerpt
            support = input("Replacement evidence ID, or Enter to use the displayed evidence: ").strip()
            if support:
                body["support_id"] = support
        try:
            updated = client.post(f"rooms/{room}/candidates/{row['id']}/decide", body)
            print(encode(next(candidate for candidate in updated["candidates"] if candidate["id"] == row["id"])))
        except HTTPError as error:
            with error:
                print(encode({"candidate_id": row["id"], **json.load(error)}), file=sys.stderr)
