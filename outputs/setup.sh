#!/usr/bin/env bash
# Einrichtung ohne Rückfragen:  ./setup.sh [VIDEOORDNER]
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"
start_dir="$OLDPWD"

if ! python3 -c 'import sys; sys.exit(sys.version_info < (3, 8))' 2>/dev/null; then
  echo "Fehler: Python 3.8 oder neuer wird benötigt (https://www.python.org)." >&2
  exit 1
fi

if [ $# -gt 0 ]; then
  if ! dir="$(cd "$start_dir" && cd -- "$1" 2>/dev/null && pwd)"; then
    echo "Fehler: Ordner nicht gefunden: $1" >&2
    exit 1
  fi
elif [ -f config.json ]; then
  dir=""
else
  mkdir -p videos
  dir="$PWD/videos"
fi

if [ -n "$dir" ]; then
  python3 -c 'import json, sys
with open("config.json", "w", encoding="utf-8") as f:
    json.dump({"video_dir": sys.argv[1]}, f, indent=2)' "$dir"
fi
chmod +x start.sh

echo "Fertig. Videoordner:"
python3 -c 'import json; print("  " + json.load(open("config.json", encoding="utf-8"))["video_dir"])'
echo "Starten:            ./start.sh"
echo "Auch fürs Handy:    ./start.sh --lan"
