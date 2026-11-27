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
    if [[ -t 0 ]]; then
        terminal_state=$(stty -g)
        trap 'stty "$terminal_state"' EXIT
        trap 'exit 129' HUP
        trap 'exit 130' INT
        trap 'exit 143' TERM
        # Turn echo off before the prompt is visible, including on Bash 3.2.
        stty -echo
    fi
    read -r -p 'Device credential ' TEAM_TOKEN
    if [[ -t 0 ]]; then
        stty "$terminal_state"
        trap - EXIT HUP INT TERM
    fi
    printf '\n' >&2
fi
if [[ -z "$TEAM_WORKSPACE" || -z "$TEAM_TOKEN" ]]; then
    printf '%s\n' 'A workspace and device credential are required.' >&2
    exit 1
fi

export TEAM_URL TEAM_WORKSPACE TEAM_TOKEN
extension_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
exec "${PI_BIN:-pi}" -e "$extension_dir/extension.mjs" "$@"
