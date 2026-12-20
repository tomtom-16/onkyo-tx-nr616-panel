#!/usr/bin/env python3
"""
onkyo_cast.py - "cast" audio to an Onkyo TX-NR616 (DLNA Digital Media Renderer)
just like you would to a Chromecast, but using the receiver's built-in UPnP/DLNA
DMR interface + eISCP control protocol.

No hacking, no firmware modification: the receiver already accepts pushed streams.
This script serves a local file (or a URL) and pushes it to the DMR.

Usage examples:
  python onkyo_cast.py status
  python onkyo_cast.py play "C:\\Music\\track.flac"
  python onkyo_cast.py play "C:\\Music\\track.mp3" --duration 30
  python onkyo_cast.py play-url "http://icecast.example/stream.mp3"
  python onkyo_cast.py ui --media "C:\\Music"
  python onkyo_cast.py volume 35
  python onkyo_cast.py mute on
  python onkyo_cast.py input NET

Verified on TX-NR616 (firmware 2012):
  SetAVTransportURI + Play + Stop work; Pause and Seek are NOT implemented by
  this DMR (UPnP returns an error).

Requires Python 3.8+ (standard library only).
"""

import argparse
import base64
import hashlib
import hmac
import ipaddress
import json
import mimetypes
import os
import re
import socket
import select
import struct
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from html import unescape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from xml.sax.saxutils import escape

from onkyo_i18n import (
    DEFAULT_LANGUAGE,
    TRANSPORT_STATES,
    WebError,
    error_message,
    js_data,
    language_cookie,
    language_for,
    render_page,
    translate,
)

DEFAULT_HOST = "192.168.1.34"
DEFAULT_HTTP_PORT = 8765
UPNP_PORT = 8888
EISCP_PORT = 60128

SERVICES = {
    "AVTransport": "urn:schemas-upnp-org:service:AVTransport:1",
    "RenderingControl": "urn:schemas-upnp-org:service:RenderingControl:1",
    "ConnectionManager": "urn:schemas-upnp-org:service:ConnectionManager:1",
}

INPUTS = {
    "BD/DVD": "10", "BD": "10", "DVD": "10",
    "CBL/SAT": "01", "SAT": "01", "VIDEO2": "01",
    "GAME": "02", "VIDEO3": "02",
    "AUX": "03",
    "PC": "05",
    "STRM BOX": "11",
    "TV": "12",
    "TAPE": "20",
    "PHONO": "22",
    "CD": "23", "TV/CD": "23",
    "FM": "24",
    "AM": "25",
    "MUSIC SERVER": "27", "DLNA": "27",
    "INTERNET RADIO": "28", "IRADIO": "28",
    "USB": "29",
    "NET": "2B", "NETWORK": "2B",
    "AIRPLAY": "2D",
    "BLUETOOTH": "2E",
    "MULTI CH": "30",
}

MIME = {
    ".mp3": "audio/mpeg",
    ".flac": "audio/flac",
    ".wav": "audio/wav",
    ".ogg": "audio/ogg",
    ".oga": "audio/ogg",
    ".wma": "audio/x-ms-wma",
    ".m4a": "audio/mp4",
    ".aac": "audio/aac",
    ".mp4": "audio/mp4",
}


def media_type(path):
    content_type = MIME.get(os.path.splitext(path)[1].lower()) or mimetypes.guess_type(path)[0]
    return content_type if content_type and content_type.startswith("audio/") else None


# ---------------------------------------------------------------- eISCP ----

def eiscp_packet(command):
    """Encode an ISCP command with a 16-byte Ethernet header."""
    text = command if command.startswith("!") else "!1" + command
    payload = text.encode("ascii") + b"\r"
    return struct.pack(">4sIIB3x", b"ISCP", 16, len(payload), 1) + payload


class EiscpFrames:
    """Incrementally decode eISCP frames from a TCP stream."""

    def __init__(self):
        self.buffer = bytearray()

    def feed(self, chunk):
        self.buffer.extend(chunk)
        messages = []
        while True:
            start = self.buffer.find(b"ISCP")
            if start < 0:
                del self.buffer[:-3]
                break
            if start:
                del self.buffer[:start]
            if len(self.buffer) < 16:
                break
            header_size, size, version = struct.unpack_from(">IIB", self.buffer, 4)
            if header_size != 16 or version != 1 or not 1 <= size <= 65536:
                del self.buffer[:4]
                continue
            end = header_size + size
            if len(self.buffer) < end:
                break
            payload = self.buffer[header_size:end].decode("ascii", "replace")
            del self.buffer[:end]
            for line in payload.splitlines():
                line = line.strip("\x1a ")
                if re.match(r"!1[A-Z0-9]{3}", line):
                    messages.append(line[2:])
        return messages


class Eiscp:
    """Minimal eISCP client for one-off CLI commands."""

    def __init__(self, host, port=EISCP_PORT, timeout=3.0):
        self.host, self.port, self.timeout = host, port, timeout

    def _exchange(self, commands):
        with socket.create_connection((self.host, self.port), self.timeout) as sock:
            pending = {command[:3] for command in commands}
            for index, command in enumerate(commands):
                if index:
                    time.sleep(0.12)
                sock.sendall(eiscp_packet(command))
            frames = EiscpFrames()
            replies = []
            deadline = time.monotonic() + self.timeout
            while pending:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                sock.settimeout(remaining)
                try:
                    chunk = sock.recv(4096)
                except socket.timeout:
                    break
                if not chunk:
                    break
                for message in frames.feed(chunk):
                    replies.append(message)
                    pending.discard(message[:3])
            return replies

    def command(self, command):
        """Send a command and listen until a matching response or the timeout."""
        return self._exchange([command])

    def query(self, code):
        return self.query_many([code]).get(code)

    def query_many(self, codes):
        codes = list(codes)
        requested = set(codes)
        return {reply[:3]: reply[3:] for reply in self._exchange([code + "QSTN" for code in codes])
                if reply[:3] in requested}


class LiveEiscp:
    """Persistent eISCP stream, retired when the selected receiver changes."""

    def __init__(self, host, port=EISCP_PORT, timeout=3.0):
        self.host, self.port, self.timeout = host, port, timeout
        self.sock = None
        self.frames = EiscpFrames()
        self.lock = threading.RLock()
        self.retired = False
        self.last_write = 0

    def _connect(self):
        if self.retired:
            raise ConnectionError("Receiver link was retired")
        if self.sock is None:
            self.sock = socket.create_connection((self.host, self.port), self.timeout)
            self.frames = EiscpFrames()

    def close(self):
        with self.lock:
            if self.sock is not None:
                self.sock.close()
                self.sock = None

    def retire(self):
        with self.lock:
            self.retired = True
            self.close()

    def _receive(self, deadline):
        remaining = deadline - time.monotonic()
        if remaining <= 0 or self.sock is None:
            return None
        try:
            self.sock.settimeout(remaining)
            chunk = self.sock.recv(4096)
            if chunk:
                return self.frames.feed(chunk)
        except socket.timeout:
            return None
        except OSError:
            pass
        self.close()
        return None

    def _pace(self, spacing):
        delay = self.last_write + spacing - time.monotonic()
        if delay > 0:
            time.sleep(delay)

    def _write(self, command):
        self.sock.settimeout(0.35)
        self.sock.sendall(eiscp_packet(command))
        self.last_write = time.monotonic()

    def listen(self, seconds=0.5):
        with self.lock:
            self._connect()
            messages = []
            deadline = time.monotonic() + seconds
            while True:
                batch = self._receive(deadline)
                if batch is None:
                    return messages
                messages.extend(batch)

    def batch(self, codes, *, broadcasts=False):
        with self.lock:
            self._connect()
            result = {}
            pending = set(codes)
            for _attempt in range(2):
                try:
                    for code in codes:
                        if code in pending:
                            self._pace(0.04)
                            self._write(code + "QSTN")
                except OSError:
                    self.close()
                    return result
                deadline = time.monotonic() + 0.7
                while pending:
                    messages = self._receive(deadline)
                    if messages is None:
                        break
                    for message in messages:
                        code = message[:3]
                        if broadcasts or code in codes:
                            result[code] = message[3:]
                            pending.discard(code)
                if not pending or self.sock is None:
                    break
            return result

    def _discard_command_backlog(self):
        for _ in range(16):
            try:
                readable, _, _ = select.select([self.sock], [], [], 0)
                if not readable:
                    return
                chunk = self.sock.recv(4096)
            except OSError:
                break
            if not chunk:
                break
            self.frames.feed(chunk)
        else:
            return
        self.close()

    def send(self, command, wait=1.2):
        with self.lock:
            self._pace(0.12)
            if self.sock is not None:
                self._discard_command_backlog()
            self._connect()
            try:
                self._write(command)
            except OSError:
                self.close()
                raise
            replies = []
            expected = command[:3]
            deadline = time.monotonic() + wait
            while True:
                batch = self._receive(deadline)
                if batch is None:
                    return replies
                replies.extend(batch)
                if any(item.startswith(expected) for item in batch):
                    return replies


# ------------------------------------------------------------------ UPnP ----

def soap(host, control_url, service, action, args_xml="", timeout=3.0):
    body = (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
        's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/">'
        f'<s:Body><u:{action} xmlns:u="{service}">{args_xml}</u:{action}></s:Body>'
        "</s:Envelope>"
    ).encode("utf-8")
    request = urllib.request.Request(
        f"http://{host}:{UPNP_PORT}{control_url}",
        data=body,
        headers={
            "Content-Type": 'text/xml; charset="utf-8"',
            "SOAPAction": f'"{service}#{action}"',
        },
    )
    try:
        return receiver_http(request, timeout)
    except urllib.error.HTTPError as error:
        with error:
            detail = error.read(16384).decode("utf-8", "replace")
        code = re.search(r"<errorCode>(.*?)</errorCode>", detail)
        text = re.search(r"<errorDescription>(.*?)</errorDescription>", detail)
        raise WebError(
            "upnp_error",
            code=code.group(1) if code else "?",
            detail=text.group(1) if text else error.reason,
        ) from None


class ReceiverRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


RECEIVER_HTTP = urllib.request.build_opener(urllib.request.ProxyHandler({}), ReceiverRedirectHandler())


def receiver_http(request, timeout):
    limit = 512 * 1024
    with RECEIVER_HTTP.open(request, timeout=timeout) as response:
        body = response.read(limit + 1)
    if len(body) > limit:
        raise OSError("Receiver HTTP response is too large")
    return body.decode("utf-8", "replace")


def extract(xml, tag):
    match = re.search(rf"<{tag}>(.*?)</{tag}>", xml, re.S)
    return match.group(1) if match else None


def receiver_description(xml):
    return {
        key: unescape(extract(xml, tag) or "").strip() or None
        for key, tag in (("model", "modelName"), ("friendly", "friendlyName"),
                         ("manufacturer", "manufacturer"))
    }


class Renderer:
    def __init__(self, host):
        self.host = host
        self.model = None
        self.controls = {}
        self._discover()

    def _discover(self):
        try:
            xml = receiver_http(f"http://{self.host}:{UPNP_PORT}/upnp_descriptor_0", 4)
            self.model = receiver_description(xml)["model"]
            for block in re.findall(r"<service>(.*?)</service>", xml, re.S):
                service_type = extract(block, "serviceType")
                control_url = extract(block, "controlURL")
                if service_type and control_url:
                    for name, urn in SERVICES.items():
                        if service_type == urn:
                            self.controls[name] = control_url
        except Exception as exc:  # noqa: BLE001
            print(f"[warn] UPnP discovery failed ({exc}); using default control URLs")
            self.controls = {
                "AVTransport": "/upnp_control_2",
                "ConnectionManager": "/upnp_control_1",
                "RenderingControl": "/upnp_control_0",
            }
        if "AVTransport" not in self.controls:
            self.controls["AVTransport"] = "/upnp_control_2"

    def call(self, service, action, args_xml="", timeout=3.0):
        urn = SERVICES[service]
        url = self.controls.get(service)
        if not url:
            raise WebError("missing_service", service=service)
        return soap(self.host, url, urn, action, args_xml, timeout=timeout)

    # --- convenience wrappers -------------------------------------------
    def set_uri(self, uri, title, mime):
        didl = (
            '<DIDL-Lite xmlns="urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/" '
            'xmlns:dc="http://purl.org/dc/elements/1.1/" '
            'xmlns:upnp="urn:schemas-upnp-org:metadata-1-0/upnp/">'
            '<item id="0" parentID="-1" restricted="1">'
            f"<dc:title>{escape(title)}</dc:title>"
            "<upnp:class>object.item.audioItem.musicTrack</upnp:class>"
            f'<res protocolInfo="http-get:*:{mime}:*">{escape(uri)}</res>'
            "</item></DIDL-Lite>"
        )
        return self.call(
            "AVTransport",
            "SetAVTransportURI",
            f"<InstanceID>0</InstanceID><CurrentURI>{escape(uri)}</CurrentURI>"
            f"<CurrentURIMetaData>{escape(didl)}</CurrentURIMetaData>",
        )

    def set_next_uri(self, uri, title, mime):
        didl = (
            '<DIDL-Lite xmlns="urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/" '
            'xmlns:dc="http://purl.org/dc/elements/1.1/" '
            'xmlns:upnp="urn:schemas-upnp-org:metadata-1-0/upnp/">'
            '<item id="0" parentID="-1" restricted="1">'
            f"<dc:title>{escape(title)}</dc:title>"
            "<upnp:class>object.item.audioItem.musicTrack</upnp:class>"
            f'<res protocolInfo="http-get:*:{mime}:*">{escape(uri)}</res>'
            "</item></DIDL-Lite>"
        )
        return self.call(
            "AVTransport",
            "SetNextAVTransportURI",
            f"<InstanceID>0</InstanceID><NextURI>{escape(uri)}</NextURI>"
            f"<NextURIMetaData>{escape(didl)}</NextURIMetaData>",
        )

    def play(self, speed=1):
        return self.call(
            "AVTransport", "Play", f"<InstanceID>0</InstanceID><Speed>{speed}</Speed>"
        )

    def pause(self):
        return self.call("AVTransport", "Pause", "<InstanceID>0</InstanceID>")

    def stop(self):
        return self.call("AVTransport", "Stop", "<InstanceID>0</InstanceID>")

    def seek(self, seconds):
        target = time.strftime("%H:%M:%S", time.gmtime(max(0, int(seconds))))
        return self.call(
            "AVTransport",
            "Seek",
            "<InstanceID>0</InstanceID><Unit>REL_TIME</Unit>"
            f"<Target>{target}</Target>",
        )

    def transport_info(self):
        xml = self.call("AVTransport", "GetTransportInfo", "<InstanceID>0</InstanceID>")
        return (
            extract(xml, "CurrentTransportState"),
            extract(xml, "CurrentTransportStatus"),
        )

    def position(self):
        xml = self.call("AVTransport", "GetPositionInfo", "<InstanceID>0</InstanceID>")
        return {
            "track": extract(xml, "Track"),
            "duration": extract(xml, "TrackDuration"),
            "rel": extract(xml, "RelTime"),
            "uri": extract(xml, "TrackURI"),
        }

    def volume(self):
        xml = self.call(
            "RenderingControl",
            "GetVolume",
            "<InstanceID>0</InstanceID><Channel>Master</Channel>",
        )
        return extract(xml, "CurrentVolume")


# ----------------------------------------------------------- HTTP server ----

class MediaLibrary:
    def __init__(self, root, interval=10):
        self.root = root
        self.interval = interval
        self.lock = threading.Lock()
        self.next_scan = 0
        self.body = b""
        self.etag = ""

    def listing(self):
        with self.lock:
            if time.monotonic() >= self.next_scan:
                files = []
                for directory, _, filenames in os.walk(self.root):
                    for name in filenames:
                        if os.path.splitext(name)[1].lower() in MIME:
                            path = os.path.relpath(os.path.join(directory, name), self.root)
                            files.append(path.replace(os.sep, "/"))
                self.body = json.dumps(sorted(files), ensure_ascii=True).encode("ascii")
                self.etag = '"' + hashlib.sha256(self.body).hexdigest() + '"'
                self.next_scan = time.monotonic() + self.interval
            return self.body, self.etag


class PanelHTTPHandler(BaseHTTPRequestHandler):
    timeout = 10
    max_body = 8192
    library = None

    def _send(self, body, content_type="application/json; charset=utf-8", code=200, page_language=None):
        data = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        if page_language:
            self.send_header("Set-Cookie", language_cookie(page_language))
        self.end_headers()
        self.wfile.write(data)

    def _json(self, payload, code=200):
        self._send(json.dumps(payload, ensure_ascii=False), code=code)

    def log_message(self, fmt, *args):
        pass

    def authorized(self):
        password = os.environ.get("ONKYO_PANEL_PASSWORD")
        if not password:
            return True
        credentials = f'{os.environ.get("ONKYO_PANEL_USER", "onkyo")}:{password}'.encode()
        expected = b"Basic " + base64.b64encode(credentials)
        received = self.headers.get("Authorization", "").encode("latin-1")
        if hmac.compare_digest(received, expected):
            return True
        self.send_response(401)
        self.send_header("WWW-Authenticate", 'Basic realm="Onkyo", charset="UTF-8"')
        self.send_header("Content-Length", "0")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        return False

    def json_body(self):
        if self.headers.get("Sec-Fetch-Site") not in (None, "same-origin", "none"):
            self.send_error(403)
            return None
        origin = self.headers.get("Origin")
        if origin is not None:
            host = self.headers.get("Host", "").lower()
            if not host or origin.lower() not in ("http://" + host, "https://" + host):
                self.send_error(403)
                return None
        if self.headers.get_content_type() != "application/json":
            self.send_error(415)
            return None
        lengths = self.headers.get_all("Content-Length", [])
        if (self.headers.get("Transfer-Encoding") or len(lengths) != 1
                or not re.fullmatch(r"[0-9]+", lengths[0])):
            self.send_error(400)
            return None
        if len(lengths[0]) > 10 or int(lengths[0]) > self.max_body:
            self.send_error(413)
            return None
        try:
            length = int(lengths[0])
            raw = self.rfile.read(length)
            if len(raw) != length:
                raise ValueError("Incomplete request")
            payload = json.loads(raw)
            if not isinstance(payload, dict):
                raise ValueError("Expected a JSON object")
        except TimeoutError:
            self.send_error(408)
            return None
        except (ValueError, RecursionError):
            self.send_error(400)
            return None
        return payload

    def send_library(self):
        data, etag = self.library.listing()
        unchanged = self.headers.get("If-None-Match") == etag
        self.send_response(304 if unchanged else 200)
        self.send_header("ETag", etag)
        self.send_header("Cache-Control", "private, no-cache")
        if not unchanged:
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        if not unchanged:
            self.wfile.write(data)


class MediaHandler(BaseHTTPRequestHandler):
    server_version = "onkyo-cast/1.1.1"
    media_root = os.getcwd()
    timeout = 30
    allowed_networks = ()

    def _serve(self, with_body=True):
        if self.allowed_networks:
            client = ipaddress.ip_address(self.client_address[0])
            if not any(client in network for network in self.allowed_networks):
                self.send_error(403)
                return
        raw_path = urllib.parse.urlparse(self.path).path
        rel = urllib.parse.unquote(raw_path).lstrip("/")
        root = os.path.realpath(self.media_root)
        try:
            full = os.path.realpath(os.path.join(root, rel))
            if os.path.commonpath([root, full]) != root:
                self.send_error(403)
                return
        except ValueError:
            self.send_error(403)
            return
        mime_type = media_type(full)
        if not mime_type or not os.path.isfile(full):
            print(f"[http] {self.client_address[0]} 404 {raw_path}")
            self.send_error(404)
            return
        try:
            handle = open(full, "rb")
        except OSError:
            self.send_error(404)
            return
        with handle:
            self._serve_file(handle, mime_type, with_body)

    def _serve_file(self, handle, mime, with_body):
        size = os.fstat(handle.fileno()).st_size
        rng = self.headers.get("Range", "") if with_body else ""
        unit, _, spec = rng.partition("=")
        # A full response is valid when a client asks for multiple ranges.
        partial = unit.lower() == "bytes" and "," not in spec and not self.headers.get("If-Range")
        start, end = 0, size - 1
        if partial:
            try:
                first, last = re.fullmatch(r"([0-9]*)-([0-9]*)", spec.strip()).groups()
                if first:
                    start = int(first)
                    if last:
                        end = min(int(last), end)
                else:
                    suffix = int(last)
                    start = max(0, size - suffix)
                if start > end:
                    raise ValueError("Unsatisfiable range")
            except (AttributeError, ValueError):
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
        length = end - start + 1
        self.send_response(206 if partial else 200)
        self.send_header("Content-Type", mime)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(length))
        if partial:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.end_headers()
        if with_body:
            handle.seek(start)
            remaining = length
            try:
                while remaining > 0:
                    chunk = handle.read(min(65536, remaining))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    remaining -= len(chunk)
            except (BrokenPipeError, ConnectionResetError, TimeoutError):
                print(f"[http] {self.client_address[0]} client closed early "
                      f"({length - remaining}/{length} bytes sent)")

    def do_GET(self):
        self._serve(True)

    def do_HEAD(self):
        self._serve(False)


def start_http_server(media_root, bind, port):
    global _server
    if _server is not None:
        return _server
    allowed_networks = tuple(ipaddress.ip_network(entry.strip(), strict=False)
                             for entry in os.environ.get("ONKYO_MEDIA_ALLOW_FROM", "").split(",")
                             if entry.strip())
    handler = type("Handler", (MediaHandler,), {"media_root": media_root, "allowed_networks": allowed_networks})
    _server = ThreadingHTTPServer((bind, port), handler)
    _server.daemon_threads = True
    thread = threading.Thread(target=_server.serve_forever, daemon=True)
    thread.start()
    return _server


def local_ip_towards(host):
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect((host, EISCP_PORT))
        return sock.getsockname()[0]
    finally:
        sock.close()


_server = None


# --------------------------------------------------------------- commands ----

def cmd_status(args):
    rx = Eiscp(args.host)
    print(f"Host: {args.host}")
    values = rx.query_many(["PWR", "MVL", "AMT", "SLI", "LMD", "IFA", "HDO", "TUN"])
    power = values.get("PWR")
    volume = values.get("MVL")
    mute = values.get("AMT")
    source = values.get("SLI")
    listening = values.get("LMD")
    audio = values.get("IFA")
    hdmi_out = values.get("HDO")
    print(f"  power      : {'ON' if power and power.endswith('1') else power}")
    if volume is not None and re.fullmatch(r"[0-9A-F]{2}", volume):
        print(f"  volume     : {int(volume, 16)}/100 (raw MVL {volume})")
    else:
        print(f"  volume     : {volume}")
    print(f"  mute       : {mute}")
    print(f"  input (SLI): {source}")
    print(f"  listening  : {listening}")
    print(f"  hdmi out   : {hdmi_out}")
    print(f"  audio info : {audio}")
    try:
        renderer = Renderer(args.host)
        state, status = renderer.transport_info()
        position = renderer.position()
        print(f"  transport  : {state} / {status}")
        print(f"  position   : {position['rel']} / {position['duration']}")
        if position["uri"]:
            print(f"  current uri: {position['uri']}")
        print(f"  upnp volume: {renderer.volume()}")
    except Exception as exc:  # noqa: BLE001
        print(f"  transport  : (UPnP error: {exc})")


def _push(args, uri, title, mime):
    renderer = Renderer(args.host)
    print(f"Casting: {title}")
    print(f"  {uri}")
    renderer.set_uri(uri, title, mime)
    renderer.play(1)
    time.sleep(0.8)
    state, status = renderer.transport_info()
    print(f"Transport: {state} / {status}")
    return renderer


def cmd_play(args):
    target = args.target
    is_url = bool(re.match(r"^https?://", target, re.I))
    previous_input = None
    if args.restore and not is_url:
        # must be captured BEFORE casting, the renderer switches input by itself
        previous_input = Eiscp(args.host).query("SLI")
    if is_url:
        mime = MIME.get(os.path.splitext(urllib.parse.urlparse(target).path)[1].lower(), "audio/mpeg")
        renderer = _push(args, target, os.path.basename(urllib.parse.urlparse(target).path) or "stream", mime)
    else:
        full = os.path.abspath(target)
        mime = media_type(full)
        if not mime or not os.path.isfile(full):
            sys.exit(f"File not found: {full}")
        media_root = os.path.dirname(full)
        http_port = start_http_server(media_root, args.bind, args.port).server_port
        ip = local_ip_towards(args.host)
        name = os.path.basename(full)
        uri = f"http://{ip}:{http_port}/{urllib.parse.quote(name)}"
        print(f"Serving {media_root} at http://{ip}:{http_port}/")
        renderer = _push(args, uri, name, mime)
    started = time.time()
    try:
        while True:
            time.sleep(1.5)
            state, _ = renderer.transport_info()
            position = renderer.position()
            elapsed = int(time.time() - started)
            print(f"  [{elapsed:>4}s] {state:<12} {position['rel']} / {position['duration']}")
            if args.duration and elapsed >= args.duration:
                break
            if state in ("STOPPED", "NO_MEDIA_PRESENT") and elapsed > 4:
                print("Playback finished / dropped.")
                break
    except KeyboardInterrupt:
        print("\nStopping...")
    finally:
        try:
            renderer.stop()
        except Exception:  # noqa: BLE001
            pass
        if previous_input and re.fullmatch(r"[0-9A-F]{2}", previous_input):
            try:
                Eiscp(args.host).command("SLI" + previous_input)
                print(f"Restored input to SLI{previous_input}")
            except Exception:  # noqa: BLE001
                pass
        if _server:
            _server.shutdown()


def cmd_stop(args):
    renderer = Renderer(args.host)
    renderer.stop()
    print("Stopped.")


def cmd_pause(args):
    Renderer(args.host).pause()
    print("Paused.")


def cmd_resume(args):
    Renderer(args.host).play(1)
    print("Resumed.")


def cmd_seek(args):
    Renderer(args.host).seek(args.seconds)
    print(f"Seek to {args.seconds}s.")


def _fmt_volume(value):
    return f"{int(value, 16)}/100"


def cmd_volume(args):
    rx = Eiscp(args.host)
    value = max(0, min(100, args.level))
    rx.command(f"MVL{value:02X}")
    time.sleep(0.4)
    print(f"Volume -> {value}/100 (read back {rx.query('MVL')})")


def cmd_mute(args):
    rx = Eiscp(args.host)
    rx.command("AMT01" if args.state == "on" else "AMT00")
    time.sleep(0.3)
    print(f"Mute -> {args.state} (read back {rx.query('AMT')})")


def cmd_input(args):
    key = args.name.strip().upper()
    code = INPUTS.get(key)
    if code is None:
        sys.exit(f"Unknown input '{args.name}'. Known: {', '.join(sorted(INPUTS))}")
    rx = Eiscp(args.host)
    rx.command("SLI" + code)
    time.sleep(0.5)
    print(f"Input -> {args.name} (SLI{code}), read back SLI{rx.query('SLI')}")


def cmd_power(args):
    Eiscp(args.host).command("PWR01" if args.state == "on" else "PWR00")
    print(f"Power -> {args.state}")


# ------------------------------------------------------------- web UI ----

UI_MESSAGES = {
    "title": ("DLNA casting", "Przesyłanie DLNA", "Diffusion DLNA"),
    "play": ("Play", "Odtwórz", "Lire"),
    "transport": ("Playback", "Odtwarzanie", "Lecture"),
    "unknown": ("Unknown", "Nieznany", "Inconnu"),
    "controls_hint": (
        "This receiver supports Play and Stop over DLNA.",
        "Ten amplituner obsługuje odtwarzanie i zatrzymywanie przez DLNA.",
        "Cet ampli-tuner prend en charge la lecture et l’arrêt via DLNA.",
    ),
    "folder_files": ("Audio files", "Pliki audio", "Fichiers audio"),
    "file_server": (
        "This computer serves files on port",
        "Ten komputer udostępnia pliki na porcie",
        "Cet ordinateur héberge les fichiers sur le port",
    ),
}

UI_HTML = """<!doctype html>
<html lang="{{lang}}">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Onkyo — {{title}}</title>
<style>
  body { font-family: system-ui, sans-serif; background: #121418; color: #e2e8f0; max-width: 720px; margin: 24px auto; padding: 0 16px; }
  .card { background: #1e2229; border-radius: 10px; padding: 16px; margin-bottom: 16px; }
  button { background: #3b82f6; color: #fff; border: 0; border-radius: 6px; padding: 8px 14px; cursor: pointer; margin-right: 6px; }
  button.sec { background: #334155; }
  ul { list-style: none; padding: 0; }
  li { padding: 6px 0; border-bottom: 1px solid #2d333f; display: flex; justify-content: space-between; align-items: center; }
  .language-control { margin-bottom: 16px; }
{{language_style}}
</style>
</head>
<body>
  <h1 id="receiverTitle">Onkyo — {{title}}</h1>
  <div class="language-control">{{language_control}}</div>
  <div class="card">
    <div id="info">{{connecting}}</div>
    <div id="error" role="status"></div>
    <p>
      <button onclick="control('/api/resume')">{{play}}</button>
      <button class="sec" onclick="control('/api/stop')">{{stop}}</button>
      <label for="vol">{{volume}}</label>
      <input type="range" id="vol" min="0" max="100" onchange="control('/api/volume', {level: this.value})">
    </p>
    <small>{{controls_hint}}</small>
  </div>
  <div class="card">
    <h2>{{folder_files}}</h2>
    <ul id="files"></ul>
    <small>{{file_server}} %%MEDIA_PORT%%. <code>python onkyo_cast.py play track.flac</code></small>
  </div>
<script>
{{language_script}}
const locale = document.documentElement.lang;
const transportStates = __TRANSPORT__;
const error = document.getElementById('error');
const info = document.getElementById('info');

async function api(path, payload) {
  const url = new URL(path, location.href);
  url.searchParams.set('lang', locale);
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), 20000);
  const options = {signal: controller.signal};
  if (payload !== undefined) {
    options.method = 'POST';
    options.headers = {'Content-Type': 'application/json'};
    options.body = JSON.stringify(payload);
  }
  try {
    const response = await fetch(url, options);
    const data = await response.json().catch(() => null);
    if (!response.ok || !data || data.ok === false) {
      return {ok: false, error: data?.error || {{js:bad_response}}};
    }
    return data;
  } catch (e) {
    return {ok: false, error: {{js:panel_unreachable}}};
  } finally {
    clearTimeout(timeout);
  }
}

let revision = 0;
let actions = Promise.resolve();
function control(path, payload = {}) {
  revision++;
  actions = actions.then(async () => {
    const data = await api(path, payload);
    if (data.ok === false) {
      showError(data.error, false);
    } else {
      error.textContent = '';
      render(data);
    }
  });
  return actions;
}

async function load() {
  if (!document.hidden) {
    const at = revision;
    await actions;
    const data = await api('/api/status');
    if (at === revision) {
      if (data.ok === false) {
        showError(data.error, true);
      } else {
        if (error.dataset.polling === 'true') error.textContent = '';
        render(data);
      }
    }
  }
  setTimeout(load, document.hidden ? 10000 : 2500);
}

function showError(message, polling) {
  if (polling) info.textContent = {{js:offline}};
  if (polling && error.textContent && error.dataset.polling === 'false') return;
  error.textContent = message;
  error.dataset.polling = polling;
}
function render(d) {
  if (d.model) {
    const name = /^Onkyo\b/i.test(d.model) ? d.model : 'Onkyo ' + d.model;
    document.title = document.getElementById('receiverTitle').textContent =
      name + ' — ' + {{js:title}};
  }
  const power = d.online === false ? {{js:offline}} :
    d.power === '01' ? {{js:power_on}} : d.power === '00' ? {{js:standby}} : {{js:unknown}};
  const transport = transportStates[d.transport] || d.transport || {{js:unknown}};
  const position = d.rel ? ` (${d.rel} / ${d.duration ?? ''})` : '';
  info.textContent =
    `${{{js:host}}}: ${d.host} | ${{{js:power}}}: ${power} | ${{{js:volume}}}: ${d.volume ?? '?'} | ${{{js:transport}}}: ${transport}${position}`;
  if (d.volume != null && document.activeElement?.id !== 'vol') {
    document.getElementById('vol').value = d.volume;
  }
}
let fileSignature = '';
function renderFiles(files) {
  const signature = JSON.stringify(files);
  if (fileSignature === signature) return;
  fileSignature = signature;
  const ul = document.getElementById('files');
  ul.innerHTML = '';
  if (!files.length) {
    const empty = document.createElement('li');
    empty.textContent = {{js:no_files}};
    ul.appendChild(empty);
  }
  files.forEach(f => {
    const li = document.createElement('li');
    const span = document.createElement('span');
    span.textContent = f;
    const btn = document.createElement('button');
    btn.textContent = {{js:cast}};
    btn.onclick = () => control('/api/play', {file: f});
    li.append(span, btn);
    ul.appendChild(li);
  });
}
async function loadFiles() {
  if (!document.hidden) {
    const files = await api('/api/files');
    if (Array.isArray(files)) renderFiles(files);
  }
  setTimeout(loadFiles, 10000);
}
load();
loadFiles();
</script>
</body>
</html>"""


def build_ui_html(http_port=DEFAULT_HTTP_PORT, language=DEFAULT_LANGUAGE):
    template = UI_HTML.replace("%%MEDIA_PORT%%", str(http_port))
    template = template.replace("__TRANSPORT__", js_data({
        code: translate(labels, language) for code, labels in TRANSPORT_STATES.items()
    }))
    return render_page(template, language, UI_MESSAGES)


def receiver_status(host, values):
    volume = values.get("MVL")
    return {
        "host": host,
        "power": values.get("PWR"),
        "mute": values.get("AMT"),
        "volume": int(volume, 16) if volume and re.fullmatch(r"[0-9A-F]{2}", volume) else None,
        "input": values.get("SLI"),
        "listening": values.get("LMD"),
        "audio": values.get("IFA"),
    }


def transport_status(renderer):
    transport, _ = renderer.transport_info()
    position = {} if transport in ("STOPPED", "NO_MEDIA_PRESENT") else renderer.position()
    return {"transport": transport, "rel": position.get("rel"),
            "duration": position.get("duration"), "uri": position.get("uri")}


class CastPanelState:
    """Share one receiver snapshot and one set of connections across browsers."""

    def __init__(self, host, media_root, http_port):
        self.host, self.media_root, self.http_port = host, media_root, http_port
        self.link = LiveEiscp(host)
        self.data_lock = threading.Lock()
        self.transport_lock = threading.Lock()
        self.stopping = threading.Event()
        self.wakeup = threading.Event()
        self.data = {"host": host, "online": False, "transport": "OFFLINE"}
        self.renderer = None
        self.thread = threading.Thread(target=self._poll, daemon=True)
        self.thread.start()

    def snapshot(self):
        with self.data_lock:
            return dict(self.data)

    def update(self, **fields):
        with self.data_lock:
            self.data.update(fields)

    def _renderer(self):
        if self.renderer is None:
            self.renderer = Renderer(self.host)
        return self.renderer

    def _poll(self):
        interval = 0
        while not self.stopping.is_set():
            self.wakeup.wait(interval)
            self.wakeup.clear()
            if self.stopping.is_set():
                break
            try:
                with self.link.lock:
                    values = self.link.batch(["PWR", "MVL", "AMT", "SLI", "LMD", "IFA"])
                    self.update(**receiver_status(self.host, values), online=bool(values))
            except OSError:
                values = {}
                self.update(online=False)
            if not values:
                self.update(transport="OFFLINE", rel=None, duration=None, uri=None)
                interval = min(10, max(2.5, 2 * interval))
                continue
            interval = 2.5
            if self.transport_lock.acquire(blocking=False):
                try:
                    renderer = self._renderer()
                    self.update(model=renderer.model, **transport_status(renderer))
                except (OSError, WebError):
                    self.update(transport="?", rel=None, duration=None, uri=None)
                finally:
                    self.transport_lock.release()

    def volume(self, level):
        with self.link.lock:
            replies = self.link.send(f"MVL{level:02X}")
            value = next((msg[3:] for msg in reversed(replies)
                          if re.fullmatch(r"MVL[0-9A-F]{2}", msg)), None)
            if value is None:
                raise WebError("request_failed", detail="No volume received")
            self.update(volume=int(value, 16))

    def control(self, path, payload):
        if path == "/api/volume":
            try:
                level = max(0, min(100, int(payload["level"])))
            except (KeyError, TypeError, ValueError, OverflowError) as exc:
                raise WebError("invalid_volume") from exc
            self.volume(level)
            return self.snapshot()
        with self.transport_lock:
            renderer = self._renderer()
            if path == "/api/play":
                name = payload.get("file")
                if not isinstance(name, str) or not name:
                    raise WebError("file_not_found", name=name)
                push_file(self.host, self.media_root, name, self.http_port, renderer=renderer)
                self.update(transport="TRANSITIONING", rel=None, duration=None, uri=None)
            elif path == "/api/resume":
                renderer.play()
                self.update(transport="TRANSITIONING")
            elif path == "/api/pause":
                renderer.pause()
                self.update(transport="PAUSED_PLAYBACK")
            else:
                renderer.stop()
                self.update(transport="STOPPED", rel=None, duration=None, uri=None)
        self.wakeup.set()
        return self.snapshot()

    def close(self):
        self.stopping.set()
        self.wakeup.set()
        self.link.retire()


def push_file(host, media_root, name, http_port, *, renderer=None):
    root = os.path.realpath(media_root)
    full = os.path.realpath(os.path.join(root, name))
    mime = media_type(full)
    try:
        if not mime or os.path.commonpath([root, full]) != root or not os.path.isfile(full):
            raise WebError("file_not_found", name=name)
    except ValueError as exc:
        raise WebError("invalid_file_path", name=name) from exc
    http_port = start_http_server(root, "0.0.0.0", http_port).server_port
    ip = local_ip_towards(host)
    rel_posix = os.path.relpath(full, root).replace("\\", "/")
    uri = f"http://{ip}:{http_port}/{urllib.parse.quote(rel_posix, safe='/')}"
    renderer = renderer or Renderer(host)
    renderer.set_uri(uri, os.path.basename(full), mime)
    renderer.play(1)


class UIHandler(PanelHTTPHandler):
    server_version = "onkyo-cast-ui/1.1.1"
    panel = None

    def do_GET(self):
        if not self.authorized():
            return
        parsed = urllib.parse.urlparse(self.path)
        language = language_for(urllib.parse.parse_qs(parsed.query), self.headers.get("Cookie"))
        if parsed.path in ("/", "/index.html"):
            self._send(build_ui_html(self.panel.http_port, language), "text/html; charset=utf-8",
                       page_language=language)
        elif parsed.path == "/api/status":
            self._json(self.panel.snapshot())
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
        actions = ("/api/play", "/api/pause", "/api/resume", "/api/stop", "/api/volume")
        if parsed.path not in actions:
            self._json({"ok": False, "error": WebError("unknown_endpoint").localized(language)}, 404)
            return
        try:
            result = self.panel.control(parsed.path, payload)
        except (OSError, ValueError, WebError) as exc:
            self._json({"ok": False, "error": error_message(exc, language)}, 400)
        else:
            self._json(result)

def cmd_ui(args):
    media_root = os.path.abspath(args.media)
    if not os.path.isdir(media_root):
        sys.exit(f"Not a folder: {media_root}")
    ui_bind = args.ui_bind or "127.0.0.1"
    media_server = start_http_server(media_root, args.bind, args.port)
    panel = CastPanelState(args.host, media_root, media_server.server_port)
    handler = type("UIBound", (UIHandler,), {"panel": panel, "library": MediaLibrary(media_root)})
    server = ThreadingHTTPServer((ui_bind, args.ui_port), handler)
    print(f"Media folder : {media_root}")
    print(f"Media server : {args.bind}:{media_server.server_port}")
    print(f"Web UI       : {ui_bind}:{server.server_port}")
    print("Ctrl+C to stop.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nBye")
    finally:
        server.server_close()
        panel.close()
        media_server.shutdown()
        media_server.server_close()


def build_parser():
    parser = argparse.ArgumentParser(
        description="Cast audio to an Onkyo TX-NR616 (DLNA renderer) like a Chromecast.")
    parser.add_argument("--host", default=DEFAULT_HOST, help="receiver IP")
    parser.add_argument("--port", type=int, default=DEFAULT_HTTP_PORT,
                        help="local HTTP port used to serve media")
    parser.add_argument("--bind", default="0.0.0.0", help="bind address for the media server")
    sub = parser.add_subparsers(dest="command", required=True)

    play = sub.add_parser("play", help="cast a local file or an http(s) URL")
    play.add_argument("target")
    play.add_argument("--duration", type=int, default=0,
                      help="stop after N seconds (0 = run until Ctrl+C)")
    play.add_argument("--restore", action="store_true", default=True,
                      help="restore previous input after stop (default: on)")
    play.set_defaults(func=cmd_play)

    play_url = sub.add_parser("play-url", help="cast an internet stream URL")
    play_url.add_argument("target")
    play_url.add_argument("--duration", type=int, default=0)
    play_url.set_defaults(func=cmd_play, restore=False)

    sub.add_parser("status", help="show receiver + transport state").set_defaults(func=cmd_status)
    sub.add_parser("stop", help="stop playback").set_defaults(func=cmd_stop)
    sub.add_parser("pause", help="pause playback").set_defaults(func=cmd_pause)
    sub.add_parser("resume", help="resume playback").set_defaults(func=cmd_resume)

    seek = sub.add_parser("seek", help="seek in the current track (seconds)")
    seek.add_argument("seconds", type=float)
    seek.set_defaults(func=cmd_seek)

    vol = sub.add_parser("volume", help="set master volume 0-100")
    vol.add_argument("level", type=int)
    vol.set_defaults(func=cmd_volume)

    mute = sub.add_parser("mute", help="mute on/off")
    mute.add_argument("state", choices=["on", "off"])
    mute.set_defaults(func=cmd_mute)

    inp = sub.add_parser("input", help="select input, e.g. NET, BD/DVD, FM")
    inp.add_argument("name")
    inp.set_defaults(func=cmd_input)

    power = sub.add_parser("power", help="power on/off")
    power.add_argument("state", choices=["on", "off"])
    power.set_defaults(func=cmd_power)

    ui = sub.add_parser("ui", help="start a small web UI for casting")
    ui.add_argument("--ui-port", type=int, default=8766, help="local web UI port")
    ui.add_argument("--ui-bind", help="web panel listening address (defaults to --bind)")
    ui.add_argument("--media", default=".", help="folder with audio files")
    ui.set_defaults(func=cmd_ui)

    return parser


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        pass
    arguments = build_parser().parse_args()
    if not hasattr(arguments, "restore"):
        arguments.restore = False
    try:
        arguments.func(arguments)
    except KeyboardInterrupt:
        print("\nInterrupted.")
    except urllib.error.URLError as exc:
        sys.exit(f"Network error: {exc}")
    except Exception as exc:  # noqa: BLE001
        sys.exit(f"Error: {exc}")
