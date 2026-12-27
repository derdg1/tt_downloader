#!/usr/bin/env bash
# Videos mit oMLX analysieren:  ./analyze.sh nutzer@nuc:/mnt/ssd/videos
dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
python=python3
[ -x "$dir/.venv/bin/python" ] && python="$dir/.venv/bin/python"
# Der Mac soll währenddessen nicht einschlafen
if command -v caffeinate >/dev/null; then
  exec caffeinate -i "$python" "$dir/analyze.py" "$@"
fi
exec "$python" "$dir/analyze.py" "$@"
