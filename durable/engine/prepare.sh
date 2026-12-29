#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
exec uv run --offline --no-project --python '>=3.12' prepare.py "$@"
