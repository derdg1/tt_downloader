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
| Zusammenfassung | Knopf „Inhalt“ | I |
| Ton, automatisch weiter | Knöpfe rechts | M, A |

Die Lupe öffnet die Übersicht mit Suche und Ordnerfilter. Ein Tipp auf den Autor zeigt dessen Ordner.

## Videos mit lokaler KI zusammenfassen

Die Analyse läuft auf einem Mac mit [oMLX](https://github.com/jundot/omlx). Er holt die Videos über Clipfeed,
fasst sie zusammen und schickt das Ergebnis zurück. Clipfeed zeigt es unter „Inhalt“ und findet Videos damit auch
nach ihrem Inhalt. Alles bleibt im eigenen Netz, am Videoordner ändert sich nichts.

**Einmalig auf dem Mac:**

```bash
git clone https://github.com/derdg1/tt_downloader && cd tt_downloader/outputs
./setup.sh --ki                 # ffmpeg, Spracherkennung (rund 0,5 GB), Prüfung von oMLX
```

In oMLX muss ein Modell geladen sein, das **Bilder versteht** (z. B. aus den Reihen Qwen-VL, Qwen3.5 oder Gemma 3).

**Analysieren:** mit der Adresse, unter der du Clipfeed im Browser öffnest

```bash
./analyze.sh homelab --limit 3  # erster Versuch mit drei Videos; auch 192.168.1.50 oder homelab:9000
./analyze.sh                    # alle offenen, die Adresse ist gemerkt
```

Ohne Angabe gilt Port 8090. Der Befehl bearbeitet nur Videos ohne Ergebnis. Abbrechen mit Strg+C, ein neuer Start
macht dort weiter. `--force` analysiert alle neu. Danach die Seite neu laden.

Die Ergebnisse liegen bei Clipfeed in `analysis.json` (im Container im Volume `data`). Sie gehören zu Dateiname und
Größe: In einen anderen Ordner verschobene Videos behalten sie, umbenannte gelten als neu.

**Einstellungen** in `config.json` auf dem Mac, alle optional: `"model"` (sonst das erste Modell, dessen Name auf
Bildverständnis hindeutet; bei einem reinen Textmodell drohen erfundene Inhalte), `"api_key"` (sonst der
Schlüssel, den oMLX auf diesem Mac gespeichert hat), `"llm_url"` (sonst `http://127.0.0.1:8000/v1`).

**Grenzen:** Das Modell sieht nur sechs Standbilder und höchstens die ersten 6000 Zeichen des Gesprochenen. Bei langen
Videos fehlt daher Inhalt, und Fehler sind möglich. Ohne Whisper zählen nur die Bilder.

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
| `HOSTS` | nur bei einer eigenen Domain nötig, z. B. `clips.example.org`. IP-Adressen, `homelab` und `nas.local` gehen so |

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

- Die Analyse läuft nicht im Container, sondern mit `./analyze.sh` auf dem Mac.
- Der Container läuft als Benutzer 1000 und braucht Leserechte auf den Videos. Er kann sie nicht verändern.
- Likes, Analysen und Vorschaubilder liegen im Volume `data`.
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
