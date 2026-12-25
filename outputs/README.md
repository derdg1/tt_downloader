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

Optionen: `--dir ORDNER`, `--port 9000`, `--lan`, `--model NAME`, `--llm-url ADRESSE`

## Bedienung

| Aktion | Touch / Maus | Tastatur |
|---|---|---|
| Nächstes / voriges Video | wischen, scrollen | ↓ / ↑ |
| Pause | tippen | Leertaste |
| Like | doppelt tippen oder Herz | L |
| Doppeltes Tempo | gedrückt halten | |
| Spulen | Leiste unten | ← / → |
| Zusammenfassung | Knopf „Inhalt“ | I |
| Ton, automatisch weiter | Knöpfe rechts | M, A |

Die Lupe öffnet die Übersicht mit Suche und Ordnerfilter. Ein Tipp auf den Autor zeigt dessen Ordner.

## Videos mit lokaler KI zusammenfassen

Voraussetzung ist [oMLX](https://github.com/jundot/omlx) auf einem Mac mit Apple-Chip, gestartet und
mit einem geladenen Modell, das **Bilder versteht** (z. B. aus den Reihen Qwen-VL, Qwen3.5 oder Gemma 3).

```bash
./setup.sh --ki            # einmalig: ffmpeg, Spracherkennung (rund 0,5 GB), Prüfung von oMLX
./start.sh
```

Der Knopf „Inhalt“ zeigt Zusammenfassung, Schlagwörter und den gesprochenen Text eines Videos.
„Alle analysieren“ in der Übersicht (Lupe) arbeitet alle noch offenen Videos nacheinander ab.
Danach findet die Suche Videos auch nach ihrem Inhalt.

So läuft die Analyse: ffmpeg entnimmt sechs Standbilder, Whisper schreibt Gesprochenes mit, und das
Modell in oMLX fasst beides zusammen. Internet braucht nur die Einrichtung; die Videos verlassen den
Rechner nicht.

Einstellungen in `config.json`, alle optional:

```json
{
  "video_dir": "/pfad/zu/videos",
  "model": "Name des Modells in oMLX",
  "api_key": "nur falls in oMLX eingestellt",
  "llm_url": "http://127.0.0.1:8000/v1"
}
```

- **Modellwahl:** Ohne `model` nimmt Clipfeed das erste Modell, dessen Name auf Bildverständnis
  hindeutet. Trage bei `model` kein reines Textmodell ein: Es könnte Inhalte erfinden.
- **Grenzen:** Das Modell sieht nur sechs Bilder und höchstens die ersten 6000 Zeichen des Gesprochenen.
  Bei langen Videos fehlt daher Inhalt, und Fehler sind möglich.
- Ohne Whisper funktioniert die Analyse auch, dann nur anhand der Bilder.
- Andere lokale Server mit OpenAI-kompatibler Schnittstelle gehen über `llm_url` ebenso.

## Gut zu wissen

- Unterordner werden mit eingelesen; der Ordnername erscheint als Autor. Liegt neben dem Video eine
  `.info.json` von yt-dlp, werden Titel und Autor daraus übernommen.
- Formate: MP4, M4V, MOV, WebM, MKV, OGV. Ob ein Video läuft, hängt vom Codec und Browser ab;
  H.264 in MP4 läuft überall.
- Likes stehen in `likes.json`, Analysen in `analysis.json`. Die Videodateien werden nie verändert.

Tests: `python3 -m unittest discover tests`
