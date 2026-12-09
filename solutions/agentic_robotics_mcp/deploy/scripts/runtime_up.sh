#!/usr/bin/env bash
set -eo pipefail
bridge_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)"
# Use the Python environment and ROS overlay already activated in this terminal.
export PYTHONDONTWRITEBYTECODE=1
cd "$bridge_root"
mkdir -p "$bridge_root/.runtime"
export ROS_LOG_DIR="$bridge_root/.runtime/log"
exec python -m deploy.runtime "$@"
