#!/usr/bin/env bash
dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
python=python3
[ -x "$dir/.venv/bin/python" ] && python="$dir/.venv/bin/python"
exec "$python" "$dir/server.py" "$@"
