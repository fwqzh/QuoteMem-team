#!/usr/bin/env bash
set -euo pipefail

if [[ -z ${TEAM_URL:-} ]]; then
    read -r -p 'Workspace URL [http://127.0.0.1:8770] ' TEAM_URL
    TEAM_URL=${TEAM_URL:-http://127.0.0.1:8770}
fi
if [[ -z ${TEAM_WORKSPACE:-} ]]; then
    read -r -p 'Workspace name ' TEAM_WORKSPACE
fi
if [[ -z ${TEAM_TOKEN:-} ]]; then
    read -r -s -p 'Device credential ' TEAM_TOKEN
    printf '\n' >&2
fi
if [[ -z "$TEAM_WORKSPACE" || -z "$TEAM_TOKEN" ]]; then
    printf '%s\n' 'A workspace and device credential are required.' >&2
    exit 1
fi

export TEAM_URL TEAM_WORKSPACE TEAM_TOKEN
extension_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
exec "${PI_BIN:-pi}" -e "$extension_dir/extension.mjs" "$@"
