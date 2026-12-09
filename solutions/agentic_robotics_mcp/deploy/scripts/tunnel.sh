#!/usr/bin/env bash
set -euo pipefail
if [[ $# -lt 1 || $# -gt 3 || "$1" == -* ]]; then
    echo "Usage: $0 user@ventuno [local-port [remote-port]]" >&2
    exit 2
fi
exec ssh -N -T -o ExitOnForwardFailure=yes -o ServerAliveInterval=5 -o ServerAliveCountMax=2 \
    -L "127.0.0.1:${2:-8000}:127.0.0.1:${3:-8000}" "$1"
