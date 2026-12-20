import base64
import http.client
import io
import json
import os
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import onkyo_cast as cast
import onkyo_web as web


class MemorySocket:
    """The real HTTP request and response parsers, without opening a listening port."""

    def __init__(self, data):
        self.input = data
        self.output = bytearray()

    def makefile(self, mode, *args):
        return io.BytesIO(self.input)

    def sendall(self, data):
        self.output.extend(data)

    def settimeout(self, seconds):
        self.timeout = seconds


def request(handler, path, *, method="GET", headers=None, body=None, client="127.0.0.1"):
    headers = {"Host": "panel.local:8770", **(headers or {})}
    if body is not None:
        headers.setdefault("Content-Type", "application/json")
        headers.setdefault("Content-Length", str(len(body)))
    head = [f"{method} {path} HTTP/1.1", *(f"{name}: {value}" for name, value in headers.items())]
    wire = ("\r\n".join(head) + "\r\n\r\n").encode() + (body or b"")
    socket = MemorySocket(wire)
    handler(socket, (client, 12345), object())
    response = http.client.HTTPResponse(MemorySocket(socket.output), method=method)
    response.begin()
    return response, response.read()


class PanelTests(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, {"ONKYO_PANEL_PASSWORD": "", "ONKYO_PANEL_USER": "onkyo"})
        env.start()
        self.addCleanup(env.stop)
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def store(self):
        # The test drives polling directly and supplies receiver replies.
        with patch.object(web.threading.Thread, "start"):
            state = web.StateStore("old.local", str(self.root), self.root / "config.json")
        self.addCleanup(state.close)
        return state

    def test_discovery_and_stop_routes(self):
        state = self.store()
        renderer = Mock()
        state.renderer = renderer
        result = [{"ip": "192.168.10.8", "model": "TX-NR616"}]
        with patch.object(web, "STATE", state), patch.object(web, "discover_devices", return_value=result):
            for path in ("/api/discover", "/api/cast/stop"):
                self.assertEqual(request(web.Handler, path)[0].status, 404)
            response, body = request(web.Handler, "/api/discover", method="POST", body=b"{}")
            self.assertEqual(response.status, 200)
            self.assertEqual(json.loads(body)["devices"], result)
            self.assertEqual(request(web.Handler, "/api/cast/stop", method="POST", body=b"{}")[0].status, 200)
        renderer.stop.assert_called_once()
        self.assertEqual(state.snapshot()["cast"]["transport"], "STOPPED")

    def test_discovery_falls_back_after_unrelated_ssdp(self):
        info = {"ip": "192.168.10.8", "model": "TX-NR616"}
        network = web.discovery_network("192.168.10.0/23")
        with patch.object(web, "_ssdp_candidates", return_value={"192.168.10.9": {}}), \
                patch.object(web, "_scan_eiscp", return_value=[info["ip"]]) as scan, \
                patch.object(web, "_describe", side_effect=lambda ip: info if ip == info["ip"] else None):
            self.assertEqual(web.discover_devices("old.local", network), [info])
            scan.assert_called_once_with("old.local", network=network)

    def test_reported_volume_wins_and_mismatch_is_reported(self):
        state = self.store()
        with patch.object(web, "STATE", state), \
                patch.object(state.cmd_link, "send", return_value=["MVL18"]), \
                patch.object(state.cmd_link, "batch", return_value={"MVL": "18"}):
            response, body = request(web.Handler, "/api/command?lang=fr", method="POST",
                                     body=b'{"cmd":"MVL20"}')
        self.assertEqual(response.status, 400)
        self.assertFalse(json.loads(body)["ok"])
        self.assertEqual(state.snapshot()["volume"], 24)

    def test_silent_setting_is_verified_without_resending_it(self):
        state = self.store()
        with patch.object(web, "STATE", state), \
                patch.object(state.cmd_link, "send", return_value=[]) as send, \
                patch.object(state.cmd_link, "batch", return_value={"SLI": "23"}) as batch:
            response, body = request(web.Handler, "/api/command", method="POST",
                                     body=b'{"cmd":"SLI23"}')
        self.assertEqual(response.status, 200)
        self.assertEqual(json.loads(body)["replies"], ["SLI23"])
        self.assertEqual(state.snapshot()["input"], "23")
        send.assert_called_once_with("SLI23")
        batch.assert_called_once_with(["SLI"])

    def test_relative_command_is_not_replayed_when_silent(self):
        state = self.store()
        with patch.object(web, "STATE", state), \
                patch.object(state.cmd_link, "send", return_value=[]) as send, \
                patch.object(state.cmd_link, "batch") as batch:
            response, _ = request(web.Handler, "/api/command", method="POST",
                                  body=b'{"cmd":"MVLUP"}')
        self.assertEqual(response.status, 400)
        send.assert_called_once_with("MVLUP")
        batch.assert_not_called()

    def test_audio_refresh_is_not_overwritten_by_poll_already_in_progress(self):
        state = self.store()
        state.patch(["PWR01", "SLI23"], command_link=state.cmd_link)
        audio = "HDMI 1,Dolby D +,48 kHz,5.1 ch,THX Cinema,7.1 ch,"

        def poll(_seconds):
            with patch.object(web, "STATE", state), \
                    patch.object(state.cmd_link, "send", return_value=[]) as send, \
                    patch.object(state.cmd_link, "batch", return_value={"IFA": audio}) as batch:
                response, body = request(web.Handler, "/api/command", method="POST",
                                         body=b'{"cmd":"IFAQSTN"}')
            self.assertEqual(response.status, 200)
            self.assertEqual(json.loads(body)["replies"], ["IFA" + audio])
            send.assert_called_once_with("IFAQSTN")
            batch.assert_called_once_with(["IFA"])
            return ["IFATV/CD,PCM,44.1 kHz,2 ch,Stereo,2 ch,"]

        state.cycle = 1
        state.link.sock = Mock()
        with patch.object(state.link, "listen", side_effect=poll):
            state._build()
        self.assertEqual(state.snapshot()["audio"], audio)
        state.patch(["IFAN/A"], command_link=state.cmd_link)
        self.assertIsNone(state.snapshot()["audio"])

    def test_old_command_and_cast_cannot_write_after_host_change(self):
        state = self.store()
        old_command, old_link = state.cmd_link, state.link
        state.set_host("new.local")
        with self.assertRaises(ConnectionError):
            state.patch(["MVL20"], command_link=old_command)
        state.update_cast({"transport": "PLAYING"}, old_link)
        self.assertFalse(state.snapshot()["online"])
        self.assertEqual(state.snapshot()["cast"], {})
        self.assertEqual(web.load_config(state.config_path), {"host": "new.local"})
        self.assertTrue(old_link.retired and old_command.retired)

    def test_save_failure_preserves_config_and_active_host(self):
        state = self.store()
        web.save_config({"host": "old.local", "keep": True}, state.config_path)
        with patch.object(web.os, "replace", side_effect=OSError("test I/O failure")):
            with self.assertRaises(OSError):
                state.set_host("new.local")
        self.assertEqual(state.host, "old.local")
        self.assertEqual(web.load_config(state.config_path), {"host": "old.local", "keep": True})
        self.assertEqual(list(self.root.iterdir()), [state.config_path])
        state.set_host("new.local")
        self.assertEqual(web.load_config(state.config_path), {"host": "new.local", "keep": True})

    def test_idle_socket_does_not_update_last_reply(self):
        state = self.store()
        state.patch(["PWR01"], command_link=state.cmd_link)
        last_seen = state.snapshot()["last_seen"]
        state.cycle = 1
        state.link.sock = Mock()
        with patch.object(state.link, "listen", return_value=[]):
            state._build()
        self.assertEqual(state.snapshot()["last_seen"], last_seen)
        self.assertTrue(state.snapshot()["online"])
        with patch.object(state.link, "batch", return_value={}):
            state.failures = 1
            state._build()
            state._build()
        self.assertFalse(state.snapshot()["online"])

    def test_library_is_separate_cached_and_revalidated(self):
        state = self.store()
        (self.root / "Chanson.flac").touch()
        library = cast.MediaLibrary(str(self.root))
        handler = type("WebHandler", (web.Handler,), {"library": library})
        with patch.object(web, "STATE", state):
            response, body = request(handler, "/api/state")
            self.assertEqual(response.status, 200)
            self.assertNotIn("files", json.loads(body))
            response, body = request(handler, "/api/files")
            self.assertEqual(json.loads(body), ["Chanson.flac"])
            (self.root / "Autre.flac").touch()
            etag = response.getheader("ETag")
            self.assertEqual(request(handler, "/api/files", headers={"If-None-Match": etag})[0].status, 304)
            library.next_scan = time.monotonic() - 1
            response, body = request(handler, "/api/files", headers={"If-None-Match": etag})
            self.assertEqual(response.status, 200)
            self.assertEqual(json.loads(body), ["Autre.flac", "Chanson.flac"])

    def test_secondary_panel_uses_post_for_actions(self):
        panel = Mock()
        panel.control.return_value = {"volume": 24}
        handler = type("CastHandler", (cast.UIHandler,), {"panel": panel})
        self.assertEqual(request(handler, "/api/volume")[0].status, 404)
        response, body = request(handler, "/api/volume", method="POST", body=b'{"level":24}')
        self.assertEqual(response.status, 200)
        self.assertEqual(json.loads(body)["volume"], 24)
        panel.control.assert_called_once_with("/api/volume", {"level": 24})

    def test_rejects_invalid_requests_before_running_actions(self):
        handler = type("WebHandler", (web.Handler,), {})
        with patch.object(handler, "_dispatch") as dispatch:
            for headers, body, expected in (
                ({"Origin": "http://different.local"}, b"{}", 403),
                ({"Sec-Fetch-Site": "cross-site"}, b"{}", 403),
                ({"Content-Type": "text/plain"}, b"{}", 415),
                ({"Content-Length": "8193"}, b"{}", 413),
                ({"Content-Length": "invalid"}, b"{}", 400),
                ({}, b"[]", 400),
            ):
                with self.subTest(headers=headers, body=body):
                    response, _ = request(handler, "/api/discover", method="POST", headers=headers, body=body)
                    self.assertEqual(response.status, expected)
            dispatch.assert_not_called()

    def test_optional_auth(self):
        with patch.dict(os.environ, {"ONKYO_PANEL_PASSWORD": "test-only"}):
            response, _ = request(web.Handler, "/")
            self.assertEqual(response.status, 401)
            self.assertIn("Basic ", response.getheader("WWW-Authenticate"))
            credentials = base64.b64encode(b"onkyo:test-only").decode()
            response, _ = request(web.Handler, "/", headers={"Authorization": "Basic " + credentials})
            self.assertEqual(response.status, 200)

    def test_media_http_ranges_and_file_types(self):
        audio = bytes(range(100))
        (self.root / "track.mp3").write_bytes(audio)
        (self.root / "config.json").write_text("{}")
        handler = type("MediaHandler", (cast.MediaHandler,), {"media_root": str(self.root)})
        for range_header, code, content_range, expected in (
            ("bytes=-10", 206, "bytes 90-99/100", audio[-10:]),
            ("bytes=90-", 206, "bytes 90-99/100", audio[-10:]),
            ("bytes=100-110", 416, "bytes */100", b""),
            ("bytes=-0", 416, "bytes */100", b""),
            ("items=0-9", 200, None, audio),
            ("bytes=0-1,4-5", 200, None, audio),
        ):
            with self.subTest(range_header=range_header):
                response, body = request(handler, "/track.mp3", headers={"Range": range_header})
                self.assertEqual((response.status, response.getheader("Content-Range"), body),
                                 (code, content_range, expected))
        response, body = request(handler, "/track.mp3", method="HEAD", headers={"Range": "bytes=0-9"})
        self.assertEqual((response.status, response.getheader("Content-Length"), body), (200, "100", b""))
        self.assertEqual(request(handler, "/config.json")[0].status, 404)

    def test_dlna_file_url_uses_lan_address_and_configured_listener(self):
        renderer = Mock()
        (self.root / "Ma piste.flac").touch()
        with patch.object(cast, "start_http_server", return_value=SimpleNamespace(server_port=9876)), \
                patch.object(cast, "local_ip_towards", return_value="192.168.10.2"):
            cast.push_file("old.local", str(self.root), "Ma piste.flac", 0, renderer=renderer)
        renderer.set_uri.assert_called_once_with("http://192.168.10.2:9876/Ma%20piste.flac",
                                                "Ma piste.flac", "audio/flac")

    def test_eiscp_decoder_handles_split_and_combined_frames(self):
        first = cast.eiscp_packet("PWR01\x1a\r\n")
        second = cast.eiscp_packet("MVL20")
        frames = cast.EiscpFrames()
        self.assertEqual(frames.feed(b"noise" + first[:3]), [])
        self.assertEqual(frames.feed(first[3:] + second), ["PWR01", "MVL20"])


if __name__ == "__main__":
    unittest.main()
