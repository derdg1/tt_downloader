# Clipfeed

Vertikaler Video-Feed für Videos aus einem lokalen Ordner. Läuft im Browser am PC und am Handy.
Braucht nur Python ab 3.8, keine weiteren Pakete und keine Internetverbindung.

## Start

```bash
./setup.sh /pfad/zu/deinen/videos   # ohne Angabe wird der Ordner ./videos angelegt
./start.sh                          # danach http://localhost:8080 öffnen
```

Unter Windows ohne Bash: `python server.py --dir "C:\Pfad\zu\Videos"`

**Am Handy:** mit `./start.sh --lan` starten und die angezeigte Adresse im selben WLAN öffnen.
Es gibt kein Passwort: Jeder im selben Netz kann die Videos dann ansehen.

Optionen: `--dir ORDNER`, `--port 9000`, `--lan`

## Bedienung

| Aktion | Touch / Maus | Tastatur |
|---|---|---|
| Nächstes / voriges Video | wischen, scrollen | ↓ / ↑ |
| Pause | tippen | Leertaste |
| Like | doppelt tippen oder Herz | L |
| Doppeltes Tempo | gedrückt halten | |
| Spulen | Leiste unten | ← / → |
| Ton, automatisch weiter | Knöpfe rechts | M, A |

Die Lupe öffnet die Übersicht mit Suche und Ordnerfilter. Ein Tipp auf den Autor zeigt dessen Ordner.

## Gut zu wissen

- Unterordner werden mit eingelesen; der Ordnername erscheint als Autor. Liegt neben dem Video eine
  `.info.json` von yt-dlp, werden Titel und Autor daraus übernommen.
- Formate: MP4, M4V, MOV, WebM, MKV, OGV. Ob ein Video läuft, hängt vom Codec und Browser ab;
  H.264 in MP4 läuft überall.
- Likes stehen in `likes.json`. Die Videodateien werden nie verändert.

Tests: `python3 -m unittest discover tests`
