# Self-host a shared workspace

Run one QuoteMem-team service on the machine that owns the database. A reverse
proxy on the same machine handles TLS. Clients use the same HTTPS address, with
separate workspace credentials for each agent.

## Start the backend and proxy

Create a dedicated service account and a private state directory writable by
that account. Run the following database commands as that account. Replace
`$TEAM_DATA_DIR` with an absolute path to its private HeavenBase workspace.

```sh
quotemem-team --data-dir "$TEAM_DATA_DIR" member review alice
quotemem-team --data-dir "$TEAM_DATA_DIR" member review bob
quotemem-team --data-dir "$TEAM_DATA_DIR" serve --port 8770
```

For an existing Team installation, stop writers on the legacy database and
run `quotemem-team migrate-sqlite OLD_SQLITE_FILE "$TEAM_DATA_DIR"` first. The
destination must be a new path. The migration takes a read-only snapshot
(including committed WAL transactions), checks its schema and foreign keys,
and publishes the workspace only after those checks pass. Keep the source as
an offline backup. It is not read or written by the new service.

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
quotemem-team --data-dir "$TEAM_DATA_DIR" revoke-member review alice
```

The next request with the disabled token returns HTTP 401. Previously delivered
context remains in the receiving process until it discards it. Issuing a new
credential under the same principal grants access to that principal's existing
private state. Use a new principal name for a different agent.
Pass the intended `--role` when reissuing a nondefault role. Clients rebuild
their context if the role associated with a handle changes.

## Enable hybrid recall for a Room

Set `TEAM_SEMANTIC_EMBED_KEY` in the service and indexer environments. The
default Model Studio endpoint uses the `document` and `query` modes of
`qwen3.7-text-embedding`. A custom `TEAM_SEMANTIC_EMBED_URL` uses QuoteMem's
OpenAI-compatible Model Studio adapter. Run the indexer for each Room
after upgrading and as new versions are confirmed.

```sh
quotemem-team --data-dir "$TEAM_DATA_DIR" semantic-index review team
```

The indexer sends confirmed assertions in that Room's member audience to the
configured embedding endpoint. It excludes private and maintainer-only
assertions. Shared-only queries that name the indexed Room also go to that
endpoint. Team keeps vectors in HeavenBase and applies current Room membership,
evidence, and dependency checks before selecting a record. Keyword recall
remains available when the embedding endpoint is unavailable.

Hybrid recall in a Room can follow explicit dependencies from its ranked hits
to their original supporting revisions. The first two direct results keep
priority. The selector examines up to eight hits and adds at most two
direct supports per hit and four in total, under the same item and byte
budgets. Each added revision passes the usual Room, current-head, evidence,
and dependency checks and is recorded as delivered. Refresh rechecks both
the results and their supporting material after an authority change.

The default endpoint can still query an existing compatible index before
reindexing. Run indexing during a quiet period on upgrades. The service
uses the new vectors as batches are committed, and memory without a vector
in that embedding space can still match keywords. Previously issued contexts
compare only against vectors in their original space. Build a fresh context
to use the new profile immediately.

The indexer sends two embedding requests at a time and reduces concurrency
after throttling. Use `--workers 1` for a shared key with a low quota. Run
the same command again after a provider failure to continue from committed
batches.

## Back up and verify

Use the SQLite online backup API or stop the workspace service and maintenance
workers before copying the database. Back up the managed QuoteMem instance
separately. Preserve access controls on both backups. Review current revocations
and withdrawals before serving traffic from restored state.

Set `CADDY_BIN=/path/to/caddy` and run
`python3 -m unittest discover -s tests -p test_caddy_live.py -v`.
The test starts Caddy with temporary certificate and data directories, checks
certificate trust, and runs an MCP subprocess alongside a separate writer.
