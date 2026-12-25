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

Die Zusammenfassung schreibt die App **Locally** auf dem iPhone. Der Server, z. B. ein NUC, bereitet die
Videos vor: Er setzt sechs Standbilder zu einem Bild zusammen und schreibt mit Whisper Gesprochenes mit.
Ein Kurzbefehl holt beides ab, lässt Locally antworten und schickt das Ergebnis zurück. Danach sehen es alle
Geräte, und die Suche findet Videos auch nach ihrem Inhalt.

Im Container ist alles Nötige enthalten. Ohne Container richtet `./setup.sh --ki` ffmpeg und Whisper ein.

**Kurzbefehl einmalig anlegen** (Name genau `Clipfeed`; je nach iOS-Version heißen Felder etwas anders):

1. „Inhalte von URL abrufen“: Variable *Kurzbefehleingabe*, direkt dahinter `/prompt`
2. „Inhalte von URL abrufen“: *Kurzbefehleingabe*, dahinter `/bild.jpg`
3. Aktion von Locally: als Text das Ergebnis aus 1, als Bild das Ergebnis aus 2
4. „Inhalte von URL abrufen“: *Kurzbefehleingabe*, dahinter `/ergebnis`, Methode POST, Anfrage als JSON,
   Textfeld mit dem Schlüssel `text` und der Antwort von Locally als Wert

Das Modell in Locally muss Bilder verstehen. Hat die Aktion kein Bildfeld, entfällt Schritt 2, und in
Schritt 1 steht `/prompt-ohne-bild`. Dann beruht die Zusammenfassung nur auf Titel und Gesprochenem.

**Benutzen:** Knopf „Inhalt“ → „Video vorbereiten“ → „Mit Locally zusammenfassen“. „Alle vorbereiten“ in der
Übersicht (Lupe) erledigt den ersten Schritt für alle Videos im Voraus. Die Zusammenfassung selbst startest du
pro Video; das iPhone muss dabei entsperrt sein und den Server im WLAN erreichen.

**Stattdessen oMLX auf einem Mac:** In `config.json` `"llm_url": "http://127.0.0.1:8000/v1"` eintragen (im
Portainer-Stack `LLM_URL`). Dann analysiert der Server alle Videos ohne iPhone. Optional sind `"model"` (muss
Bilder verstehen, sonst drohen erfundene Inhalte) und `"api_key"`.

**Grenzen:** Das Modell sieht nur sechs Bilder und höchstens die ersten 6000 Zeichen des Gesprochenen. Bei langen
Videos fehlt daher Inhalt, und Fehler sind möglich.

## Als Container mit Portainer

GitHub Actions testet jeden Stand von `main` und legt ihn als Image für amd64 und arm64 ab:
`ghcr.io/derdg1/tt_downloader:latest`. Tags wie `v1.2.0` ergeben zusätzlich `:1.2.0`.

**Stack anlegen:** Portainer → Stacks → Add stack → Repository

| Feld | Wert |
|---|---|
| Repository URL | `https://github.com/derdg1/tt_downloader` |
| Repository reference | `refs/heads/main` |
| Compose path | `outputs/docker-compose.yml` |

Darunter bei „Environment variables“ eintragen:

| Variable | Bedeutung |
|---|---|
| `VIDEO_DIR` | **Pflicht:** Videoordner auf dem Docker-Rechner, z. B. `/volume1/videos` |
| `PORT` | Port, Standard `8090`: `http://IP-DES-RECHNERS:8090` |
| `HOSTS` | Rechnernamen, über die du die Seite öffnest, z. B. `nas.local`. Bei IP-Adressen nicht nötig |
| `LLM_URL` | leer lassen für die Analyse auf dem iPhone. Nur für oMLX setzen, z. B. `http://192.168.1.20:8000/v1` |
| `MODEL`, `API_KEY` | wie `model` und `api_key` in `config.json` |

Zuerst muss das Image öffentlich sein: GitHub → Profil → Packages → `tt_downloader` → Package settings →
Change visibility → Public. Alternativ in Portainer unter Registries `ghcr.io` mit GitHub-Benutzername und
einem Token mit dem Recht `read:packages` eintragen.

**Videos auf einer externen Festplatte (Linux):** Die Platte braucht einen festen Pfad und muss vor Docker
eingehängt sein, sonst startet der Container nach einem Neustart nicht.

1. `lsblk -f` zeigt UUID und Dateisystem (`FSTYPE`) der Platte.
2. Eine Zeile in `/etc/fstab` ergänzen, passend zum Dateisystem:

   ```
   # ext4
   UUID=DEINE-UUID  /mnt/ssd  ext4   defaults,nofail,x-systemd.before=docker.service  0 2
   # exFAT (bei NTFS: ntfs3 statt exfat)
   UUID=DEINE-UUID  /mnt/ssd  exfat  defaults,nofail,uid=1000,gid=1000,umask=022,x-systemd.before=docker.service  0 0
   ```
3. Einhängen und prüfen: `sudo mkdir -p /mnt/ssd && sudo systemctl daemon-reload && sudo mount -a && ls /mnt/ssd`
4. In Portainer den Ordner auf der Platte eintragen, z. B. `VIDEO_DIR=/mnt/ssd/videos`.

Wurde die Platte im Betrieb ab- und wieder angesteckt, neu einhängen und den Container neu starten.

**Automatisch aktualisieren (optional):** Den Webhook des Stacks oder Containers in Portainer kopieren und in
GitHub unter Settings → Secrets and variables → Actions als `PORTAINER_WEBHOOK` speichern. Die Pipeline ruft
ihn nach jedem neuen Image auf. Dazu muss Portainer aus dem Internet erreichbar sein. Sonst in Portainer beim
Stack „Pull and redeploy“ mit „Re-pull image“ nutzen.

- Falls du oMLX nutzt: Es läuft weiter auf dem Mac und muss dort Anfragen aus dem Netz annehmen.
- Der Container läuft als Benutzer 1000 und braucht Leserechte auf den Videos. Er kann sie nicht verändern.
- Likes, Analysen und das Whisper-Modell (rund 0,5 GB, geladen bei der ersten Analyse) liegen im Volume `data`.
- Es gibt kein Passwort. Gib den Port nicht ins Internet frei.

## Gut zu wissen

- Unterordner werden mit eingelesen; der Ordnername erscheint als Autor. Liegt neben dem Video eine
  `.info.json` von yt-dlp, werden Titel und Autor daraus übernommen.
- Formate: MP4, M4V, MOV, WebM, MKV, OGV. Ob ein Video läuft, hängt vom Codec und Browser ab;
  H.264 in MP4 läuft überall.
- Mit ffmpeg erzeugt Clipfeed nach dem Start im Hintergrund kleine Vorschaubilder (Ordner `thumbs`).
  Ohne ffmpeg bleiben die Kacheln der Übersicht leer.
- Likes stehen in `likes.json`, Analysen in `analysis.json`. Die Videodateien werden nie verändert.

Tests: `python3 -m unittest discover tests`
