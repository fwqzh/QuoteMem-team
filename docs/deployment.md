# Self-host a shared workspace

Run one QuoteMem-team service on the machine that owns the database. A reverse
proxy on the same machine handles TLS. Clients use the same HTTPS address, with
separate workspace credentials for each agent.

## Start the backend and proxy

Create a dedicated service account and a private state directory writable by
that account. Run the following database commands as that account. Replace
`$TEAM_DB` with an absolute path in its state directory.

```sh
quotemem-team --db "$TEAM_DB" member review alice
quotemem-team --db "$TEAM_DB" member review bob
quotemem-team --db "$TEAM_DB" serve --port 8770
```

Store each printed credential in the corresponding host's secret configuration.
Use a supervisor to restart the backend and proxy after a reboot. The backend
listens at `127.0.0.1:8770`. On the same machine, point your DNS name to Caddy,
allow its HTTPS and certificate provisioning traffic, and start it with the
[sample Caddyfile](../deploy/Caddyfile).

```sh
TEAM_SITE=memory.example.com caddy run --config /path/to/Caddyfile --adapter caddyfile
curl --fail https://memory.example.com/health
```

`TEAM_PORT` selects the proxy's loopback backend when using a different
`serve --port`. For an internal hostname, add `tls internal` inside the site
block and provision the CA root certificate to clients through a trusted
channel. Use `TEAM_CA_FILE=/path/to/root.crt` for the Python bridge and
`NODE_EXTRA_CA_CERTS=/path/to/root.crt` before starting Pi.
Certificate and hostname verification apply to every HTTPS connection.
[Caddy automatic HTTPS](https://caddyserver.com/docs/automatic-https) ·
[Node.js CA configuration](https://nodejs.org/api/cli.html#node_extra_ca_certsfile)

## Connect an agent

Configure a stdio MCP server in the host with command `quotemem-team-mcp`.
Set `TEAM_URL=https://memory.example.com`, `TEAM_WORKSPACE=review`, and
`TEAM_TOKEN` to that agent's workspace credential. The Pi extension reads the
same workspace settings along with `TEAM_CONTEXT_QUERY`.

The local operator can rotate a credential by reissuing it for the same
principal with `member`. Use the following command to disable one principal.

```sh
quotemem-team --db "$TEAM_DB" revoke-member review alice
```

The next request with the disabled token returns HTTP 401. Previously delivered
context remains in the receiving process until it discards it. Issuing a new
credential under the same principal grants access to that principal's existing
private state. Use a new principal name for a different agent.
Pass the intended `--role` when reissuing a nondefault role. Clients rebuild
their context if the role associated with a handle changes.

To add a device without interrupting existing clients, issue a labeled
credential for the same principal. Save both the token and its public
credential ID in the operator's secret records.

```sh
quotemem-team --db "$TEAM_DB" issue-credential review alice macbook-pi
quotemem-team --db "$TEAM_DB" revoke-credential review CREDENTIAL_ID
```

The issued token is returned once. `revoke-credential` disables only the
selected device. The `member` and `revoke-member` commands rotate or revoke
all devices for that principal. Workspace admins can also use
`POST /credentials` with `principal` and `label` and
`POST /credentials/revoke` with `credential_id`.

## Manage room membership

The first principal in a new workspace maintains the default `team` room.
Clients can list their rooms using `POST /rooms/list` or `room_list` over MCP.
An operator can look up the room ID for its maintainer and grant access.

```sh
quotemem-team --db "$TEAM_DB" room-list review alice
quotemem-team --db "$TEAM_DB" room-member review alice TEAM_ROOM_ID bob member
quotemem-team --db "$TEAM_DB" room-create review alice partner --kind external
quotemem-team --db "$TEAM_DB" room-member review alice ROOM_ID bob member
quotemem-team --db "$TEAM_DB" room-member review alice ROOM_ID bob remove
```

The argument immediately after the workspace identifies the acting maintainer. Use
`maintainer` instead of `member` to delegate room management.

## Back up and verify

Use the SQLite online backup API or stop the workspace service and maintenance
workers before copying the database. Back up the managed QuoteMem instance
separately. Preserve access controls on both backups. Review current revocations
and withdrawals before serving traffic from restored state.

Set `CADDY_BIN=/path/to/caddy` and run
`python3 -m unittest discover -s tests -p test_caddy_live.py -v`.
The test starts Caddy with temporary certificate and data directories, checks
certificate trust, and runs an MCP subprocess alongside a separate writer.
