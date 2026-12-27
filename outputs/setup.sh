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
import json, pathlib, sys, analyzer
try:
    config = analyzer.read_config(pathlib.Path("config.json"))
except analyzer.SetupError as error:
    sys.exit("Fehler: %s" % error)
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
  # av<19: faster-whisper 1.2.1 kommt mit PyAV 19 nicht zurecht (SYSTRAN/faster-whisper#1589)
  if ! { python3 -m venv .venv && .venv/bin/pip install -q faster-whisper "av<19" &&
         .venv/bin/python -c 'import analyzer, faster_whisper
faster_whisper.download_model(analyzer.WHISPER_MODEL)'; }; then
    echo "Hinweis: Spracherkennung nicht eingerichtet. Die Analyse nutzt dann nur die Bilder." >&2
  fi

  python3 - <<'PY'
import pathlib, analyzer
try:
    config = analyzer.read_config(pathlib.Path("config.json"))
    llm = analyzer.LLM(config.get("llm_url"), config.get("model"), config.get("api_key"))
    print("oMLX gefunden, Modell für die Analyse:", llm.pick_model())
except analyzer.AnalysisError as error:
    print("Hinweis:", error)
PY
fi

echo "Fertig."
echo "Starten:            ./start.sh"
echo "Auch fürs Handy:    ./start.sh --lan"
if $ki; then
  echo "Videos analysieren: ./analyze.sh ADRESSE   (die, unter der du Clipfeed öffnest)"
else
  echo "KI-Analyse (Mac):   ./setup.sh --ki"
fi
