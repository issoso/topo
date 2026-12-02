import gzip
import json
import os
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock
from urllib.request import Request, urlopen

import tapo_cloud_app


class UiPreferencesTests(unittest.TestCase):
    def test_sanitize_ui_preferences_normalizes_values(self) -> None:
        cleaned = tapo_cloud_app.sanitize_ui_preferences(
            {
                "layout": "invalid",
                "compact": 1,
                "order": ["cam-a", " cam-b ", "cam-a", "", 123, None],
                "hidden": ["cam-b", "cam-b", "  "],
            }
        )
        self.assertEqual(
            cleaned,
            {
                "layout": "auto",
                "compact": True,
                "order": ["cam-a", "cam-b"],
                "hidden": ["cam-b"],
            },
        )

    def test_save_and_load_ui_preferences_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ, {"XDG_STATE_HOME": tmp}):
                default_prefs = tapo_cloud_app.load_ui_preferences()
                self.assertEqual(
                    default_prefs,
                    {"layout": "auto", "compact": False, "order": [], "hidden": []},
                )

                saved = tapo_cloud_app.save_ui_preferences(
                    {
                        "layout": "2",
                        "compact": True,
                        "order": ["dev-2", "dev-1"],
                        "hidden": ["dev-3"],
                    }
                )
                self.assertEqual(saved["layout"], "2")
                self.assertTrue(saved["compact"])
                self.assertEqual(saved["order"], ["dev-2", "dev-1"])
                self.assertEqual(saved["hidden"], ["dev-3"])

                loaded = tapo_cloud_app.load_ui_preferences()
                self.assertEqual(loaded, saved)
                self.assertTrue(Path(tapo_cloud_app.preferences_path()).is_file())

    def test_preferences_http_endpoints(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ, {"XDG_STATE_HOME": tmp}):
                context = tapo_cloud_app.CloudAppContext(fresh_login=True)
                handler_cls = type("CloudAppHandler", (tapo_cloud_app.Handler,), {"context": context})
                server = ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
                port = server.server_address[1]
                thread = threading.Thread(target=server.serve_forever, daemon=True)
                thread.start()
                try:
                    with urlopen(f"http://127.0.0.1:{port}/api/preferences", timeout=5) as resp:
                        self.assertEqual(resp.status, 200)
                        body = json.loads(resp.read().decode("utf-8"))
                        self.assertTrue(body["ok"])
                        self.assertEqual(body["preferences"]["layout"], "auto")

                    payload = json.dumps(
                        {
                            "layout": "3",
                            "compact": True,
                            "order": ["cam-2", "cam-1"],
                            "hidden": ["cam-3"],
                        }
                    ).encode("utf-8")
                    req = Request(
                        f"http://127.0.0.1:{port}/api/preferences",
                        data=payload,
                        headers={"Content-Type": "application/json"},
                        method="POST",
                    )
                    with urlopen(req, timeout=5) as resp:
                        self.assertEqual(resp.status, 200)
                        body = json.loads(resp.read().decode("utf-8"))
                        self.assertEqual(body["preferences"]["layout"], "3")
                        self.assertEqual(body["preferences"]["hidden"], ["cam-3"])

                    with urlopen(f"http://127.0.0.1:{port}/api/preferences", timeout=5) as resp:
                        body = json.loads(resp.read().decode("utf-8"))
                        self.assertEqual(body["preferences"]["order"], ["cam-2", "cam-1"])
                        self.assertTrue(body["preferences"]["compact"])
                finally:
                    server.shutdown()
                    server.server_close()
                    thread.join(timeout=2)

    def test_public_camera_includes_stable_key(self) -> None:
        state = object.__new__(tapo_cloud_app.CloudAppState)
        state.devices = [
            {"deviceId": "DEV123", "alias": "Living Room", "deviceModel": "C200", "status": 1},
            {"deviceMac": "AA:BB:CC", "deviceName": "Door", "status": 0},
            {"alias": "Fallback Cam"},
        ]
        state.privacy_state = lambda index: (False, None)
        state.ptz_state = lambda index: (True, None)

        cam0 = state.public_camera(0)
        cam1 = state.public_camera(1)
        cam2 = state.public_camera(2)

        self.assertEqual(cam0["key"], "DEV123")
        self.assertEqual(cam1["key"], "AA:BB:CC")
        self.assertEqual(cam2["key"], "idx:2")

    def test_index_html_served_with_utf8_and_gzip(self) -> None:
        context = tapo_cloud_app.CloudAppContext(fresh_login=True)
        handler_cls = type("CloudAppHandler", (tapo_cloud_app.Handler,), {"context": context})
        server = tapo_cloud_app.TopoHTTPServer(("127.0.0.1", 0), handler_cls)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        expected = (tapo_cloud_app.WEB_ROOT / "index.html").read_bytes()
        try:
            with urlopen(f"http://127.0.0.1:{port}/?ui=123", timeout=5) as resp:
                self.assertEqual(resp.status, 200)
                self.assertEqual(resp.headers.get("Content-Type"), "text/html; charset=utf-8")
                self.assertIsNone(resp.headers.get("Content-Encoding"))
                self.assertEqual(resp.read(), expected)

            req = Request(
                f"http://127.0.0.1:{port}/?ui=456",
                headers={"Accept-Encoding": "gzip, deflate"},
            )
            with urlopen(req, timeout=5) as resp:
                self.assertEqual(resp.status, 200)
                self.assertEqual(resp.headers.get("Content-Type"), "text/html; charset=utf-8")
                self.assertEqual(resp.headers.get("Content-Encoding"), "gzip")
                compressed = resp.read()
                self.assertLess(len(compressed), len(expected) // 2)
                self.assertEqual(gzip.decompress(compressed), expected)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)


if __name__ == "__main__":
    unittest.main()
