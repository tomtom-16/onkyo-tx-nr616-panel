#!/usr/bin/env python3
"""
onkyo_web.py - pelny panel WWW do sterowania amplitunerem Onkyo TX-NR616
(eISCP na porcie 60128 + UPnP/DLNA DMR do "castowania" audio).

Uruchomienie:
    python onkyo_web.py --media "C:\\Music"
    # -> http://127.0.0.1:8770/

Wymaga pliku onkyo_cast.py w tym samym folderze (wspolne API eISCP/DLNA).
"""

import argparse
from concurrent.futures import ThreadPoolExecutor
import ipaddress
import json
import os
import re
import socket
import sys
import tempfile
import threading
import time
import urllib.parse
from http.server import ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from onkyo_cast import (  # noqa: E402
    DEFAULT_HOST,
    EISCP_PORT,
    UPNP_PORT,
    LiveEiscp,
    MediaLibrary,
    MIME,
    PanelHTTPHandler,
    Renderer,
    local_ip_towards,
    push_file,
    receiver_description,
    receiver_http,
    start_http_server,
    transport_status,
)
from onkyo_i18n import (  # noqa: E402
    DEFAULT_LANGUAGE,
    TRANSPORT_STATES,
    WebError,
    error_message,
    js_data,
    language_for,
    render_page,
    translate,
)

HTTP_MEDIA_PORT = 8765          # serwer plikow dla DLNA
HTTP_UI_PORT = 8770             # panel WWW
MEDIA_ROOT = os.getcwd()

WEB_MESSAGES = {
    "control_panel": ("Control panel", "Panel sterowania", "Panneau de commande"),
    "input": ("Input", "Źródło", "Source"),
    "listening_mode": ("Listening mode", "Tryb odsłuchu", "Mode d’écoute"),
    "audio_signal": ("Audio signal", "Sygnał audio", "Signal audio"),
    "refresh_audio": ("Refresh audio signal info", "Odśwież informacje o sygnale audio",
                      "Actualiser les infos du signal audio"),
    "audio_one_channel": ("1 ch", "1 kan.", "1 canal"),
    "audio_channels": ("{count} ch", "{count} kan.", "{count} canaux"),
    "active_mode": ("Active mode", "Aktywny tryb", "Mode actif"),
    "choose_mode": ("Choose a mode", "Wybierz tryb", "Choisir un mode"),
    "other_modes": ("Other modes", "Inne tryby", "Autres modes"),
    "cast_status": ("Casting", "Przesyłanie", "Diffusion"),
    "main_tab": ("Main", "Główne", "Accueil"),
    "settings": ("Settings", "Ustawienia", "Réglages"),
    "main_zone": ("Main zone", "Strefa główna", "Zone principale"),
    "all_off": ("All off", "Wyłącz wszystko", "Tout éteindre"),
    "mute": ("Mute", "Wycisz", "Couper le son"),
    "unmute": ("Unmute", "Włącz dźwięk", "Rétablir le son"),
    "muted": ("Muted", "Wyciszono", "Muet"),
    "powered_on": ("On", "Włączony", "Allumé"),
    "turn_on": ("Turn on", "Włącz", "Allumer"),
    "enter_standby": ("Put in standby", "Przełącz w tryb czuwania", "Mettre en veille"),
    "volume_down": ("Lower volume", "Zmniejsz głośność", "Baisser le volume"),
    "volume_up": ("Raise volume", "Zwiększ głośność", "Monter le volume"),
    "close": ("Close", "Zamknij", "Fermer"),
    "source_hint": (
        "These sources match the inputs on the front panel of this receiver.",
        "Te źródła odpowiadają wejściom na przednim panelu amplitunera.",
        "Ces sources correspondent aux entrées de la façade de cet ampli-tuner.",
    ),
    "now_playing": ("Now playing", "Teraz odtwarzane", "Lecture en cours"),
    "cinema_filter": ("Cinema Filter", "Filtr kinowy", "Filtre cinéma"),
    "music_optimizer": ("Music Optimizer", "Music Optimizer", "Music Optimizer"),
    "dlna_cast": ("DLNA casting", "Przesyłanie DLNA", "Diffusion DLNA"),
    "cast_url_button": ("Cast stream", "Odtwórz strumień", "Diffuser le flux"),
    "connection": ("Connection", "Połączenie", "Connexion"),
    "connect": ("Connect", "Połącz", "Connecter"),
    "discover": (
        "Find receivers on the network",
        "Szukaj amplitunera w sieci",
        "Rechercher sur le réseau",
    ),
    "checking": ("Checking…", "Sprawdzanie…", "Vérification…"),
    "network_standby": ("Wake from standby", "Wybudzanie z trybu czuwania", "Réveil par le réseau"),
    "speaker_levels": ("Speaker levels", "Poziomy głośników", "Niveaux des enceintes"),
    "subwoofer": ("Subwoofer", "Subwoofer", "Caisson de basses"),
    "center": ("Center speaker", "Głośnik centralny", "Enceinte centrale"),
    "tone": ("Tone", "Barwa dźwięku", "Tonalité"),
    "bass": ("Bass", "Tony niskie", "Graves"),
    "treble": ("Treble", "Tony wysokie", "Aigus"),
    "tone_hint": (
        "Bass and treble adjustment from −10 to +10 dB for the front speakers.",
        "Regulacja niskich i wysokich tonów od −10 do +10 dB dla głośników przednich.",
        "Réglage des graves et des aigus de −10 à +10 dB sur les enceintes avant.",
    ),
    "display_settings": (
        "Sleep timer, display and HDMI output",
        "Wyłącznik czasowy, wyświetlacz i wyjście HDMI",
        "Minuterie, afficheur et sortie HDMI",
    ),
    "sleep_timer": ("Sleep timer", "Wyłącznik czasowy", "Minuterie de veille"),
    "display": ("Display", "Wyświetlacz", "Afficheur"),
    "hdmi_out": ("HDMI output", "Wyjście HDMI", "Sortie HDMI"),
    "dimmer": ("Dimmer", "Jasność", "Luminosité"),
    "all_inputs": ("Inputs (full list)", "Źródła (pełna lista)", "Sources (liste complète)"),
    "input_hint": (
        "The source buttons are available on the Main tab.",
        "Przyciski wyboru źródła znajdziesz na karcie Główne.",
        "Les boutons de la section Source sont accessibles depuis l’accueil.",
    ),
    "zone_2": ("Zone 2", "Strefa 2", "Zone 2"),
    "zone_3": ("Zone 3", "Strefa 3", "Zone 3"),
    "power_off": ("Off", "Wyłącz", "Arrêt"),
    "tuner": ("Tuner", "Tuner", "Radio"),
    "frequency": ("Frequency", "Częstotliwość", "Fréquence"),
    "preset": ("Preset", "Zapisana stacja", "Station mémorisée"),
    "tune": ("Tune", "Dostrój", "Régler"),
    "information": ("Information", "Informacje", "Informations"),
    "console": ("eISCP console", "Konsola eISCP", "Console eISCP"),
    "send": ("Send", "Wyślij", "Envoyer"),
    "ready": ("Ready", "Gotowe", "Prêt"),
    "stream_url": ("Stream URL (http…)", "Adres URL strumienia (http…)", "URL du flux (http…)"),
    "host_placeholder": (
        "IP address, e.g. 192.168.1.34",
        "Adres IP, np. 192.168.1.34",
        "Adresse IP, ex. 192.168.1.34",
    ),
    "frequency_placeholder": (
        "E.g. 08750 (FM) / 00522 (AM)",
        "Np. 08750 (FM) / 00522 (AM)",
        "Ex. 08750 (FM) / 00522 (AM)",
    ),
    "command_placeholder": (
        "E.g. PWRQSTN, MVL32, TCL000…",
        "Np. PWRQSTN, MVL32, TCL000…",
        "Ex. PWRQSTN, MVL32, TCL000…",
    ),
    "standby_setup": (
        "To turn on the receiver from the web panel, enable network standby in the receiver menu on your TV:",
        "Aby włączać amplituner z panelu, aktywuj funkcję Network Standby w menu amplitunera na telewizorze:",
        "Pour allumer l’ampli-tuner depuis le panneau, activez la veille réseau dans le menu affiché sur le téléviseur :",
    ),
    "standby_hint": (
        "The panel then shows “Standby” and “Online”. If network standby is disabled, use the remote to turn the receiver back on.",
        "Panel pokaże wtedy „Tryb czuwania” i „Połączono”. Jeśli funkcja Network Standby jest wyłączona, włącz amplituner pilotem.",
        "Le panneau affiche alors « Veille » et « En ligne ». Si la veille réseau est désactivée, utilisez la télécommande pour rallumer l’ampli-tuner.",
    ),
    "speaker_setup": (
        "To adjust the front and surround speaker levels, open the receiver menu:",
        "Aby ustawić poziomy głośników przednich i surround, otwórz menu amplitunera:",
        "Pour régler le niveau des enceintes avant et surround, ouvrez le menu de l’ampli-tuner :",
    ),
    "speaker_hint": (
        "and select a speaker with the remote. Use this panel to adjust the subwoofer and center speaker.",
        "i wybierz głośnik pilotem. Poziomy subwoofera i głośnika centralnego możesz ustawić w panelu.",
        "puis sélectionnez une enceinte avec la télécommande. Le panneau permet de régler le caisson de basses et l’enceinte centrale.",
    ),
    "no_data": ("no data", "brak danych", "aucune donnée"),
    "just_now": ("just now", "przed chwilą", "à l’instant"),
    "no_connection": ("No connection", "Brak połączenia", "Hors connexion"),
    "connection_active": ("Connection active.", "Połączenie aktywne.", "Connexion active."),
    "no_signal": ("no signal", "brak sygnału", "aucun signal"),
    "stream_started": (
        "Stream started.",
        "Rozpoczęto odtwarzanie strumienia.",
        "Diffusion du flux lancée.",
    ),
    "searching": ("Searching…", "Wyszukiwanie…", "Recherche…"),
    "none_found": (
        "No receivers found on the network.",
        "Nie znaleziono amplitunera w sieci.",
        "Aucun ampli-tuner trouvé sur le réseau.",
    ),
    "device": ("Device", "Urządzenie", "Appareil"),
    "current": ("Current", "Bieżący", "Actuel"),
    "use": ("Use", "Wybierz", "Sélectionner"),
    "last_response": ("Last response", "Ostatnia odpowiedź", "Dernière réponse"),
    "status": ("status", "stan", "état"),
    "connection_hint": (
        "The receiver is not responding. Check its power or enable network standby (SETUP > Network > Network Standby > On). If its IP address changed, search the network.",
        "Amplituner nie odpowiada. Sprawdź zasilanie lub włącz funkcję Network Standby (SETUP > Network > Network Standby > On). Jeśli adres IP się zmienił, wyszukaj amplituner w sieci.",
        "L’ampli-tuner ne répond pas. Vérifiez son alimentation ou activez la veille réseau (SETUP > Network > Network Standby > On). Si son adresse IP a changé, lancez une recherche sur le réseau.",
    ),
    "casting_file": ("Casting", "Przesyłanie", "Diffusion lancée"),
    "host_set": ("Address saved", "Zapisano adres", "Adresse enregistrée"),
    "host_changed": ("Switched to", "Przełączono na", "Connexion à"),
    "receivers_found": ("Devices found", "Znaleziono urządzenia", "Appareils trouvés"),
    "invalid_host": (
        "Invalid network address.",
        "Nieprawidłowy adres sieciowy.",
        "Adresse réseau invalide.",
    ),
    "invalid_command": (
        "Invalid eISCP command.",
        "Nieprawidłowa komenda eISCP.",
        "Commande eISCP invalide.",
    ),
    "receiver_offline": (
        "Could not reach the receiver.",
        "Brak połączenia z amplitunerem.",
        "Impossible de joindre l’ampli-tuner.",
    ),
    "wake_failed": (
        "Could not reach the receiver. Turn it on with the remote, then enable network standby in Setup > Network > Network Standby > On.",
        "Brak połączenia z amplitunerem. Włącz go pilotem, a następnie ustaw Setup > Network > Network Standby > On.",
        "Impossible de joindre l’ampli-tuner. Allumez-le avec la télécommande, puis activez la veille réseau dans Setup > Network > Network Standby > On.",
    ),
    "volume_mismatch": (
        "Receiver reported volume {actual}, requested {requested}.",
        "Amplituner zgłosił głośność {actual}, żądano {requested}.",
        "L’ampli indique un volume de {actual}, contre {requested} demandé.",
    ),
    "command_unavailable": (
        "The receiver rejected {command}.",
        "Amplituner odrzucił {command}.",
        "L’ampli a refusé la commande {command}.",
    ),
    "setting_mismatch": (
        "The receiver reported {actual} after {command}.",
        "Po komendzie {command} amplituner zgłosił {actual}.",
        "L’ampli a renvoyé {actual} après la commande {command}.",
    ),
    "no_reply": (
        "The receiver did not reply to {command}.",
        "Amplituner nie odpowiedział na komendę {command}.",
        "L’ampli-tuner n’a pas répondu à la commande {command}.",
    ),
    "mode_unavailable": (
        "Listening mode unavailable right now.",
        "Tryb odsłuchu jest teraz niedostępny.",
        "Mode d’écoute indisponible actuellement.",
    ),
    "music_optimizer_unavailable": (
        "Music Optimizer is unavailable right now.",
        "Music Optimizer jest teraz niedostępny.",
        "Music Optimizer est indisponible actuellement.",
    ),
    "host_required": ("Enter an IP address.", "Podaj adres IP.", "Saisissez une adresse IP."),
    "invalid_stream_url": (
        "Enter an HTTP or HTTPS stream URL.",
        "Podaj adres strumienia HTTP lub HTTPS.",
        "Saisissez une URL de flux HTTP ou HTTPS.",
    ),
    "discovery_busy": (
        "A discovery is already in progress.",
        "Wyszukiwanie już trwa.",
        "Une recherche est déjà en cours.",
    ),
    "no_cast_target": (
        "Choose a file or enter a stream URL.",
        "Wybierz plik lub podaj adres URL strumienia.",
        "Choisissez un fichier ou saisissez l’URL d’un flux.",
    ),
}


# --------------------------------------------------------------- katalogi ---
INPUTS = {
    "10": "BD/DVD",
    "01": "CBL/SAT",
    "00": "STB/DVR",
    "02": "GAME",
    "11": "STRM BOX",
    "05": "PC",
    "03": "AUX",
    "25": "AM",
    "24": "FM",
    "23": "TV/CD",
    "2B": "NET",
    "29": "USB",
}

MODES = {
    "00": "Stereo", "01": "Direct", "02": "Surround", "03": "Film", "04": "THX",
    "05": "Action", "06": "Musical", "07": "Mono Movie", "08": "Orchestra",
    "09": "Unplugged", "0A": "Studio-Mix", "0B": "TV Logic", "0C": "All Ch Stereo",
    "0D": "Theater-Dimensional", "0E": "Enhanced 7", "0F": "Mono", "11": "Pure Audio",
    "12": "Multiplex", "13": "Full Mono", "14": "Dolby Virtual", "15": "DTS Surround Sensation",
    "16": "Audyssey DSX", "1F": "Whole House", "40": "Straight Decode", "41": "Dolby EX",
    "42": "THX Cinema", "43": "THX Surround EX", "44": "THX Music", "45": "THX Games",
    "50": "THX Cinema2", "51": "THX MusicMode", "52": "THX Games Mode",
    "80": "PLII/PLIIx Movie", "81": "PLII/PLIIx Music", "82": "Neo:6 Cinema",
    "83": "Neo:6 Music", "84": "PLIIx THX Cinema", "85": "Neo:6 THX Cinema",
    "86": "PLIIx Game", "87": "Neural Surround", "88": "Neural THX",
    "89": "PLIIx THX Games", "8A": "Neo:6 THX Games", "8B": "PLIIx THX Music",
    "8C": "Neo:6 THX Music", "8D": "Neural THX Cinema", "8E": "Neural THX Music",
    "8F": "Neural THX Games", "90": "PLIIz Height", "91": "Neo:6 Cinema DSS",
    "92": "Neo:6 Music DSS", "93": "Neural Digital Music", "94": "PLIIz THX Cinema",
    "95": "PLIIz THX Music", "96": "PLIIz THX Games", "97": "PLIIz THX U2 Cinema",
    "98": "PLIIz THX U2 Music", "99": "PLIIz THX U2 Games", "9A": "Neo:X Game",
    "A0": "PLIIx Movie + DSX", "A1": "PLIIx Music + DSX", "A2": "PLIIx Game + DSX",
    "A3": "Neo:6 Cinema + DSX", "A4": "Neo:6 Music + DSX", "A5": "Neural + DSX",
    "A6": "Neural Digital Music + DSX", "A7": "Dolby EX + DSX",
}

# TX-NR686 selectable modes (manual pp. 75–85). Several codes have different
# meanings on the TX-NR616. Signal-dependent decoder names come from IFA.
NR686_MODES = {
    "00": "Stereo", "01": "Direct", "11": "Pure Audio", "0F": "Mono",
    "13": "Full Mono", "0C": "AllCh Stereo", "80": "Dolby Surround",
    "82": "DTS Neural:X", "0D": "Theater-Dimensional", "0B": "TV Logic",
    "08": "Orchestra", "09": "Unplugged", "0A": "Studio-Mix",
    "03": "Game-RPG", "05": "Game-Action", "06": "Game-Rock", "0E": "Game-Sports",
}
NR686_OTHER_MODES = {
    "42": "THX Cinema", "44": "THX Music", "45": "THX Games",
    "50": "THX Select Cinema", "51": "THX Select Music", "52": "THX Select Games",
}

HDMI_OUT = {
    "00": ("None (analog)", "Brak (analogowe)", "Aucune (analogique)"),
    "01": ("Main", "Główne", "Principale"),
    "02": ("Sub", "Dodatkowe", "Secondaire"),
    "03": ("Main + Sub", "Główne + dodatkowe", "Principale + secondaire"),
    "04": ("Both (Main)", "Oba (główne)", "Les deux (principale)"),
    "05": ("Both (Sub)", "Oba (dodatkowe)", "Les deux (secondaire)"),
}

DIMMER = {"00": "Bright", "01": "Dim", "02": "Dark", "03": "Shut-off", "08": "Bright + LED off"}

SLEEP_CHOICES = {
    "OFF": ("Off", "Wyłączony", "Désactivée"),
    "1E": ("30 min", "30 min", "30 min"),
    "3C": ("60 min", "60 min", "60 min"),
    "5A": ("90 min", "90 min", "90 min"),
}
DISPLAY_CHOICES = {
    "00": ("1 line", "1 linia", "1 ligne"),
    "01": ("2 lines", "2 linie", "2 lignes"),
    "02": ("Digital format", "Format cyfrowy", "Format numérique"),
    "03": ("Video format", "Format wideo", "Format vidéo"),
}

# kody odpytywane cyklicznie (tylko te, ktore ten egzemplarz obsluguje)
QUERY_CODES = [
    "PWR", "AMT", "MVL", "SLI", "LMD", "MOT", "RAS", "HDO", "DIM", "SLP", "DIF",
    "TFR", "SWL", "CTL", "TUN", "PRS",
    "ZPW", "ZVL", "ZMT", "SLZ", "PRZ", "TUZ",
    "PW3", "VL3", "MT3", "SL3",
]

TONE_SLIDER = range(-10, 11)          # zakres bas/treble w dB


def _signed_format(value, low, high):
    """Format eISCP dla tonow/poziomow: '00', '+4', '-6' (cyfra hex, A=10)."""
    value = max(low, min(high, int(value)))
    if value == 0:
        return "00"
    return ("+" if value > 0 else "-") + f"{abs(value):X}"


def _signed_parse(text):
    if not text:
        return None
    text = text.strip()
    if text == "00":
        return 0
    if len(text) == 2 and text[0] in "+-":
        try:
            value = int(text[1], 16)
        except ValueError:
            return None
        return value if text[0] == "+" else -value
    return None


def tone_format(value):
    """Bas/treble: -10..+10 dB."""
    return _signed_format(value, -10, 10)


def level_format(value):
    """Sub/center: -15..+12 dB."""
    return _signed_format(value, -15, 12)


# ----------------------------------------------------------- config --------
CONFIG_PATH = os.environ.get("ONKYO_CONFIG") or os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "config.json")


def load_config(path=CONFIG_PATH):
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_config(config, path=CONFIG_PATH):
    parent = os.path.dirname(os.path.abspath(path))
    os.makedirs(parent, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=parent, delete=False) as handle:
            temporary = handle.name
            json.dump(config, handle, ensure_ascii=False, indent=1)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
        temporary = None
    finally:
        if temporary is not None:
            os.unlink(temporary)


# --------------------------------------------------------- discovery ------
def _is_onkyo(info):
    manufacturer = (info.get("manufacturer") or "").upper()
    model = (info.get("model") or "").upper()
    return "ONKYO" in manufacturer or model.startswith("TX-")


def _describe(ip):
    info = {"ip": ip}
    try:
        xml = receiver_http(f"http://{ip}:{UPNP_PORT}/upnp_descriptor_0", 1.5)
        info.update(receiver_description(xml))
        if _is_onkyo(info) and info["model"]:
            return info
    except Exception:  # noqa: BLE001
        pass
    try:
        page = receiver_http(f"http://{ip}/info.cgi", 1.5)
        match = re.search(r"Machine Name\s*</td>\s*<td[^>]*>([^<]+)<", page)
        if match and "TX-" in match.group(1):
            name = match.group(1).strip()
            info.update({"model": name, "friendly": name, "manufacturer": "ONKYO"})
            return info
    except Exception:  # noqa: BLE001
        pass
    return info if _is_onkyo(info) else None


def _ssdp_candidates(timeout=1.6):
    message = ("M-SEARCH * HTTP/1.1\r\nHOST: 239.255.255.250:1900\r\n"
               'MAN: "ssdp:discover"\r\nMX: 1\r\nST: ssdp:all\r\n\r\n').encode("ascii")
    found = {}
    sock = None
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        sock.settimeout(0.4)
        for target in ("239.255.255.250", "255.255.255.255"):
            try:
                sock.sendto(message, (target, 1900))
            except OSError:
                pass
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                data, sender = sock.recvfrom(8192)
            except socket.timeout:
                continue
            except OSError:
                break
            text = data.decode("ascii", "replace")
            match = re.search(r"LOCATION:\s*(\S+)", text, re.I)
            if match:
                # Probe the source of the LAN reply, using the known Onkyo descriptor path.
                found.setdefault(sender[0], {"ip": sender[0]})
    except OSError:
        pass
    finally:
        if sock is not None:
            sock.close()
    return found


def _scan_eiscp(host_hint, timeout=0.25, network=None):
    try:
        if network is None:
            local = local_ip_towards(host_hint or DEFAULT_HOST)
            network = ipaddress.ip_network(f"{local}/24", strict=False)
    except Exception:  # noqa: BLE001
        return []
    addresses = [str(address) for address in network.hosts()]

    def probe(address):
        try:
            sock = socket.create_connection((address, EISCP_PORT), timeout)
            sock.close()
            return address
        except OSError:
            return None

    found = []
    with ThreadPoolExecutor(max_workers=32) as pool:
        for result in pool.map(probe, addresses):
            if result:
                found.append(result)
    return found


def discovery_network(value):
    network = ipaddress.ip_network(value, strict=False)
    if network.version != 4 or network.num_addresses > 1024:
        raise argparse.ArgumentTypeError("Use an IPv4 subnet of at most 1024 addresses")
    return network


def discover_devices(host_hint, network=None):
    candidates = list(_ssdp_candidates())
    with ThreadPoolExecutor(max_workers=8) as pool:
        devices = [info for info in pool.map(_describe, candidates[:40]) if info]
        if devices:
            return devices
        addresses = _scan_eiscp(host_hint, network=network)
        unseen = [address for address in addresses if address not in candidates[:40]]
        return [info for info in pool.map(_describe, unseen[:40]) if info]


FAST_CODES = ["PWR", "MVL", "AMT", "SLI", "LMD", "IFA", "MOT"]
FULL_CODES = [code for code in QUERY_CODES if code not in FAST_CODES]
MUSIC_OPTIMIZER_CONTEXT = ("power", "input", "mode")

# -------------------------------------------------------- eISCP live link ---
# ---------------------------------------------------------------- state -----
class StateStore:
    def __init__(self, host, media_root, config_path=None):
        self.host = host
        self.media_root = media_root
        self.config_path = config_path or CONFIG_PATH
        self.link = LiveEiscp(host)
        self.cmd_link = LiveEiscp(host)
        self.lock = threading.RLock()
        self.model = None
        self.model_wakeup = threading.Event()
        self.cast_wakeup = threading.Event()
        self.poll_wakeup = threading.Event()
        self.stopping = threading.Event()
        self.cast_lock = threading.Lock()
        self.data = self._initial_state(host)
        self.renderer = None
        self.last_seen = 0
        self.last_reply = 0
        self.failures = 0
        self.cycle = 0
        self.recent = {}
        for worker in (self._loop, self._identify_receiver, self._poll_cast):
            threading.Thread(target=worker, daemon=True).start()

    @staticmethod
    def _initial_state(host):
        return {"ok": False, "online": False, "host": host, "ts": time.time(),
                "last_seen": 0, "cast": {}}

    def _renderer(self, link):
        with self.lock:
            if self.link is not link:
                raise ConnectionError("Receiver changed")
            renderer = self.renderer
        if renderer is None:
            renderer = Renderer(link.host)
            with self.lock:
                if self.link is not link:
                    raise ConnectionError("Receiver changed")
                self.renderer = renderer
        return renderer

    def set_host(self, host):
        host = host.strip()
        if not re.fullmatch(r"[0-9A-Za-z.\-]{3,64}", host):
            raise WebError("invalid_host", WEB_MESSAGES)
        with self.lock:
            config = load_config(self.config_path)
            config["host"] = host
            save_config(config, self.config_path)
            if self.host == host:
                return
            previous = (self.link, self.cmd_link)
            self.host = host
            self.link = LiveEiscp(host)
            self.cmd_link = LiveEiscp(host)
            self.model = None
            self.renderer = None
            self.recent.clear()
            self.last_seen = self.last_reply = 0
            self.failures = self.cycle = 0
            self.data = self._initial_state(host)
            self.model_wakeup.set()
            self.cast_wakeup.set()
            self.poll_wakeup.set()
        for link in previous:
            link.retire()

    def close(self):
        self.stopping.set()
        self.model_wakeup.set()
        self.cast_wakeup.set()
        self.poll_wakeup.set()
        self.link.retire()
        self.cmd_link.retire()

    def _identify_receiver(self):
        while not self.stopping.is_set():
            self.model_wakeup.clear()
            if self.stopping.is_set():
                break
            with self.lock:
                host, link, model = self.host, self.link, self.model
            if model is None:
                info = _describe(host)
                model = info and info.get("model")
                with self.lock:
                    if self.link is link:
                        self.model = model
            self.model_wakeup.wait(None if model else 10)

    def _apply(self, state, values):
        mapping = {"PWR": "power", "AMT": "mute", "SLI": "input", "LMD": "mode",
                   "RAS": "cinema_filter", "HDO": "hdmi_out", "DIM": "dimmer",
                   "SLP": "sleep", "DIF": "display_mode", "TUN": "tuner", "PRS": "preset"}
        for code, field in mapping.items():
            if code in values:
                value = values[code]
                if code == "LMD" and value == "N/A":
                    value = None
                state[field] = value
        if "MVL" in values and re.fullmatch(r"[0-9A-F]{2}", values["MVL"] or ""):
            state["volume"] = int(values["MVL"], 16)
        if "TFR" in values:
            for channel, field in (("B", "bass"), ("T", "treble")):
                match = re.search(channel + r"(00|[+-][0-9A-F])", values["TFR"])
                if match:
                    state[field] = _signed_parse(match[1])
        if "SWL" in values:
            state["sub_level"] = _signed_parse(values["SWL"])
        if "CTL" in values:
            state["center_level"] = _signed_parse(values["CTL"])
        z2 = dict(state.get("z2") or {})
        for code, key in (("ZPW", "power"), ("ZVL", "volume"), ("ZMT", "mute"),
                          ("SLZ", "input"), ("TUZ", "tuner"), ("PRZ", "preset")):
            if code in values:
                z2[key] = values[code]
        state["z2"] = z2
        z3 = dict(state.get("z3") or {})
        for code, key in (("PW3", "power"), ("VL3", "volume"),
                          ("MT3", "mute"), ("SL3", "input")):
            if code in values:
                z3[key] = values[code]
        state["z3"] = z3

    def _apply_music_optimizer(self, state, values):
        if state.get("power") == "00" or state.get("mode") in ("01", "11"):
            state["music_optimizer"] = None
        elif "MOT" in values:
            value = values["MOT"]
            state["music_optimizer"] = value if value in ("00", "01") else None
        elif any(state.get(field) != self.data.get(field) for field in MUSIC_OPTIMIZER_CONTEXT):
            state["music_optimizer"] = None

    def _apply_audio(self, state, values):
        if state.get("power") == "00":
            state["audio"] = None
            return
        has_current_context = all(
            values.get(code, state.get(field)) == (state.get(field) or "N/A")
            for code, field in (("SLI", "input"), ("LMD", "mode")) if code in values
        )
        if "IFA" in values and has_current_context:
            state["audio"] = values["IFA"] if values["IFA"] not in ("", "N/A") else None
        elif any(state.get(field) != self.data.get(field) for field in ("input", "mode")):
            state["audio"] = None

    def _build(self):
        start = time.monotonic()
        with self.lock:
            link = self.link
            self.cycle += 1
            cycle, failures, last_reply = self.cycle, self.failures, self.last_reply
        full = cycle == 1 or cycle % 15 == 0
        active = full or failures > 0 or cycle % 4 == 0 or start - last_reply > 10
        values = {}
        try:
            if active:
                values.update(link.batch(FAST_CODES, broadcasts=True))
                if full and values and link.sock is not None:
                    values.update(link.batch(FULL_CODES, broadcasts=True))
            else:
                for message in link.listen(0.5):
                    values[message[:3]] = message[3:]
        except OSError:
            pass

        now = time.time()
        with self.lock:
            if self.link is not link:
                return
            if values:
                self.last_seen = now
                self.last_reply = time.monotonic()
                self.failures = 0
            elif (active or link.sock is None) and self.last_reply <= start:
                self.failures += 1
            state = dict(self.data)
            state["host"] = self.host
            state["ts"] = now
            state["online"] = bool(self.last_seen) and self.failures < 3
            state["ok"] = state["online"]
            state["last_seen"] = self.last_seen
            self._apply(state, values)
            optimizer_values = values
            optimizer_changed_since_poll = False
            audio_values = values
            for field, (value, stamp) in list(self.recent.items()):
                if stamp > start:
                    if field in ("audio", "power", "input", "mode"):
                        audio_values = {}
                    if field == "music_optimizer":
                        optimizer_changed_since_poll = True
                    elif field != "audio":
                        if field in MUSIC_OPTIMIZER_CONTEXT and state.get(field) != value:
                            optimizer_values = {}
                        state[field] = value
                if time.monotonic() - stamp > 6:
                    self.recent.pop(field, None)
            self._apply_audio(state, audio_values)
            if optimizer_changed_since_poll and all(
                    state.get(field) == self.data.get(field) for field in MUSIC_OPTIMIZER_CONTEXT):
                optimizer_values = {}
            self._apply_music_optimizer(state, optimizer_values)
            if not state["online"]:
                state["cast"] = {"transport": "OFFLINE"}
            elif not self.data["online"]:
                self.cast_wakeup.set()
            self.data = state

    def update_cast(self, info, link, *, require_online=False):
        with self.lock:
            if self.link is link and (not require_online or self.data["online"]):
                self.data = dict(self.data, cast=info)

    def _poll_cast(self):
        while not self.stopping.is_set():
            self.cast_wakeup.clear()
            if self.stopping.is_set():
                break
            with self.lock:
                link, online = self.link, self.data["online"]
            if online and self.cast_lock.acquire(blocking=False):
                try:
                    self.update_cast(transport_status(self._renderer(link)), link, require_online=True)
                except (OSError, WebError):
                    self.update_cast({"transport": "?"}, link, require_online=True)
                finally:
                    self.cast_lock.release()
            self.cast_wakeup.wait(5)

    def patch(self, messages, *, command_link):
        values = {message[:3]: message[3:] for message in messages}
        if not values:
            return
        with self.lock:
            if command_link is not self.cmd_link:
                raise ConnectionError("Receiver changed")
            state = dict(self.data)
            self._apply(state, values)
            self._apply_audio(state, values)
            self._apply_music_optimizer(state, values)
            self.last_reply = time.monotonic()
            for code, field in (("PWR", "power"), ("MVL", "volume"), ("AMT", "mute"),
                                ("SLI", "input"), ("LMD", "mode"), ("MOT", "music_optimizer"),
                                ("IFA", "audio")):
                if code in values and field in state:
                    self.recent[field] = (state[field], self.last_reply)
            self.failures = 0
            self.last_seen = time.time()
            if not state["online"]:
                self.cast_wakeup.set()
            self.data = dict(state, online=True, ok=True, ts=self.last_seen, last_seen=self.last_seen)

    def _loop(self):
        while not self.stopping.is_set():
            self.poll_wakeup.clear()
            if self.stopping.is_set():
                break
            self._build()
            with self.lock:
                failures = self.failures
            self.poll_wakeup.wait(min(8, 0.4 * 2 ** min(failures, 5)))

    def snapshot(self):
        with self.lock:
            return dict(self.data, host=self.host, model=self.model)


STATE = None


# ----------------------------------------------------------------- HTTP -----
class Handler(PanelHTTPHandler):
    discovery_subnet = None
    discovery_lock = threading.Lock()
    server_version = "onkyo-web/1.1.1"

    def do_GET(self):
        if not self.authorized():
            return
        parsed = urllib.parse.urlparse(self.path)
        language = language_for(urllib.parse.parse_qs(parsed.query), self.headers.get("Cookie"))
        if parsed.path in ("/", "/index.html"):
            self._send(build_html(language), "text/html; charset=utf-8", page_language=language)
        elif parsed.path == "/api/state":
            self._json(STATE.snapshot())
        elif parsed.path == "/api/files":
            self.send_library()
        else:
            self._json({"ok": False, "error": WebError("unknown_endpoint").localized(language)}, 404)

    def do_POST(self):
        if not self.authorized():
            return
        payload = self.json_body()
        if payload is None:
            return
        parsed = urllib.parse.urlparse(self.path)
        language = language_for(urllib.parse.parse_qs(parsed.query), self.headers.get("Cookie"))
        try:
            result = self._dispatch(parsed.path, payload)
        except WebError as exc:
            self._json({"ok": False, "error": exc.localized(language)}, 400)
        except (OSError, ValueError, TypeError) as exc:
            self._json({"ok": False, "error": error_message(exc, language)}, 500)
        else:
            if result is None:
                self._json({"ok": False, "error": WebError("unknown_endpoint").localized(language)}, 404)
                return
            self._json(result)

    def _command(self, payload):
        command = str(payload.get("cmd", "")).strip().upper()
        if not re.fullmatch(r"[A-Z0-9]{3}[0-9A-Z+\-]{0,10}", command):
            raise WebError("invalid_command", WEB_MESSAGES)
        code, requested = command[:3], command[3:]
        setting_format = {
            "PWR": r"0[01]", "AMT": r"0[01]", "MOT": r"0[01]", "RAS": r"0[01]",
            "ZPW": r"0[01]", "ZMT": r"0[01]", "PW3": r"0[01]", "MT3": r"0[01]",
            "MVL": r"[0-9A-F]{2}", "SLI": r"[0-9A-F]{2}", "LMD": r"[0-9A-F]{2}",
            "HDO": r"[0-9A-F]{2}", "DIM": r"[0-9A-F]{2}", "DIF": r"[0-9A-F]{2}",
            "SLZ": r"[0-9A-F]{2}", "SL3": r"[0-9A-F]{2}", "PRS": r"[0-9A-F]{2}",
            "ZVL": r"[0-9A-F]{2}", "VL3": r"[0-9A-F]{2}", "TUN": r"[0-9]{5}",
            "SWL": r"00|[+-][0-9A-F]", "CTL": r"00|[+-][0-9A-F]",
        }.get(code)
        verify = setting_format and re.fullmatch(setting_format, requested)
        link = STATE.cmd_link
        try:
            with link.lock:
                replies = link.send(command)
                matching = [item[3:] for item in replies if item.startswith(code)]
                value = matching[-1] if matching else None
                # Some setters are silent when the value is already in effect.
                # Confirm by reading back the setting, without resending the action.
                if (verify and value != requested) or (requested == "QSTN" and value is None):
                    latest = link.batch([code]).get(code)
                    if latest is not None:
                        value = latest
                        replies.append(code + value)
                if value is not None:
                    STATE.patch([code + value], command_link=link)
        except OSError as exc:
            key = "wake_failed" if command.startswith("PWR") and command != "PWRQSTN" else "receiver_offline"
            raise WebError(key, WEB_MESSAGES) from exc
        if value is None:
            raise WebError("no_reply", WEB_MESSAGES, command=command)
        if verify and value != requested:
            unavailable = {"LMD": "mode_unavailable", "MOT": "music_optimizer_unavailable"}
            if code in unavailable and (value == "N/A" or re.fullmatch(setting_format, value)):
                raise WebError(unavailable[code], WEB_MESSAGES, command=command)
            if not re.fullmatch(setting_format, value):
                key = "command_unavailable" if value == "N/A" else "no_reply"
                raise WebError(key, WEB_MESSAGES, command=command)
            if code == "MVL":
                raise WebError("volume_mismatch", WEB_MESSAGES,
                               actual=int(value, 16), requested=int(requested, 16))
            raise WebError("setting_mismatch", WEB_MESSAGES, actual=value, command=command)
        if value == "N/A" and requested != "QSTN":
            raise WebError("command_unavailable", WEB_MESSAGES, command=command)
        return {"ok": True, "command": command, "replies": replies[-4:]}

    def _dispatch(self, path, payload):
        if path == "/api/command":
            return self._command(payload)
        if path == "/api/host":
            host = str(payload.get("host", "")).strip()
            if not host:
                raise WebError("host_required", WEB_MESSAGES)
            STATE.set_host(host)
            return {"ok": True, "host": host}
        if path == "/api/discover":
            if not self.discovery_lock.acquire(blocking=False):
                raise WebError("discovery_busy", WEB_MESSAGES)
            try:
                devices = discover_devices(STATE.host, self.discovery_subnet)
                return {"ok": True, "devices": devices, "current": STATE.host}
            finally:
                self.discovery_lock.release()
        if path in ("/api/cast", "/api/cast/stop", "/api/cast/refresh"):
            return self._cast(path, payload)
        return None

    def _cast(self, path, payload):
        name, url = payload.get("file"), payload.get("url")
        if path == "/api/cast" and not (name or url):
            raise WebError("no_cast_target", WEB_MESSAGES)
        link = STATE.link
        with STATE.cast_lock:
            renderer = STATE._renderer(link)
            if path == "/api/cast/stop":
                renderer.stop()
                STATE.update_cast({"transport": "STOPPED"}, link)
                return {"ok": True}
            if path == "/api/cast/refresh":
                STATE.update_cast(transport_status(renderer), link)
                return STATE.snapshot()
            if url:
                uri = urllib.parse.urlsplit(url)
                if uri.scheme not in ("http", "https") or not uri.hostname:
                    raise WebError("invalid_stream_url", WEB_MESSAGES)
                mime = MIME.get(os.path.splitext(uri.path)[1].lower(), "audio/mpeg")
                renderer.set_uri(url, os.path.basename(uri.path) or "stream", mime)
                renderer.play(1)
            else:
                push_file(link.host, STATE.media_root, name, HTTP_MEDIA_PORT, renderer=renderer)
            STATE.update_cast({"transport": "TRANSITIONING"}, link)
        STATE.cast_wakeup.set()
        return {"ok": True, "cast": url or name}

# ------------------------------------------------------------------ HTML ----
HTML = r"""<!doctype html>
<html lang="{{lang}}">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<title>Onkyo - {{control_panel}}</title>
<style>
:root{--bg:#0d1117;--card:#161b22;--card2:#1c2430;--line:#2a3441;--tx:#e6edf3;--mut:#8b98a8;--acc:#3fb6f0;--ok:#3fb950;--warn:#d29922;--bad:#f85149}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--tx);font:14px/1.45 system-ui,"Segoe UI",sans-serif}
header{position:sticky;top:0;z-index:5;background:linear-gradient(#0d1117,#0d1117f2);border-bottom:1px solid var(--line);padding:10px 16px;display:flex;gap:14px;flex-wrap:wrap;align-items:center}
h1{font-size:16px;margin:0;font-weight:650;letter-spacing:.2px}
.chips{display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin-left:auto}
.chip{background:var(--card2);border:1px solid var(--line);border-radius:20px;padding:3px 11px;font-size:12px;color:var(--mut)}
.chip b{color:var(--tx);font-weight:600}
.dot{display:inline-block;width:9px;height:9px;border-radius:50%;background:var(--ok);margin-right:6px;box-shadow:0 0 6px #3fb950aa}
.dot.off{background:var(--bad);box-shadow:0 0 6px #f85149aa}
#tabs{display:flex;flex-wrap:wrap;gap:8px;padding:12px 16px 0;max-width:1600px;margin:0 auto}
#tabs > button{font-size:14px;padding:9px 18px}
#tabs > button.on{background:#123a4d;border-color:var(--acc);color:#c9ecff}
main{padding:14px 16px 24px;display:grid;grid-template-columns:repeat(auto-fill,minmax(320px,1fr));gap:14px;max-width:1600px;margin:0 auto}
.card{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:14px;display:flex;flex-direction:column;gap:11px}
.card h2{font-size:12px;text-transform:uppercase;letter-spacing:.09em;color:var(--mut);margin:0;font-weight:650}
.row{display:flex;gap:8px;align-items:center;flex-wrap:wrap}
.row>label{font-size:12px;color:var(--mut);min-width:66px}
button{background:#212b37;color:var(--tx);border:1px solid #334153;border-radius:8px;padding:7px 12px;cursor:pointer;font-size:13px}
button:hover{border-color:var(--acc)}
button.on{background:#123a4d;border-color:var(--acc);color:#c9ecff}
button.ghost{background:transparent}
#btnMusicOptimizer:disabled{color:var(--mut);border-color:#334153;cursor:default}
select,input[type=text],input[type=number]{background:#0f141b;color:var(--tx);border:1px solid #334153;border-radius:8px;padding:7px 9px;font-size:13px;max-width:100%}
input[type=range]{width:100%;accent-color:var(--acc)}
.val{font-variant-numeric:tabular-nums;color:var(--acc);font-weight:600;min-width:64px;text-align:right}
.big{font-size:26px;font-weight:700;font-variant-numeric:tabular-nums}
.mut{color:var(--mut);font-size:12px}
.ok{color:var(--ok)} .bad{color:var(--bad)} .warn{color:var(--warn)}
#sources{display:flex;flex-wrap:wrap;gap:8px}
#sources button{min-width:92px;text-align:center}
#files{display:flex;flex-direction:column;gap:6px;max-height:190px;overflow:auto}
#files .f{display:flex;gap:8px;align-items:center;justify-content:space-between;background:#0f141b;border:1px solid #222c38;border-radius:8px;padding:6px 9px;font-size:12px}
#files .f span{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
pre{background:#0a0e13;border:1px solid #222c38;border-radius:8px;padding:10px;font-size:12px;color:#9fd7a8;white-space:pre-wrap;word-break:break-all;margin:0;max-height:160px;overflow:auto}
#devices .d{display:flex;gap:8px;align-items:center;justify-content:space-between;background:#0f141b;border:1px solid #222c38;border-radius:8px;padding:7px 9px;font-size:12px}
#toast{position:fixed;right:16px;bottom:16px;display:flex;flex-direction:column;gap:8px;z-index:50;max-width:420px}
#toast div{background:#2a1b1b;border:1px solid #6b2b2b;color:#ffd7d7;border-radius:8px;padding:9px 12px;font-size:13px;box-shadow:0 4px 16px #0008}
#toast div.info{background:#16242e;border-color:#2b4a5c;color:#cfe9ff}
.tabpage{display:contents}
.tabpage[hidden]{display:none}
.hint{background:#101821;border:1px dashed #2e3c4d;border-radius:8px;padding:9px 11px;font-size:12px;color:#a9bdd3;line-height:1.5}
.hint b{color:#d8e7f7}
.language-control{margin-left:auto}
#mobilePanel{display:none}
@media (max-width:600px), (max-width:1000px) and (hover:none) and (pointer:coarse){
  body>header, html[data-tab="main"] #tabs, #tab-main>.card{display:none}
  html[data-tab="main"]{overscroll-behavior-y:none}
  button,a{touch-action:manipulation}
  main{
    grid-template-columns:minmax(0,1fr);
    padding: max(14px,env(safe-area-inset-top)) max(12px,env(safe-area-inset-right))
      max(18px,env(safe-area-inset-bottom)) max(12px,env(safe-area-inset-left));
  }
  html[data-tab="main"] main{padding:0}
  #tabs{padding-top:max(12px,env(safe-area-inset-top))}
  #toast{left:12px;right:12px;bottom:max(12px,env(safe-area-inset-bottom));pointer-events:none}
  #mobilePanel{
    --metal:#181b1c;--ink:#f0f3f2;--secondary:#a4afac;--edge:#343c3c;
    --vfd:#a5f4dd;--vfd-dim:#83b3a5;--amber:#ffce8d;
    --side-padding:clamp(16px,5vw,26px);
    display:grid;grid-template-columns:minmax(0,440px);
    grid-template-rows:auto auto minmax(min-content,1fr) auto auto;
    justify-content:center;gap:clamp(6px,1.5dvh,14px);
    min-height:100vh;min-height:100dvh;
    padding:max(16px,env(safe-area-inset-top)) max(var(--side-padding),env(safe-area-inset-right))
      max(10px,env(safe-area-inset-bottom)) max(var(--side-padding),env(safe-area-inset-left));
    color:var(--ink);color-scheme:dark;
    background:
      repeating-linear-gradient(0deg,#fff0 0 2px,#ffffff0d 3px,#fff0 4px) top/100% 100px no-repeat,
      linear-gradient(165deg,#2c3031 0,var(--metal) 118px,#131617 100%);
  }
  #mobilePanel button{font:inherit;color:inherit}
  #mobilePanel :is(button,input,a):focus-visible{outline:2px solid var(--vfd);outline-offset:3px}
  #mobilePanel button:disabled{opacity:.55;cursor:default}
  .mobile-faceplate{display:flex;align-items:center;justify-content:space-between;gap:8px;margin-inline:1px}
  .mobile-faceplate h1{color:#e0e5e4;font-size:30px;font-weight:850;line-height:1;letter-spacing:-.075em}
  .mobile-model,.mobile-caption,.mobile-value,#mobileVolume,#mobileMuted{font-family:ui-monospace,SFMono-Regular,Menlo,monospace}
  .mobile-model{margin-top:5px;color:var(--secondary);font-size:11px;letter-spacing:.13em}
  .mobile-model:empty{display:none}
  #mobileStatus{position:absolute;width:1px;height:1px;padding:0;overflow:hidden;clip-path:inset(50%);white-space:nowrap}
  .mobile-display{
    overflow:hidden;border:1px solid #35413f;border-radius:14px;
    background:radial-gradient(ellipse at 34% 60%,#122a25,#0b1816 70%);
    box-shadow:inset 0 3px 14px #0009,0 1px 0 #ffffff12;
  }
  #mobilePanel .mobile-display-row{
    display:flex;width:100%;min-height:77px;align-items:center;justify-content:space-between;
    gap:12px;padding:12px 18px;border:0;border-radius:0;background:transparent;text-align:left;
  }
  #mobilePanel .mobile-display-row + .mobile-display-row{border-top:1px solid #a5f4dd21}
  #mobilePanel .mobile-display-row:focus-visible{outline-offset:-4px}
  .mobile-display-row>span:first-child{display:grid;gap:3px;min-width:0}
  .mobile-caption{color:var(--secondary);font-size:11px;letter-spacing:.12em;text-transform:uppercase}
  .mobile-display .mobile-caption{color:var(--vfd-dim)}
  .mobile-value{color:var(--vfd);font-size:clamp(17px,5vw,23px);font-weight:500;line-height:1.2;overflow-wrap:anywhere}
  .mobile-chevron{flex:none;width:8px;height:8px;margin-right:3px;border:solid var(--vfd-dim);border-width:0 1.5px 1.5px 0;transform:rotate(45deg)}
  #mobileAudioValue{font-size:clamp(13px,3.8vw,16px)}
  .mobile-refresh{color:var(--vfd-dim);font-size:23px}
  .mobile-dial{
    position:relative;display:grid;place-items:center;place-self:center;
    width:min(100%,clamp(120px,30dvh,250px));aspect-ratio:1;
  }
  .mobile-dial::before{
    content:"";position:absolute;inset:0;border-radius:50%;
    background:conic-gradient(from 224deg,var(--vfd) 0deg var(--angle,0deg),#535e5b var(--angle,0deg) 272deg,transparent 272deg);
    mask-image:repeating-conic-gradient(from 224deg,#000 0 1.25deg,transparent 1.25deg 6.8deg),
      radial-gradient(farthest-side,transparent calc(100% - 11px),#000 calc(100% - 10px) calc(100% - 1px),transparent 100%);
    mask-composite:intersect;
  }
  .mobile-dial-face{
    position:relative;display:grid;place-content:center;justify-items:center;width:82%;aspect-ratio:1;
    border:1px solid #4f5656;border-radius:50%;
    background:radial-gradient(circle at 50% 45%,#272c2d,#1d2223 66%,#111415 100%);
    box-shadow:inset 0 1px 1px #ffffff38,inset 0 -3px 8px #0008,0 12px 20px #0007;
  }
  #mobileVolume{color:var(--vfd);font-size:clamp(43px,15vw,65px);font-weight:450;line-height:1.03;letter-spacing:-.07em;padding-right:.07em}
  #mobileVolume:empty{display:none}
  #mobileMuted{position:absolute;top:73%;color:var(--amber);font-size:10px;font-weight:650;letter-spacing:.12em;text-transform:uppercase}
  .mobile-adjust{display:grid;grid-template-columns:52px minmax(0,1fr) 52px;align-items:center;gap:14px}
  #mobilePanel :is(.mobile-step,#mobileMute,#mobilePickerClose,#mobilePower,.mobile-settings){
    min-height:49px;border:1px solid var(--edge);border-radius:11px;
    background:linear-gradient(#292e2f,#212526);box-shadow:inset 0 1px 0 #ffffff12,0 2px 3px #0003;
  }
  #mobilePanel .mobile-step{font-size:25px;line-height:1}
  #mobileRange{display:block;width:100%;height:44px;margin:0;appearance:none;background:transparent;accent-color:var(--vfd)}
  #mobileRange::-webkit-slider-runnable-track{height:4px;border-radius:4px;background:linear-gradient(to right,var(--vfd) 0 var(--level,0%),#424b4a var(--level,0%) 100%)}
  #mobileRange::-webkit-slider-thumb{width:20px;height:20px;margin-top:-8px;appearance:none;border:1px solid #c0e8df;border-radius:50%;background:#e1efeb}
  #mobileRange::-moz-range-track{height:4px;border-radius:4px;background:#424b4a}
  #mobileRange::-moz-range-progress{height:4px;border-radius:4px;background:var(--vfd)}
  #mobileRange::-moz-range-thumb{width:18px;height:18px;border:1px solid #c0e8df;border-radius:50%;background:#e1efeb}
  #mobileRange:disabled{opacity:.45}
  #mobilePanel #mobileMute{display:flex;align-items:center;justify-content:center;gap:9px;width:100%;font-weight:650}
  #mobilePanel[data-muted] #mobileMute{color:var(--amber);border-color:#936c3c;background:#392d22}
  #mobilePanel[data-muted] #mobileVolume{color:var(--vfd-dim)}
  #mobilePanel :is(#mobilePower,.mobile-settings){
    display:grid;place-items:center;flex:none;width:44px;min-height:44px;padding:0;color:var(--ink);
  }
  #mobilePower{position:relative;margin-inline-start:auto}
  #mobilePower::after{content:"";position:absolute;inset-block-start:5px;inset-inline-end:5px;width:7px;height:7px;border-radius:50%;background:#a4afac}
  #mobilePower[data-status="on"]::after{background:var(--vfd);box-shadow:0 0 11px #8df5d488}
  #mobilePower[data-status="standby"]::after{background:var(--amber)}
  .mobile-power-icon{position:relative;width:17px;height:17px;border:2px solid currentColor;border-top-color:transparent;border-radius:50%}
  .mobile-power-icon::before{content:"";position:absolute;top:-3px;left:calc(50% - 1px);width:2px;height:9px;border-radius:1px;background:currentColor}
  #mobilePicker{
    position:fixed;inset:auto 0 0;width:min(440px,100%);max-width:100%;max-height:85dvh;margin:0 auto;
    padding:14px 18px max(18px,env(safe-area-inset-bottom));overflow:hidden;
    border:1px solid #4c5654;border-radius:24px 24px 0 0;color:var(--ink);background:#1d2223;
    box-shadow:0 -8px 40px #0006;
  }
  #mobilePicker[open]{display:flex;flex-direction:column}
  #mobilePicker::backdrop{background:#060909b8}
  .mobile-picker-heading{display:flex;align-items:center;justify-content:space-between;gap:12px;margin-bottom:12px}
  .mobile-picker-heading h2{margin:0;font-size:21px}
  #mobilePickerTitle:focus{outline:none}
  #mobilePanel #mobilePickerClose{min-height:44px;width:44px;padding:0;font-size:23px}
  #mobileOptions{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:8px;overflow:auto;overscroll-behavior:contain;padding:4px}
  #mobileOptions h3{grid-column:1/-1;margin:8px 0 0;color:var(--secondary);font-size:13px}
  #mobilePanel .mobile-option{
    display:flex;align-items:center;justify-content:space-between;gap:6px;min-height:48px;
    padding:8px 10px;border:1px solid var(--edge);border-radius:9px;background:#242a2b;text-align:left;overflow-wrap:anywhere;
  }
  #mobilePanel .mobile-option>span:first-child{min-width:0}
  #mobilePanel .mobile-option[aria-pressed="true"]{color:var(--vfd);background:#253b35;border-color:#649c8d}

  @media (max-height:620px){
    #mobilePanel{gap:6px}
    .mobile-faceplate h1{font-size:25px}
    #mobilePanel .mobile-display-row{min-height:57px;padding-block:7px}
    .mobile-dial{width:min(100%,clamp(106px,26dvh,166px))}
    #mobileVolume{font-size:clamp(35px,8.5dvh,52px)}
    #mobileMuted{top:77%;font-size:9px}
  }
  @media (orientation:landscape) and (max-height:500px){
    #mobilePanel{
      grid-template:
        "face dial" auto
        "display dial" minmax(min-content,1fr)
        "display mute" auto
        "display adjust" auto
        / repeat(2,minmax(0,350px));
      column-gap:clamp(12px,4vw,36px);
    }
    .mobile-faceplate{grid-area:face}
    .mobile-display{grid-area:display;align-self:center}
    .mobile-dial{grid-area:dial;width:min(100%,clamp(106px,41dvh,166px))}
    .mobile-adjust{grid-area:adjust}
    #mobileMute{grid-area:mute}
  }
}
{{language_style}}
</style>
</head>
<body>
<header>
  <h1 id="receiverTitle">Onkyo</h1>
  <div class="chips">
    <span class="chip"><span class="dot off" id="onDot"></span><b id="onTxt">-</b></span>
    <span class="chip">{{power}} <b id="pwrTxt">-</b></span>
    <span class="chip">{{host}} <b id="hostChip">-</b></span>
    <span class="chip">{{input}} <b id="inTxt">-</b></span>
    <span class="chip">{{active_mode}} <b id="modeTxt">-</b></span>
    <span class="chip">{{volume}} <b id="volTxt">-</b></span>
    <span class="chip">{{cast_status}} <b id="castTxt">-</b></span>
  </div>
</header>

<div id="tabs">
  <button data-tab="main" id="tabBtnMain">{{main_tab}}</button>
  <button data-tab="settings" id="tabBtnSettings">{{settings}}</button>
  <div class="language-control">{{language_control}}</div>
</div>

<main>
  <!-- Main -->
  <div class="tabpage" id="tab-main">
    <section id="mobilePanel" aria-label="Onkyo">
      <div class="mobile-faceplate">
        <div><h1>ONKYO</h1><div class="mobile-model" id="mobileModel"></div></div>
        <span id="mobileStatus" role="status">{{connecting}}</span>
        <button type="button" id="mobilePower" aria-label="{{power}}" aria-describedby="mobileStatus" disabled>
          <span class="mobile-power-icon" aria-hidden="true"></span>
        </button>
        <a class="mobile-settings" href="#settings" aria-label="{{settings}}" title="{{settings}}">
          <svg aria-hidden="true" width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><path d="M4 6h5m4 0h7M4 12h1m4 0h11M4 18h9m4 0h3M11 4v4M7 10v4m8 2v4"/></svg>
        </a>
      </div>
      <div class="mobile-display">
        <button type="button" class="mobile-display-row" id="mobileSource" aria-haspopup="dialog" disabled>
          <span><span class="mobile-caption">{{input}}</span><strong class="mobile-value" id="mobileSourceValue">–</strong></span>
          <span class="mobile-chevron" aria-hidden="true"></span>
        </button>
        <button type="button" class="mobile-display-row" id="mobileMode" aria-haspopup="dialog" disabled>
          <span><span class="mobile-caption">{{listening_mode}}</span><strong class="mobile-value" id="mobileModeValue">–</strong></span>
          <span class="mobile-chevron" aria-hidden="true"></span>
        </button>
        <button type="button" class="mobile-display-row" id="mobileAudio" title="{{refresh_audio}}" disabled>
          <span><span class="mobile-caption">{{audio_signal}}</span><strong class="mobile-value" id="mobileAudioValue" aria-live="polite">–</strong></span>
          <span class="mobile-refresh" aria-hidden="true">↻</span>
        </button>
      </div>
      <div class="mobile-dial">
        <div class="mobile-dial-face">
          <label for="mobileRange" class="mobile-caption">{{volume}}</label>
          <span id="mobileVolume"></span>
          <span id="mobileMuted"></span>
        </div>
      </div>
      <button type="button" id="mobileMute" disabled>
        <svg aria-hidden="true" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><path d="M11 5 6 9H3v6h3l5 4V5ZM16 9l5 6m0-6-5 6"/></svg>
        <span id="mobileMuteLabel">{{mute}}</span>
      </button>
      <div class="mobile-adjust">
        <button type="button" class="mobile-step" id="mobileDown" aria-label="{{volume_down}}" disabled>−</button>
        <input type="range" id="mobileRange" min="0" max="100" step="1" value="0" disabled>
        <button type="button" class="mobile-step" id="mobileUp" aria-label="{{volume_up}}" disabled>+</button>
      </div>
      <dialog id="mobilePicker" aria-labelledby="mobilePickerTitle">
        <div class="mobile-picker-heading">
          <h2 id="mobilePickerTitle" tabindex="-1" autofocus></h2>
          <form method="dialog"><button type="submit" id="mobilePickerClose" aria-label="{{close}}">×</button></form>
        </div>
        <div id="mobileOptions"></div>
      </dialog>
    </section>
    <section class="card">
      <h2>{{main_zone}}</h2>
      <div class="row">
        <button id="btnOn">{{power_on}}</button>
        <button id="btnStandby">{{standby}}</button>
        <button id="btnAllOff" class="ghost">{{all_off}}</button>
        <button id="btnMute">{{mute}}</button>
      </div>
      <div class="row"><label>{{volume}}</label><span class="big" id="volBig">-</span>
        <button id="volDown" class="ghost">−</button><button id="volUp" class="ghost">+</button></div>
      <input type="range" id="volRange" min="0" max="100" step="1">
      <div class="mut" id="displayInfo">-</div>
    </section>

    <section class="card">
      <h2>{{input}}</h2>
      <div id="sources"></div>
      <div class="mut">{{source_hint}}</div>
    </section>

    <section class="card">
      <h2>{{now_playing}}</h2>
      <div class="mut" id="audioInfo">-</div>
      <div class="row"><label for="selMode">{{listening_mode}}</label><select id="selMode"></select></div>
      <div class="row"><button id="btnCinema">{{cinema_filter}}</button>
        <button id="btnMusicOptimizer" type="button" aria-pressed="false" hidden disabled>{{music_optimizer}}</button></div>
      <div class="row"><span class="mut" id="castInfo">-</span></div>
    </section>

    <section class="card">
      <h2>{{dlna_cast}}</h2>
      <div id="files"></div>
      <div class="row"><input type="text" id="castUrl" placeholder="{{stream_url}}" style="flex:1">
        <button id="btnCastUrl">{{cast_url_button}}</button></div>
      <div class="row"><button id="btnCastStop">{{stop}}</button></div>
    </section>
  </div>

  <!-- Settings -->
  <div class="tabpage" id="tab-settings" hidden>
    <section class="card">
      <h2>{{connection}}</h2>
      <div class="row"><span class="dot off" id="connDot"></span><span class="big" id="connStatus">{{connecting}}</span></div>
      <div class="mut" id="lastSeen">-</div>
      <div class="row">
        <input type="text" id="hostInput" placeholder="{{host_placeholder}}" style="flex:1">
        <button id="btnConnect">{{connect}}</button>
      </div>
      <div class="row">
        <button id="btnDiscover">{{discover}}</button>
        <span class="mut" id="discoverInfo"></span>
      </div>
      <div id="devices"></div>
      <div class="mut" id="connHint">{{checking}}</div>
    </section>

    <section class="card">
      <h2>{{network_standby}}</h2>
      <div class="hint">
        {{standby_setup}}<br>
        <b>SETUP → Network → Network Standby → On</b><br>
        {{standby_hint}}
      </div>
    </section>

    <section class="card">
      <h2>{{speaker_levels}}</h2>
      <div class="row"><label>{{subwoofer}}</label><input type="range" id="sub" min="-15" max="12" step="1"><span class="val" id="subTxt">-</span></div>
      <div class="row"><label>{{center}}</label><input type="range" id="center" min="-15" max="12" step="1"><span class="val" id="centerTxt">-</span></div>
      <div class="hint">
        {{speaker_setup}}
        <b>SETUP → Speaker Setup → Level Calibration</b> {{speaker_hint}}
      </div>
    </section>

    <section class="card">
      <h2>{{tone}}</h2>
      <div class="row"><label>{{bass}}</label><input type="range" id="bass" min="-10" max="10" step="1"><span class="val" id="bassTxt">-</span></div>
      <div class="row"><label>{{treble}}</label><input type="range" id="treble" min="-10" max="10" step="1"><span class="val" id="trebleTxt">-</span></div>
      <div class="mut">{{tone_hint}}</div>
    </section>

    <section class="card">
      <h2>{{display_settings}}</h2>
      <div class="row"><label>{{sleep_timer}}</label><select id="selSleep"></select></div>
      <div class="row"><label>{{display}}</label><select id="selDisplay"></select></div>
      <div class="row"><label>{{hdmi_out}}</label><select id="selHdmi"></select></div>
      <div class="row"><button id="btnDimmer">{{dimmer}}</button></div>
    </section>

    <section class="card">
      <h2>{{all_inputs}}</h2>
      <div class="row"><label>{{input}}</label><select id="selInput"></select></div>
      <div class="mut">{{input_hint}}</div>
    </section>

    <section class="card">
      <h2>{{zone_2}}</h2>
      <div class="row"><button id="z2On">{{power_on}}</button><button id="z2Off">{{power_off}}</button><button id="z2Mute">{{mute}}</button></div>
      <div class="row"><label>{{input}}</label><select id="z2Input"></select></div>
      <div class="row"><label>{{volume}}</label><span class="val" id="z2Vol">-</span>
        <button id="z2VolDown" class="ghost">−</button><button id="z2VolUp" class="ghost">+</button></div>
    </section>

    <section class="card">
      <h2>{{zone_3}}</h2>
      <div class="row"><button id="z3On">{{power_on}}</button><button id="z3Off">{{power_off}}</button><button id="z3Mute">{{mute}}</button></div>
      <div class="row"><label>{{input}}</label><select id="z3Input"></select></div>
      <div class="row"><label>{{volume}}</label><span class="val" id="z3Vol">-</span>
        <button id="z3VolDown" class="ghost">−</button><button id="z3VolUp" class="ghost">+</button></div>
    </section>

    <section class="card">
      <h2>{{tuner}}</h2>
      <div class="row"><label>{{frequency}}</label><span class="big" id="tunFreq">-</span></div>
      <div class="row"><button id="tunUp">▲</button><button id="tunDown">▼</button><button id="tunBand">FM/AM</button></div>
      <div class="row"><label>{{preset}}</label><button id="presetDown" class="ghost">−</button><span class="val" id="presetTxt">-</span><button id="presetUp" class="ghost">+</button></div>
      <div class="row"><input type="text" id="directFreq" placeholder="{{frequency_placeholder}}" style="flex:1">
        <button id="btnDirect">{{tune}}</button></div>
    </section>

    <section class="card">
      <h2>{{information}}</h2>
      <div class="mut" id="netInfo">-</div>
    </section>

    <section class="card">
      <h2>{{console}}</h2>
      <div class="row"><input type="text" id="rawCmd" placeholder="{{command_placeholder}}" style="flex:1">
        <button id="btnRaw">{{send}}</button></div>
      <pre id="rawOut">{{ready}}</pre>
    </section>
  </div>
</main>

<div id="toast" role="status"></div>

<script>
{{language_script}}
const locale = document.documentElement.lang;
const relativeTime = new Intl.RelativeTimeFormat(locale, { style: "short" });
const fmFrequency = new Intl.NumberFormat(locale, { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const $ = (id) => document.getElementById(id);
const HEX = (n) => Math.max(0, Math.min(255, n)).toString(16).toUpperCase().padStart(2, "0");

let state = {};
let volumeDragging = false;
let volumeTimer = null;
let volumePending = null;
let volumeSending = null;
let hostTyping = false;

function toast(msg, info) {
  const box = $("toast");
  const el = document.createElement("div");
  if (info) el.className = "info";
  el.textContent = msg;
  box.appendChild(el);
  setTimeout(() => { el.style.opacity = "0"; el.style.transition = "opacity .4s"; }, 4200);
  setTimeout(() => el.remove(), 4800);
}

async function api(path, options = {}, quiet = false) {
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), path === "/api/discover" ? 60000 : 30000);
  try {
    const res = await fetch(path + "?lang=" + locale, { ...options, signal: controller.signal });
    const data = await res.json().catch(() => ({ ok: false, error: {{js:bad_response}} }));
    if (!quiet && (data.ok === false || !res.ok)) toast(data.error || {{js:bad_response}}, true);
    return res.ok ? data : { ...data, ok: false };
  } catch (e) {
    if (!quiet) toast({{js:panel_unreachable}}, true);
    return null;
  } finally {
    clearTimeout(timeout);
  }
}

async function post(path, payload = {}) {
  return await api(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload)
  }) || { ok: false };
}

let receiverQueue = Promise.resolve();
let receiverRevision = 0;
function receiverAction(path, payload) {
  const result = receiverQueue.then(async () => {
    const response = await post(path, payload);
    receiverRevision++;
    load();
    return response;
  });
  receiverQueue = result.catch(() => {});
  return result;
}

function cmd(c) {
  return receiverAction("/api/command", { cmd: c });
}

/* Tabs */
function showTab(name) {
  document.documentElement.dataset.tab = name;
  if (name !== "main" && $("mobilePicker").open) $("mobilePicker").close();
  document.querySelectorAll(".tabpage").forEach((page) => {
    page.hidden = page.id !== "tab-" + name;
  });
  document.querySelectorAll("#tabs > button").forEach((btn) => {
    btn.classList.toggle("on", btn.dataset.tab === name);
  });
  localStorage.setItem("onkyo-tab", name);
  try { history.replaceState(null, "", "#" + name); } catch (e) {}
}
document.querySelectorAll("#tabs > button").forEach((btn) => {
  btn.onclick = () => showTab(btn.dataset.tab);
});
const desiredTab = (location.hash || "").replace("#", "") || localStorage.getItem("onkyo-tab");
showTab(desiredTab === "settings" ? "settings" : "main");
window.addEventListener("hashchange", () => {
  const tab = (location.hash || "").replace("#", "");
  if (tab === "main" || tab === "settings") showTab(tab);
});

/* Sources */
let sourceButtons = [];
function inputLabel(code) {
  return inputItems.find(([value]) => value === code)?.[1] || code;
}

function buildSources() {
  const box = $("sources");
  box.replaceChildren();
  sourceButtons = [];
  inputItems.forEach(([code, label]) => {
    const b = document.createElement("button");
    b.textContent = label;
    b.dataset.code = code;
    b.onclick = () => setInput(code);
    box.appendChild(b);
    sourceButtons.push(b);
  });
}

const selectItems = new WeakMap();
function fillSelect(el, items, current) {
  const want = current === undefined ? el.value : current;
  if (selectItems.get(el) !== items) {
    el.replaceChildren();
    for (const [value, label] of items) {
      const o = document.createElement("option");
      o.value = value; o.textContent = label; el.appendChild(o);
    }
    selectItems.set(el, items);
  }
  if (want !== undefined && want !== null) { el.value = String(want).toUpperCase(); }
}

function renderListeningMode(s) {
  const is686 = /\bTX-NR686\b/i.test(s.model || "");
  const activeCode = s.online && s.power !== "00" ? s.mode || "" : "";
  // IFA reports input, format, sample rate, input channels, mode, then output channels.
  const reportedMode = s.online && s.power !== "00" ? s.audio?.split(",")[4]?.trim() : "";
  const modeName = reportedMode && !/^(?:N\/A|-)$/i.test(reportedMode) ? reportedMode : "";
  const fallbackModes = is686 ? modes686 : modes;
  $("modeTxt").textContent = modeName || fallbackModes[activeCode] || activeCode || "-";

  const select = $("selMode");
  const profile = is686 ? "686" : "legacy";
  if (select.dataset.profile !== profile) {
    select.replaceChildren();
    if (is686) {
      const placeholder = new Option({{js:choose_mode}}, "");
      placeholder.disabled = true;
      select.add(placeholder);
      for (const [code, name] of modeItems686) select.add(new Option(name, code));
      const other = document.createElement("optgroup");
      other.label = {{js:other_modes}};
      for (const [code, name] of otherModeItems686) other.append(new Option(name, code));
      select.append(other);
    } else {
      for (const [code, name] of modeItems) select.add(new Option(name, code));
    }
    select.dataset.profile = profile;
  }
  // Dolby Atmos and DTS:X can share command codes with the selectable upmixers.
  const nativeMode = is686 && /\b(?:Atmos|DTS:X)\b/i.test(modeName);
  select.value = !nativeMode && fallbackModes[activeCode] ? activeCode : "";
}

/* Mobile panel */
const mobilePicker = $("mobilePicker");
let powerSending = false;
let muteSending = false;
let audioRefreshing = false;

function renderMobileAudio(s, active) {
  const [, format, rate, channels] = (s.audio || "").split(",").map((part) => {
    const value = part.trim();
    return /^(?:N\/A|-+)$/i.test(value) ? "" : value;
  });
  const count = channels?.replace(/\s*ch\.?$/i, "");
  const channelLabel = count === "1" ? {{js:audio_one_channel}}
    : count ? {{js:audio_channels}}.replace("{count}", count) : "";
  const details = [format, channelLabel, rate].filter(Boolean).join(" · ");
  const label = !active ? "–" : audioRefreshing ? {{js:checking}} : details || {{js:no_signal}};
  const value = $("mobileAudioValue");
  if (value.textContent !== label) value.textContent = label;
  $("mobileAudio").disabled = !active || audioRefreshing;
}

function renderMobileMute(s, active) {
  const muted = active && s.mute === "01";
  $("mobilePanel").toggleAttribute("data-muted", muted);
  $("mobileMuted").textContent = muted ? {{js:muted}} : "";
  $("mobileMuteLabel").textContent = muted ? {{js:unmute}} : {{js:mute}};
  $("mobileMute").disabled = muteSending || !active || !["00", "01"].includes(s.mute);
}

function renderMobile(s) {
  const active = s.online && s.power === "01";
  const standby = s.online && s.power === "00";
  const power = $("mobilePower");
  power.dataset.status = active ? "on" : standby ? "standby" : "";
  const status = $("mobileStatus");
  const label = active ? {{js:powered_on}} : standby ? {{js:standby}}
    : s.online ? {{js:online}} : {{js:offline}};
  if (status.textContent !== label) status.textContent = label;
  power.disabled = powerSending || !(active || standby);
  power.setAttribute("aria-label", active ? {{js:enter_standby}} : standby ? {{js:turn_on}} : {{js:power}});
  $("mobileModel").textContent = (s.model || "").replace(/^Onkyo\s*/i, "");
  $("mobileSourceValue").textContent = active && s.input ? inputLabel(s.input) : "–";
  $("mobileModeValue").textContent = active && $("modeTxt").textContent !== "-" ? $("modeTxt").textContent : "–";
  $("mobileSource").disabled = !active;
  $("mobileMode").disabled = !active;
  renderMobileAudio(s, active);
  const volumeAvailable = active && s.volume != null;
  for (const id of ["mobileRange", "mobileDown", "mobileUp"]) $(id).disabled = !volumeAvailable;
  if (!volumeAvailable) showMobileVolume(null);
  renderMobileMute(s, active);
  if (mobilePicker.open) {
    if (!active || mobilePicker.dataset.profile !== $("selMode").dataset.profile) {
      mobilePicker.close();
    } else {
      const current = mobilePicker.dataset.kind === "source" ? s.input : $("selMode").value;
      for (const option of $("mobileOptions").children) {
        if (option.dataset.code) markMobileOption(option, current);
      }
    }
  }
}

function markMobileOption(option, current) {
  const selected = option.dataset.code === current;
  option.setAttribute("aria-pressed", String(selected));
  option.lastElementChild.textContent = selected ? "✓" : "";
}

function openMobilePicker(kind) {
  const source = kind === "source";
  const select = $("selMode");
  const current = source ? state.input : select.value;
  const options = $("mobileOptions");
  mobilePicker.dataset.kind = kind;
  mobilePicker.dataset.profile = select.dataset.profile;
  $("mobilePickerTitle").textContent = source ? {{js:input}} : {{js:listening_mode}};
  options.replaceChildren();

  function addOption(code, name) {
    const option = document.createElement("button");
    const label = document.createElement("span");
    const mark = document.createElement("span");
    option.type = "button";
    option.className = "mobile-option";
    option.dataset.code = code;
    label.textContent = name;
    mark.setAttribute("aria-hidden", "true");
    option.append(label, mark);
    markMobileOption(option, current);
    option.onclick = () => {
      mobilePicker.close();
      if (source) return setInput(code);
      return setListeningMode(code);
    };
    options.appendChild(option);
  }

  if (source) {
    for (const [code, name] of inputItems) addOption(code, name);
  } else {
    for (const item of select.children) {
      if (item.tagName === "OPTGROUP") {
        const heading = document.createElement("h3");
        heading.textContent = item.label;
        options.appendChild(heading);
        for (const option of item.children) addOption(option.value, option.textContent);
      } else if (item.value && !item.disabled) {
        addOption(item.value, item.textContent);
      }
    }
  }
  mobilePicker.showModal();
  options.querySelector('[aria-pressed="true"]')?.scrollIntoView({ block: "nearest" });
}

$("mobileSource").onclick = () => openMobilePicker("source");
$("mobileMode").onclick = () => openMobilePicker("mode");
$("mobileAudio").onclick = async () => {
  audioRefreshing = true;
  renderMobileAudio(state, true);
  try {
    await cmd("IFAQSTN");
  } finally {
    audioRefreshing = false;
    renderMobileAudio(state, state.online && state.power === "01");
  }
};
mobilePicker.onclick = (event) => {
  if (event.target !== mobilePicker) return;
  const rect = mobilePicker.getBoundingClientRect();
  if (event.clientX < rect.left || event.clientX > rect.right
      || event.clientY < rect.top || event.clientY > rect.bottom) mobilePicker.close();
};
window.addEventListener("resize", () => {
  if (mobilePicker.open && !$("mobilePanel").getClientRects().length) mobilePicker.close();
});

function ago(ts) {
  if (!ts) return {{js:no_data}};
  const sec = Math.max(0, Math.round(Date.now() / 1000 - ts));
  if (sec < 3) return {{js:just_now}};
  if (sec < 60) return relativeTime.format(-sec, "second");
  return relativeTime.format(-Math.round(sec / 60), "minute");
}

function render(s) {
  state = s;
  const model = s.model;
  const is686 = /\bTX-NR686\b/i.test(model || "");
  const sources = is686 ? inputItems686 : defaultInputItems;
  if (inputItems !== sources) {
    inputItems = sources;
    buildSources();
  }
  const name = !model ? "Onkyo" : /^Onkyo\b/i.test(model) ? model : "Onkyo " + model;
  $("receiverTitle").textContent = name;
  document.title = name + " - " + {{js:control_panel}};
  const online = !!s.online;
  $("onDot").className = "dot" + (online ? "" : " off");
  $("onTxt").textContent = online ? {{js:online}} : {{js:offline}};
  $("connDot").className = "dot" + (online ? "" : " off");
  $("connStatus").textContent = online ? {{js:online}} : {{js:no_connection}};
  $("connStatus").className = "big " + (online ? "ok" : "bad");
  $("lastSeen").textContent = {{js:last_response}} + ": " + ago(s.last_seen) + "   (" + {{js:host}} + " " + (s.host || "-") + ")";
  $("pwrTxt").textContent = online
    ? (s.power === "01" ? {{js:power_on}} : (s.power === "00" ? {{js:standby}} : "?"))
    : {{js:offline}};
  $("hostChip").textContent = s.host || "-";
  if (!hostTyping) $("hostInput").value = s.host || "";
  $("inTxt").textContent = s.input ? inputLabel(s.input) : "-";
  renderListeningMode(s);
  if (!volumeDragging && volumeSending === null && volumePending === null) {
    showVolume(s.volume);
  }
  renderMobile(s);
  if (s.bass != null) { $("bass").value = s.bass; $("bassTxt").textContent = (s.bass > 0 ? "+" : "") + s.bass + " dB"; }
  if (s.treble != null) { $("treble").value = s.treble; $("trebleTxt").textContent = (s.treble > 0 ? "+" : "") + s.treble + " dB"; }
  if (s.sub_level != null) { $("sub").value = s.sub_level; $("subTxt").textContent = (s.sub_level > 0 ? "+" : "") + s.sub_level + " dB"; }
  if (s.center_level != null) { $("center").value = s.center_level; $("centerTxt").textContent = (s.center_level > 0 ? "+" : "") + s.center_level + " dB"; }
  $("btnMute").className = s.mute === "01" ? "on" : "";
  $("btnCinema").className = s.cinema_filter === "01" ? "on" : "";
  const musicOptimizer = $("btnMusicOptimizer");
  const optimizerKnown = ["00", "01"].includes(s.music_optimizer);
  const optimizerOn = s.music_optimizer === "01";
  musicOptimizer.hidden = !optimizerKnown && !is686;
  musicOptimizer.disabled = !online || s.power !== "01" || !optimizerKnown;
  musicOptimizer.classList.toggle("on", optimizerOn && !musicOptimizer.disabled);
  musicOptimizer.setAttribute("aria-pressed", String(optimizerOn && !musicOptimizer.disabled));
  sourceButtons.forEach((b) => b.classList.toggle("on", b.dataset.code === s.input));
  fillSelect($("selInput"), inputItems, s.input);
  fillSelect($("selHdmi"), hdmiItems, s.hdmi_out);
  fillSelect($("selSleep"), sleepItems, sleepKey(s.sleep));
  fillSelect($("selDisplay"), displayItems, s.display_mode);
  $("audioInfo").textContent = "Audio: " + (s.audio || {{js:no_signal}});
  $("displayInfo").textContent = "Audio: " + (s.audio || {{js:no_signal}});
  $("z2Vol").textContent = s.z2 && s.z2.volume && s.z2.volume !== "N/A" ? parseInt(s.z2.volume, 16) : "n/a";
  $("z3Vol").textContent = s.z3 && s.z3.volume && s.z3.volume !== "N/A" ? parseInt(s.z3.volume, 16) : "n/a";
  fillSelect($("z2Input"), inputItems, s.z2 && s.z2.input);
  fillSelect($("z3Input"), inputItems, s.z3 && s.z3.input);
  $("tunFreq").textContent = fmtFreq(s.tuner);
  $("presetTxt").textContent = s.preset && s.preset !== "00" ? parseInt(s.preset, 16) : "-";
  if (s.cast) {
    const transport = transportStates[s.cast.transport] || s.cast.transport || "-";
    $("castTxt").textContent = transport;
    $("castInfo").textContent = s.cast.rel ? transport + " " + s.cast.rel + " / " + s.cast.duration : "-";
  }
  $("netInfo").textContent = {{js:host}} + ": " + (s.host || "-") + "   ·   " + {{js:status}} + ": " + (online ? {{js:online}} : {{js:offline}})
    + "   ·   eISCP 60128, UPnP 8888";
  if (!online) {
    $("connHint").className = "mut warn";
    $("connHint").textContent =
      {{js:connection_hint}};
  } else {
    $("connHint").className = "mut ok";
    $("connHint").textContent = {{js:connection_active}};
  }
}

let fileSignature = "";
function renderFiles(files) {
  const signature = JSON.stringify(files);
  if (fileSignature === signature) return;
  fileSignature = signature;
  const filesEl = $("files");
  filesEl.replaceChildren();
  if (!files.length) {
    const empty = document.createElement("div");
    empty.className = "mut";
    empty.textContent = {{js:no_files}};
    filesEl.appendChild(empty);
  }
  files.forEach((f) => {
    const d = document.createElement("div"); d.className = "f";
    const sp = document.createElement("span"); sp.textContent = f;
    const b = document.createElement("button"); b.textContent = {{js:cast}}; b.onclick = () => cast(f);
    d.appendChild(sp); d.appendChild(b); filesEl.appendChild(d);
  });
}

async function loadFiles() {
  if (!document.hidden) {
    const files = await api("/api/files", {}, true);
    if (Array.isArray(files)) renderFiles(files);
  }
  setTimeout(loadFiles, 10000);
}

function sleepKey(v) {
  if (!v || v === "00" || v === "OFF") return "OFF";
  return ["1E", "3C", "5A"].includes(v) ? v : "OFF";
}
function toneFmt(v) {
  v = Math.trunc(Number(v) || 0);
  if (v === 0) return "00";
  return (v > 0 ? "+" : "-") + Math.abs(v).toString(16).toUpperCase();
}
function fmtFreq(f) {
  if (!f || f === "N/A") return "-";
  const n = parseInt(f, 10);
  if (!isFinite(n)) return f;
  if (n >= 8750) return fmFrequency.format(n / 100) + " MHz FM";
  return n + " kHz AM";
}

let stateTimer = null;
let loading = false;
let reloadQueued = false;
async function load() {
  clearTimeout(stateTimer);
  if (loading) {
    reloadQueued = true;
    return;
  }
  loading = true;
  try {
    if (!document.hidden) {
      const revision = receiverRevision;
      const snapshot = await api("/api/state", {}, true);
      if (revision !== receiverRevision) return;
      if (snapshot && typeof snapshot.online === "boolean") {
        render(snapshot);
      } else {
        render({ ...state, online: false, ok: false });
      }
    }
  } finally {
    loading = false;
    const delay = reloadQueued ? 0 : document.hidden ? 10000 : 1000;
    reloadQueued = false;
    stateTimer = setTimeout(load, delay);
  }
}
document.addEventListener("visibilitychange", () => { if (!document.hidden) load(); });

async function cast(f) {
  const r = await post("/api/cast", { file: f });
  if (r.ok) { toast({{js:casting_file}} + ": " + f, true); load(); }
}

/* Volume */
function showMobileVolume(value) {
  $("mobileRange").value = value ?? 0;
  $("mobileVolume").textContent = value ?? "";
  const style = $("mobilePanel").style;
  style.setProperty("--level", (value ?? 0) + "%");
  style.setProperty("--angle", (value ?? 0) * 2.72 + "deg");
}

function showVolume(value) {
  $("volBig").textContent = value ?? "-";
  $("volTxt").textContent = value ?? "-";
  $("volRange").value = value ?? 0;
  showMobileVolume(value);
}

function queueVolume(value) {
  showVolume(value);
  volumePending = value === volumeSending ? null : value;
  if (!volumeTimer) volumeTimer = setTimeout(sendVolume, 110);
}

function finishVolumeEdit() {
  volumeDragging = false;
  return sendVolume();
}

for (const id of ["volRange", "mobileRange"]) {
  const range = $(id);
  range.addEventListener("input", () => {
    volumeDragging = true;
    queueVolume(range.valueAsNumber);
  });
  range.addEventListener("change", finishVolumeEdit);
  range.addEventListener("pointercancel", finishVolumeEdit);
}

function stepMobileVolume(delta) {
  const range = $("mobileRange");
  const current = range.valueAsNumber;
  const next = Math.min(Number(range.max), Math.max(Number(range.min), current + delta));
  if (next !== current) queueVolume(next);
}

$("mobileDown").onclick = () => stepMobileVolume(-1);
$("mobileUp").onclick = () => stepMobileVolume(1);
async function sendVolume() {
  clearTimeout(volumeTimer);
  volumeTimer = null;
  if (volumeSending !== null || volumePending === null) return;
  volumeSending = volumePending;
  volumePending = null;
  try {
    await cmd("MVL" + HEX(volumeSending));
  } finally {
    volumeSending = null;
    if (volumePending !== null) sendVolume();
  }
}

$("btnOn").onclick = () => cmd("PWR01");
$("btnStandby").onclick = () => cmd("PWR00");
$("btnAllOff").onclick = () => cmd("PWRALL");
$("mobilePower").onclick = async () => {
  const button = $("mobilePower");
  if (button.disabled) return;
  const power = state.power === "01" ? "00" : "01";
  powerSending = true;
  button.disabled = true;
  try {
    const result = await cmd("PWR" + power);
    if (result.ok) render({ ...state, power, audio: null });
  } finally {
    powerSending = false;
    renderMobile(state);
  }
};
$("volUp").onclick = () => cmd("MVLUP");
$("volDown").onclick = () => cmd("MVLDOWN");
function toggleMute() {
  return cmd(state.mute === "01" ? "AMT00" : "AMT01");
}
$("btnMute").onclick = toggleMute;
$("mobileMute").onclick = async () => {
  muteSending = true;
  $("mobileMute").disabled = true;
  try {
    const result = await toggleMute();
    const confirmed = result.replies?.filter((reply) => /^AMT0[01]$/.test(reply)).at(-1);
    if (confirmed) state.mute = confirmed.slice(3);
  } finally {
    muteSending = false;
    renderMobileMute(state, state.online && state.power === "01");
  }
};
function setInput(code) {
  return cmd("SLI" + code);
}
async function setListeningMode(code) {
  const result = await cmd("LMD" + code);
  if (!result.ok) renderListeningMode(state);
  return result;
}
$("selInput").onchange = (e) => setInput(e.target.value);
$("selMode").onchange = (e) => setListeningMode(e.target.value);
$("selHdmi").onchange = (e) => cmd("HDO" + e.target.value);
$("btnCinema").onclick = () => cmd(state.cinema_filter === "01" ? "RAS00" : "RAS01");
$("btnMusicOptimizer").onclick = () => cmd(state.music_optimizer === "01" ? "MOT00" : "MOT01");
$("btnDimmer").onclick = () => cmd("DIM" + (state.dimmer === "00" ? "01" : "00"));
$("bass").onchange = (e) => cmd("TFRB" + toneFmt(e.target.value));
$("treble").onchange = (e) => cmd("TFRT" + toneFmt(e.target.value));
$("sub").onchange = (e) => cmd("SWL" + toneFmt(e.target.value));
$("center").onchange = (e) => cmd("CTL" + toneFmt(e.target.value));
$("selSleep").onchange = (e) => cmd("SLP" + e.target.value);
$("selDisplay").onchange = (e) => cmd("DIF" + e.target.value);
$("z2On").onclick = () => cmd("ZPW01");
$("z2Off").onclick = () => cmd("ZPW00");
$("z2Mute").onclick = () => cmd("ZMTTG");
$("z2Input").onchange = (e) => cmd("SLZ" + e.target.value);
$("z2VolUp").onclick = () => cmd("ZVLUP");
$("z2VolDown").onclick = () => cmd("ZVLDOWN");
$("z3On").onclick = () => cmd("PW301");
$("z3Off").onclick = () => cmd("PW300");
$("z3Mute").onclick = () => cmd("MT3TG");
$("z3Input").onchange = (e) => cmd("SL3" + e.target.value);
$("z3VolUp").onclick = () => cmd("VL3UP");
$("z3VolDown").onclick = () => cmd("VL3DOWN");
$("tunUp").onclick = () => cmd("TUNUP");
$("tunDown").onclick = () => cmd("TUNDOWN");
$("tunBand").onclick = () => cmd("TUNBAND");
$("presetUp").onclick = () => cmd("PRSUP");
$("presetDown").onclick = () => cmd("PRSDOWN");
$("btnDirect").onclick = async () => {
  const v = ($("directFreq").value || "").replace(/[^0-9]/g, "").padStart(5, "0").slice(0, 5);
  await cmd("TUNDIRECT");
  for (const ch of v) await cmd("TUN" + ch);
};
$("btnCastUrl").onclick = async () => {
  const u = $("castUrl").value.trim();
  if (!u) return;
  const r = await post("/api/cast", { url: u });
  if (r.ok) { toast({{js:stream_started}}, true); load(); }
};
$("btnCastStop").onclick = async () => { await post("/api/cast/stop"); load(); };
$("btnRaw").onclick = async () => {
  const r = await cmd($("rawCmd").value.trim());
  $("rawOut").textContent = JSON.stringify(r, null, 1);
};
$("rawCmd").addEventListener("keydown", (e) => { if (e.key === "Enter") $("btnRaw").click(); });

/* Connection and discovery */
$("hostInput").addEventListener("input", () => { hostTyping = true; });
$("hostInput").addEventListener("blur", () => { hostTyping = false; });
$("btnConnect").onclick = async () => {
  const host = $("hostInput").value.trim();
  if (!host) return;
  const r = await receiverAction("/api/host", { host });
  if (r.ok) { hostTyping = false; toast({{js:host_set}} + ": " + r.host, true); }
};
$("btnDiscover").onclick = async () => {
  $("discoverInfo").textContent = {{js:searching}};
  const box = $("devices"); box.innerHTML = "";
  const r = await post("/api/discover");
  $("discoverInfo").textContent = "";
  if (!r.ok) return;
  const devices = r.devices || [];
  if (!devices.length) { toast({{js:none_found}}, true); return; }
  devices.forEach((d) => {
    const row = document.createElement("div"); row.className = "d";
    const left = document.createElement("span");
    const name = document.createElement("b");
    name.textContent = d.friendly || d.model || {{js:device}};
    left.append(name, document.createElement("br"), d.ip || "");
    const b = document.createElement("button");
    b.textContent = d.ip === r.current ? {{js:current}} : {{js:use}};
    b.disabled = d.ip === r.current;
    b.onclick = async () => {
      const h = await receiverAction("/api/host", { host: d.ip });
      if (h.ok) toast({{js:host_changed}} + ": " + d.ip, true);
    };
    row.appendChild(left); row.appendChild(b); box.appendChild(row);
  });
  toast({{js:receivers_found}} + ": " + devices.length, true);
};

const inputs = "__INPUTS__";
const modes = "__MODES__";
const defaultInputItems = Object.entries(inputs);
const inputItems686 = defaultInputItems.flatMap(([code, label]) => {
  if (code === "00") return [];
  if (code === "23") return [["12", "TV"], ["23", "CD"]];
  return [[code, label]];
});
let inputItems = defaultInputItems;
const modeItems = Object.entries(modes);
const modeItems686 = __MODES_686__;
const otherModeItems686 = __OTHER_MODES_686__;
const modes686 = Object.fromEntries([...modeItems686, ...otherModeItems686]);
const hdmiItems = __HDMI__;
const sleepItems = __SLEEP__;
const displayItems = __DISPLAY__;
const transportStates = __TRANSPORT__;

buildSources();
load(); loadFiles();
</script>
</body>
</html>
"""


def build_html(language=DEFAULT_LANGUAGE):
    html = render_page(HTML, language, WEB_MESSAGES)
    html = html.replace('"__INPUTS__"', js_data(INPUTS))
    html = html.replace('"__MODES__"', js_data(MODES))
    html = html.replace("__MODES_686__", js_data(list(NR686_MODES.items())))
    html = html.replace("__OTHER_MODES_686__", js_data(list(NR686_OTHER_MODES.items())))
    for token, options in (("__HDMI__", HDMI_OUT), ("__SLEEP__", SLEEP_CHOICES),
                           ("__DISPLAY__", DISPLAY_CHOICES)):
        html = html.replace(token, js_data([(code, translate(labels, language))
                                           for code, labels in options.items()]))
    html = html.replace("__TRANSPORT__", js_data({
        code: translate(labels, language) for code, labels in TRANSPORT_STATES.items()
    }))
    return html


def main():
    global STATE, MEDIA_ROOT, HTTP_MEDIA_PORT
    parser = argparse.ArgumentParser(description="Web control panel for Onkyo receivers")
    parser.add_argument("--host", help="explicit receiver override")
    parser.add_argument("--default-host", default=DEFAULT_HOST, help="receiver fallback when no host is saved")
    parser.add_argument("--media", default=os.getcwd())
    parser.add_argument("--ui-port", type=int, default=HTTP_UI_PORT)
    parser.add_argument("--media-port", type=int, default=HTTP_MEDIA_PORT)
    parser.add_argument("--bind", help="web panel listening address (default: 127.0.0.1)")
    parser.add_argument("--media-bind", help="media listening address (defaults to explicit --bind or 0.0.0.0)")
    parser.add_argument("--discovery-network", type=discovery_network, help="IPv4 subnet for discovery fallback")
    args = parser.parse_args()

    saved_host = load_config().get("host")
    host = args.host or (saved_host if isinstance(saved_host, str) else None) or args.default_host
    HTTP_MEDIA_PORT = args.media_port
    MEDIA_ROOT = os.path.abspath(args.media)
    if not os.path.isdir(MEDIA_ROOT):
        sys.exit(f"Not a folder: {MEDIA_ROOT}")

    Handler.library = MediaLibrary(MEDIA_ROOT)
    Handler.discovery_subnet = args.discovery_network
    ui_bind = args.bind or "127.0.0.1"
    media_bind = args.media_bind or args.bind or "0.0.0.0"
    media_server = start_http_server(MEDIA_ROOT, media_bind, args.media_port)
    HTTP_MEDIA_PORT = media_server.server_port
    STATE = StateStore(host, MEDIA_ROOT)

    server = ThreadingHTTPServer((ui_bind, args.ui_port), Handler)
    panel_address = "127.0.0.1" if ui_bind == "0.0.0.0" else ui_bind
    print(f"Receiver: {host}")
    print(f"Panel: http://{panel_address}:{server.server_port}/ (bind: {ui_bind})")
    print(f"DLNA media server: {media_bind}:{HTTP_MEDIA_PORT}")
    print(f"Media folder: {MEDIA_ROOT}")
    print("Ctrl+C to stop.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        server.server_close()
        STATE.close()
        media_server.shutdown()
        media_server.server_close()


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        pass
    main()
