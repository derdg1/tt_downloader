#!/usr/bin/env bash
# Einrichtung ohne Rückfragen:  ./setup.sh [--ki] [VIDEOORDNER]
#   --ki   richtet auf dem Mac zusätzlich die Videoanalyse mit oMLX ein (ffmpeg, Whisper)
set -euo pipefail
start_dir="$PWD"
cd "$(dirname "${BASH_SOURCE[0]}")"

ki=false
folder=""
for arg in "$@"; do
  case "$arg" in
    --ki) ki=true ;;
    -*) echo "Unbekannte Option: $arg" >&2; exit 1 ;;
    *) folder="$arg" ;;
  esac
done

if ! python3 -c 'import sys; sys.exit(sys.version_info < (3, 8))' 2>/dev/null; then
  echo "Fehler: Python 3.8 oder neuer wird benötigt (https://www.python.org)." >&2
  exit 1
fi

dir=""
if [ -n "$folder" ]; then
  if ! dir="$(cd "$start_dir" && cd -- "$folder" 2>/dev/null && pwd)"; then
    echo "Fehler: Ordner nicht gefunden: $folder" >&2
    exit 1
  fi
elif [ ! -f config.json ]; then
  mkdir -p videos
  dir="$PWD/videos"
fi

if [ -n "$dir" ]; then
  python3 - "$dir" <<'PY'
import json, sys
try:
    with open("config.json", encoding="utf-8") as f:
        config = json.load(f)
except FileNotFoundError:
    config = {}
config["video_dir"] = sys.argv[1]
with open("config.json", "w", encoding="utf-8") as f:
    json.dump(config, f, indent=2, ensure_ascii=False)
PY
fi
chmod +x start.sh analyze.sh

if $ki; then
  if ! command -v ffmpeg >/dev/null; then
    if command -v brew >/dev/null; then
      brew install ffmpeg
    else
      echo "Fehler: ffmpeg fehlt. Installieren mit: brew install ffmpeg (Mac) oder sudo apt install ffmpeg" >&2
      exit 1
    fi
  fi

  echo "Richte Spracherkennung ein ..."
  if ! { python3 -m venv .venv && .venv/bin/pip install -q faster-whisper &&
         .venv/bin/python -c 'import analyzer, faster_whisper
faster_whisper.download_model(analyzer.WHISPER_MODEL)'; }; then
    echo "Hinweis: Spracherkennung nicht eingerichtet. Die Analyse nutzt dann nur die Bilder." >&2
  fi

  python3 - <<'PY'
import json, analyzer
with open("config.json", encoding="utf-8") as f:
    config = json.load(f)
try:
    llm = analyzer.LLM(config.get("llm_url"), config.get("model"), config.get("api_key"))
    print("oMLX gefunden, Modell für die Analyse:", llm.pick_model())
except analyzer.AnalysisError as error:
    print("Hinweis:", error)
PY
fi

echo "Fertig. Videoordner:"
python3 -c 'import json; print("  " + json.load(open("config.json", encoding="utf-8"))["video_dir"])'
echo "Starten:            ./start.sh"
echo "Auch fürs Handy:    ./start.sh --lan"
if $ki; then
  echo "Videos analysieren: ./analyze.sh ADRESSE   (die, unter der du Clipfeed öffnest)"
else
  echo "KI-Analyse (Mac):   ./setup.sh --ki"
fi
