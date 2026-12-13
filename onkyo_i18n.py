"""Language selection and rendering shared by the two web interfaces."""

import html
import json
import re
from http.cookies import CookieError, SimpleCookie

DEFAULT_LANGUAGE = "en"
LANGUAGES = ("en", "pl", "fr")
LANGUAGE_COOKIE = "onkyo_language"

MESSAGES = {
    "language": ("Language", "Język", "Langue"),
    "connecting": ("Connecting…", "Łączenie…", "Connexion…"),
    "volume": ("Volume", "Głośność", "Volume"),
    "host": ("Host", "Host", "Hôte"),
    "power": ("Power", "Zasilanie", "Alimentation"),
    "power_on": ("On", "Włącz", "Marche"),
    "standby": ("Standby", "Tryb czuwania", "Veille"),
    "online": ("Online", "Połączono", "En ligne"),
    "offline": ("Offline", "Brak połączenia", "Hors ligne"),
    "cast": ("Cast", "Prześlij", "Diffuser"),
    "stop": ("Stop", "Zatrzymaj", "Arrêter"),
    "no_files": (
        "No audio files in this folder.",
        "Brak plików audio w tym folderze.",
        "Aucun fichier audio dans ce dossier.",
    ),
    "panel_unreachable": (
        "Could not reach the web panel.",
        "Brak połączenia z panelem.",
        "Impossible de joindre le panneau.",
    ),
    "bad_response": (
        "Invalid server response.",
        "Nieprawidłowa odpowiedź serwera.",
        "Réponse du serveur invalide.",
    ),
    "unknown_endpoint": ("Unknown endpoint.", "Nieznany punkt końcowy.", "Point d’accès inconnu."),
    "request_failed": (
        "The request failed ({detail}).",
        "Żądanie nie powiodło się ({detail}).",
        "La requête a échoué ({detail}).",
    ),
    "file_not_found": (
        "file not found: {name}",
        "Nie znaleziono pliku: {name}",
        "Fichier introuvable : {name}",
    ),
    "invalid_file_path": (
        "invalid file path: {name}",
        "Nieprawidłowa ścieżka do pliku: {name}",
        "Chemin de fichier invalide : {name}",
    ),
    "invalid_volume": (
        "Volume must be an integer.",
        "Głośność musi być liczbą całkowitą.",
        "Le volume doit être un nombre entier.",
    ),
    "receiver_unreachable": (
        "Receiver unreachable ({detail}).",
        "Amplituner jest nieosiągalny ({detail}).",
        "Ampli-tuner inaccessible ({detail}).",
    ),
    "upnp_error": (
        "UPnP error {code}: {detail}",
        "Błąd UPnP {code}: {detail}",
        "Erreur UPnP {code} : {detail}",
    ),
    "missing_service": (
        "service {service} not found on renderer",
        "Nie znaleziono usługi {service} na odtwarzaczu.",
        "Service {service} introuvable sur le lecteur.",
    ),
}

TRANSPORT_STATES = {
    "PLAYING": ("Playing", "Odtwarzanie", "Lecture en cours"),
    "STOPPED": ("Stopped", "Zatrzymano", "À l’arrêt"),
    "PAUSED_PLAYBACK": ("Paused", "Wstrzymano", "En pause"),
    "PAUSED_RECORDING": ("Recording paused", "Wstrzymano nagrywanie", "Enregistrement en pause"),
    "RECORDING": ("Recording", "Nagrywanie", "Enregistrement en cours"),
    "TRANSITIONING": ("Loading", "Ładowanie", "Chargement"),
    "NO_MEDIA_PRESENT": ("No media", "Brak multimediów", "Aucun média"),
    "OFFLINE": MESSAGES["offline"],
}


def language_for(query, cookie_header):
    requested = query.get("lang", [""])[0]
    if requested in LANGUAGES:
        return requested
    cookies = SimpleCookie()
    try:
        cookies.load(cookie_header or "")
    except CookieError:
        return DEFAULT_LANGUAGE
    saved = cookies.get(LANGUAGE_COOKIE)
    return saved.value if saved and saved.value in LANGUAGES else DEFAULT_LANGUAGE


def language_cookie(language):
    return f"{LANGUAGE_COOKIE}={language}; Path=/; Max-Age=31536000; SameSite=Lax"


def translate(labels, language):
    return labels[LANGUAGES.index(language)]


def js_data(value):
    # Prevent a literal closing script tag when embedding JSON in HTML.
    return json.dumps(value, ensure_ascii=False).replace("<", "\\u003c")


LANGUAGE_CONTROL = """<div class="language-segments" role="group" aria-label="{{language}}">
  <button type="button" data-language="en" lang="en" aria-label="English" aria-pressed="{{active_en}}">EN</button>
  <button type="button" data-language="pl" lang="pl" aria-label="Polski" aria-pressed="{{active_pl}}">PL</button>
  <button type="button" data-language="fr" lang="fr" aria-label="Français" aria-pressed="{{active_fr}}">FR</button>
</div>"""

LANGUAGE_STYLE = """
  .language-segments {
    display: inline-grid; grid-auto-flow: column; grid-auto-columns: 1fr; gap: 2px;
    padding: 3px; border: 1px solid #334153; border-radius: 9px; background: #0f141b;
  }
  .language-segments button {
    margin: 0; padding: 6px 10px; min-height: 32px; border: 1px solid transparent;
    border-radius: 6px; background: transparent; color: #b7c5d6; font: 600 12px system-ui, sans-serif;
  }
  .language-segments button:hover { background: #212b37; color: #e6edf3; }
  .language-segments button[aria-pressed="true"] {
    background: #123a4d; border-color: var(--acc, #69a6ff); color: #e6edf3;
  }
  .language-segments button:focus-visible { outline: 2px solid #e6edf3; outline-offset: -2px; }
"""

LANGUAGE_SCRIPT = """document.querySelectorAll(".language-segments button").forEach((button) => {
  button.onclick = () => {
    const url = new URL(location.href);
    url.searchParams.set("lang", button.dataset.language);
    location.href = url.href;
  };
});"""


def render_page(template, language, messages):
    template = template.replace("{{language_control}}", LANGUAGE_CONTROL)
    template = template.replace("{{language_style}}", LANGUAGE_STYLE)
    template = template.replace("{{language_script}}", LANGUAGE_SCRIPT)
    catalog = {**MESSAGES, **messages}

    def substitute(match):
        key = match[2]
        if key == "lang":
            return language
        if key.startswith("active_"):
            return "true" if key == f"active_{language}" else "false"
        value = translate(catalog[key], language)
        return js_data(value) if match[1] else html.escape(value)

    return re.sub(r"\{\{(js:)?(\w+)\}\}", substitute, template)


class WebError(RuntimeError):
    def __init__(self, key, messages=MESSAGES, **values):
        self.labels = messages[key]
        self.values = values
        super().__init__(self.localized("en"))

    def localized(self, language):
        return translate(self.labels, language).format(**self.values)


def error_message(exc, language):
    if not isinstance(exc, WebError):
        exc = WebError("request_failed", detail=str(exc))
    return exc.localized(language)
