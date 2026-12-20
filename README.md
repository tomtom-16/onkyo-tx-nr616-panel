# Onkyo TX-NR616 Web Panel 🎛️

[![CI](https://github.com/czopik/onkyo-tx-nr616-panel/actions/workflows/ci.yml/badge.svg)](https://github.com/czopik/onkyo-tx-nr616-panel/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

**Sterowanie amplitunerem Onkyo z przeglądarki** — pełny panel WWW (eISCP) z dodatkowym
**castowaniem audio po DLNA** (amplituner jako renderer, jak Chromecast).

Zrobione i przetestowane na żywo na **Onkyo TX-NR616** (firmware 2012), ale protokół eISCP
jest wspólny dla wielu amplitunerów Onkyo — panel powinien działać też na innych modelach
(z listą dostępnych funkcji zależną od modelu).

![Zakładka Główne](docs/screenshot.png)

![Zakładka Ustawienia](docs/screenshot-settings.png)

### English summary

A web panel for Onkyo receivers (built and tested on **TX-NR616**, firmware 2012). It speaks
the **eISCP** protocol (TCP 60128) and also makes the receiver a **DLNA cast target** — the unit
is a DMR-1.50 renderer, so the panel pushes local audio files or stream URLs to it,
Chromecast-style.

Both web interfaces default to English. Use the **EN / PL / FR** selector for English,
Polish, or French. The browser remembers your choice for this host.

- **Main tab**: power, volume, source tiles, now playing, DLNA cast
- **Settings tab**: ONLINE/OFFLINE status, LAN discovery (SSDP + port 60128 scan), speaker levels
  (subwoofer/center), tone, sleep, dimmer, display mode, HDMI out, zones 2/3, FM/AM tuner,
  raw eISCP console
- Python 3.8+, **standard library only**; also ships a Dockerfile / compose / Unraid template
- Hardened media server: path-traversal protection, HTTP 416 for unsatisfiable ranges,
  recursive media folders (cast from `Artist/Album/track.flac`)
- The panel listens on loopback by default. LAN deployments can enable HTTP Basic
  authentication and restrict access to the media server. See [audit and configuration notes](docs/AUDIT.md).

Known limits of this model: front L/R and surround L/R levels are OSD-only; DLNA pause/seek are
not implemented by the renderer; waking from standby needs `Network Standby = On` on the unit.

Protocol notes: [docs/PROTOCOL.md](docs/PROTOCOL.md).

## Funkcje

**Zakładka „Główne"**
- ON / STANDBY / All OFF, mute
- głośność 0–100 (suwak reaguje natychmiast + krok ±)
- **kafle źródeł** (BD/DVD, CBL/SAT, STB/DVR, GAME, STRM BOX, PC, AUX, AM, FM, TV/CD, NET, USB; dostępność zależy od modelu)
- „Teraz gra": format, kanały, tryb nasłuchu, Cinema Filter
- **Cast DLNA**: pliki z folderu (także z podkatalogów, np. `Artysta/Album/utwór.flac`)
  + dowolny URL strumienia

**Zakładka „Ustawienia"**
- status **ONLINE/OFFLINE** + czas ostatniej odpowiedzi
- **wyszukiwanie amplitunera w sieci** (SSDP + skan portu 60128), ręczne IP, zapis w `config.json`
- instrukcja **Network Standby** (żeby dało się włączać ze standby)
- poziomy: subwoofer, center; tony bas/treble
- sleep, dimmer, tryb wyświetlacza, wyjście HDMI
- strefy 2 i 3 (zasilanie, wejście, mute, głośność)
- tuner FM/AM (strojenie ±, direct, presety)
- konsola eISCP (dowolna komenda)

**Silnik**
- jedno stałe połączenie eISCP do pollingu + osobne do komend → kliknięcia reagują w ~40 ms
- optymistyczna aktualizacja stanu (bez migotania starymi wartościami)
- wykrywanie urządzenia i zapamiętywanie adresu
- brak zewnętrznych zależności poza biblioteką standardową Pythona

## Wymagania

- Python **3.8+** (do uruchomienia bez Dockera)
- amplituner i komputer w tej samej sieci LAN
- porty **8770** (panel) i **8765** (serwer plików dla DLNA) wolne na hoście
- w amplitunerze najlepiej: stałe IP (rezerwacja DHCP) + `Network Standby = On`

## Szybki start (Windows)

```bat
start_panel.bat 192.168.1.34
```

albo ręcznie:

```powershell
python onkyo_web.py --host 192.168.1.34 --media "C:\Music" --ui-port 8770
# otwórz http://127.0.0.1:8770/
```

## Docker

```bash
docker compose up -d --build
# panel: http://IP-host:8770/
```

W `docker-compose.yml` ustaw adres początkowy amplitunera przez `--default-host` i katalog z muzyką.
Adres zapisany w panelu ma pierwszeństwo. Compose udostępnia panel w LAN przez `--bind 0.0.0.0`.
`config.json` (zapamiętany adres) trzymany jest w `./config`.

### Publikacja lokalnego obrazu w GHCR

Wymagany jest Docker z Buildx. Przed pierwszą publikacją zaloguj się do GHCR
i podaj jako hasło [klasyczny token GitHub z uprawnieniem `write:packages`](https://docs.github.com/en/packages/working-with-a-github-packages-registry/working-with-the-container-registry#authenticating-with-a-personal-access-token-classic).

```bash
docker login ghcr.io -u tomtom-16
./publish-ghcr.sh
```

Skrypt buduje lokalnie i wysyła `ghcr.io/tomtom-16/onkyo-tx-nr616-panel:latest`.
Domyślna platforma to `linux/amd64` (Unraid). Argument skryptu zmienia tag,
`GHCR_OWNER` zmienia konto docelowe, a `DOCKER_PLATFORM` zmienia architekturę.

```bash
./publish-ghcr.sh v1.2.3
DOCKER_PLATFORM=linux/arm64 ./publish-ghcr.sh arm64
```

## Unraid

1. skopiuj `onkyo_web.py`, `onkyo_cast.py`, `onkyo_i18n.py` do `/mnt/user/appdata/onkyo-panel/`
2. zbuduj obraz i uruchom kontener (sieć host):

```bash
cd /mnt/user/appdata/onkyo-panel
docker build -t onkyo-panel:local .
docker run -d --name onkyo-panel --restart unless-stopped --network host \
  -e PYTHONUNBUFFERED=1 -e ONKYO_CONFIG=/config/config.json \
  -v /mnt/user/appdata/onkyo-panel:/app \
  -v /mnt/user/appdata/onkyo-panel/config:/config \
  -v /mnt/user/appdata/onkyo-panel/media:/media:ro \
  onkyo-panel:local --default-host 192.168.1.34 --bind 0.0.0.0 --media /media --ui-port 8770 --media-port 8765
```

3. (opcjonalnie) szablon do GUI Unraid: `unraid/onkyo-panel.xml` → `/boot/config/plugins/dockerMan/templates-user/`
4. autostart: dopisz `onkyo-panel` do `/var/lib/docker/unraid-autostart`

## Konfiguracja

| Parametr | Domyślnie | Opis |
|---|---|---|
| `--host` | adres z `config.json` lub `--default-host` | jawne nadpisanie adresu amplitunera |
| `--default-host` | `192.168.1.34` | adres przed pierwszym zapisem konfiguracji |
| `--media` | katalog bieżący | folder z plikami audio do castowania |
| `--ui-port` | `8770` | port panelu WWW |
| `--media-port` | `8765` | port serwera plików (musi być widoczny dla amplitunera) |
| `--bind` | `127.0.0.1` | adres nasłuchu panelu WWW |
| `--media-bind` | jawny `--bind` lub `0.0.0.0` | niezależny adres nasłuchu serwera DLNA |
| `--discovery-network` | lokalne `/24` | podsieć IPv4 skanowana po nieudanym SSDP (maks. 1024 adresy) |
| `ONKYO_CONFIG` (env) | `./config.json` | ścieżka pliku z zapamiętanym IP |
| `ONKYO_PANEL_PASSWORD` (env) | pusty | włącza HTTP Basic dla panelu |
| `ONKYO_PANEL_USER` (env) | `onkyo` | login HTTP Basic |
| `ONKYO_MEDIA_ALLOW_FROM` (env) | pusty | dozwolone adresy IP lub podsieci CIDR, oddzielone przecinkami |

## Cast (DLNA)

Amplituner jest certyfikowanym rendererem DLNA (DMR-1.50), więc nie trzeba nic „hakować":
panel serwuje plik po HTTP i wysyła do amplitunera `SetAVTransportURI` + `Play`.

Obsługiwane formaty (z `ConnectionManager`): LPCM 44,1/48 kHz, MP3, WMA, AAC, WAV, FLAC, OGG.
**Pauza i przewijanie nie są obsługiwane przez ten DMR** — jest Play/Stop.

Zamiast panelu możesz też „castować" z telefonu aplikacjami typu **BubbleUPnP**, **Hi-Fi Cast**
albo z Windowsa („Przesyłaj do urządzenia").

## Co działa, a czego ten model nie ma

| Funkcja | Status |
|---|---|
| Zasilanie, wejścia, tryby, głośność, mute | ✅ |
| Tony bas/treble (front), poziom sub i center | ✅ |
| Strefy 2 i 3, tuner FM/AM, sleep, dimmer, HDMI out | ✅ |
| Cast DLNA (pliki, radio z URL) | ✅ |
| Wyszukiwanie urządzenia, status online | ✅ |
| Poziom **front L/R i surround L/R** przez sieć | ❌ — tylko menu OSD `Speaker Setup → Level Calibration` |
| Pauza / przewijanie DLNA | ❌ — renderer tego nie obsługuje |
| `ECO`, `CEC`, głośniki A/B, wersja firmware, test ton | ❌ — brak w firmware |

Szczegóły protokołu (ramki eISCP, formaty wartości, co odpowiada a co nie):
**[docs/PROTOCOL.md](docs/PROTOCOL.md)**

## Struktura

```
onkyo_cast.py        # klient eISCP + UPnP/DLNA + CLI (status/play/volume/input...)
onkyo_web.py         # panel WWW (serwer HTTP + UI + API)
start_panel.bat      # launcher Windows
Dockerfile           # obraz dla Dockera
docker-compose.yml   # gotowy compose
publish-ghcr.sh      # lokalny build i publikacja obrazu w GHCR
unraid/onkyo-panel.xml  # szablon kontenera dla Unraid
docs/PROTOCOL.md     # notatki protokołu eISCP/DLNA
```

## Rozwiązywanie problemów

- **Po standby nie da się włączyć** → włącz `SETUP → Network → Network Standby → On`
  (bez tego moduł sieciowy gaśnie i nic go nie obudzi).
- **OFFLINE, ale amplituner gra** → zmienił IP: kliknij „Szukaj amplitunera w sieci".
- **Cast się nie zaczyna** → sprawdź, czy port 8765 jest osiągalny z amplitunera (firewall),
  czy plik jest w obsługiwanym formacie i czy PC nie jest w innej podsieci.
- **Panel „muli"** → upewnij się, że nie masz dwóch instancji na tym samym porcie.
- **Porty znikają po lawinie połączeń** → restart modułu sieciowego (standby → on);
  panel sam się reconnectuje.

## Bezpieczeństwo

Panel (jak i sam amplituner) **nie ma uwierzytelniania** — każdy w LAN może sterować.
Uruchamiaj go tylko w zaufanej sieci; jeśli chcesz wystawić go dalej, postaw reverse proxy
z hasłem (np. SWAG) albo ustaw `--bind 127.0.0.1`.

Serwer plików mediów ma natomiast utwardzoną obsługę ścieżek:

- **ochrona przed Path Traversal** (`realpath` + `commonpath`) — nie da się pobrać pliku
  spoza katalogu mediów przez `..%2f` ani przez katalogi o podobnej nazwie,
- **walidacja `Range`** — niepoprawne zakresy kończą się `HTTP 416` z `Content-Range`,
  co chroni przed dziwnymi żądaniami odtwarzaczy/klientów DLNA.

## Licencja

MIT — patrz [LICENSE](LICENSE). Nazwa „Onkyo" należy do jej właściciela; projekt hobbystyczny,
niepowiązany z producentem.
