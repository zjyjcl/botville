#!/usr/bin/env python3
"""Unit tests for the loopback issuance admin page (A-R11 / #128).

No Docker, no live homeserver, no public edge, no phone scan. Examples
use example.org only. Tokens and codes below are obvious fakes.

Run: PYTHONDONTWRITEBYTECODE=1 python3 -m unittest \
        discover -s server/tests -p test_pair_redeem_issue_ui.py -v
"""

import json
import sys
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

SERVER_DIR = Path(__file__).resolve().parents[1]
if str(SERVER_DIR) not in sys.path:
    sys.path.insert(0, str(SERVER_DIR))

import pairing_qr_contract as contract  # noqa: E402
from pair_redeem.issue_admin import (  # noqa: E402
    ISSUE_LIST_PATH,
    ISSUE_REVOKE_PATH,
    ISSUE_UI_PATH,
    PUBLIC_RECORD_KEYS,
    issue_ui_html,
)
from pair_redeem.service import (  # noqa: E402
    PairRedeemApp,
    PairRedeemConfig,
    allow_bind_host,
)
from pair_redeem.store import PairRedeemStore  # noqa: E402

from test_pair_redeem import GW, HS  # noqa: E402
from test_pair_redeem_issue import (  # noqa: E402
    ISSUE_TOKEN,
    _EnabledIssueServer,
)

FORBIDDEN = (
    "localStorage",
    "sessionStorage",
    "document.cookie",
    "code_sha256",
    "botville://pair",
)


class IssueUiSourceTests(unittest.TestCase):
    def test_static_page_has_filters_columns_and_no_secret_sinks(self):
        html = issue_ui_html().decode("utf-8")
        self.assertIn("<!DOCTYPE html>", html)
        self.assertIn('id="status"', html)
        self.assertIn('id="hs"', html)
        self.assertIn('id="expired"', html)
        self.assertIn('id="revoke"', html)
        self.assertIn(ISSUE_LIST_PATH, html)
        self.assertIn(ISSUE_REVOKE_PATH, html)
        self.assertIn("Authorization", html)
        self.assertIn("Bearer ", html)
        for key in PUBLIC_RECORD_KEYS:
            self.assertIn(key, html)
        for needle in FORBIDDEN:
            self.assertNotIn(needle, html)
        self.assertNotIn(ISSUE_TOKEN, html)
        self.assertNotIn("localstorage", html.lower())


class IssueUiHttpTests(_EnabledIssueServer):
    def get_ui(self, path=ISSUE_UI_PATH, token=None):
        headers = {}
        if token is not None:
            headers["Authorization"] = "Bearer %s" % token
        request = urllib.request.Request(
            self.base + path, method="GET", headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=5) as response:
                return (
                    response.status,
                    response.read().decode("utf-8"),
                    dict(response.headers),
                )
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read().decode("utf-8", "replace"), dict(
                exc.headers)

    def other(self, method, path=ISSUE_UI_PATH):
        request = urllib.request.Request(self.base + path, method=method)
        try:
            with urllib.request.urlopen(request, timeout=5) as response:
                return response.status, response.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read().decode("utf-8", "replace")

    def _disable_issue_token(self):
        self.server.shutdown()
        self.server.server_close()
        self.store.close()
        self.store = PairRedeemStore(":memory:")
        self.config = PairRedeemConfig(
            ip_limit=10, global_limit=60, bind_host="127.0.0.1", bind_port=0)
        self.app = PairRedeemApp(
            self.store, self.issuer, self.config, clock=lambda: self.now)
        self.server = self.app.make_server("127.0.0.1", 0)
        self.base = "http://127.0.0.1:%s" % self.server.server_address[1]
        self._thread = threading.Thread(
            target=self.server.serve_forever, kwargs={"poll_interval": 0.05},
            daemon=True)
        self._thread.start()

    def test_default_off_is_404_even_with_a_bearer_header(self):
        self._disable_issue_token()
        status, body, _ = self.get_ui(token=ISSUE_TOKEN)
        self.assertEqual(status, 404)
        self.assertNotIn(ISSUE_TOKEN, body)
        status, body = self.other("POST")
        self.assertEqual(status, 404)
        self.assertTrue(self.base.startswith("http://127.0.0.1:"))
        self.assertTrue(allow_bind_host("127.0.0.1"))

    def test_get_ui_when_enabled_does_not_embed_secrets(self):
        status, body, headers = self.issue_post({"hs": HS, "gw": GW})
        self.assertEqual(status, 200)
        parsed = contract.parse_pair_uri(body["uri"])
        status, html, headers = self.get_ui()
        self.assertEqual(status, 200)
        self.assertIn("text/html", headers.get("Content-Type", ""))
        self.assertEqual(headers.get("Cache-Control"), "no-store")
        self.assertIn("default-src 'none'", headers.get("Content-Security-Policy", ""))
        self.assertIn("<!DOCTYPE html>", html)
        self.assertNotIn(ISSUE_TOKEN, html)
        self.assertNotIn(parsed["code"], html)
        self.assertNotIn(body["uri"], html)
        for needle in FORBIDDEN:
            self.assertNotIn(needle, html)
        # The page itself is the token-paste shell; list/revoke still need Bearer.
        status, payload, _ = self.post(
            {}, path=ISSUE_LIST_PATH,
            extra_headers={"Content-Type": "application/json"})
        self.assertEqual(status, 401)
        self.assertEqual(payload, {"error": "unauthorized"})

    def test_ui_wrong_methods_are_405_when_enabled(self):
        status, _ = self.other("POST")
        self.assertEqual(status, 405)
        status, _ = self.other("PUT")
        self.assertEqual(status, 405)

    def test_page_source_describes_in_memory_list_filter_and_revoke(self):
        status, html, _ = self.get_ui()
        self.assertEqual(status, 200)
        self.assertIn('id="status"', html)
        self.assertIn('id="hs"', html)
        self.assertIn('id="expired"', html)
        self.assertIn('id="prev"', html)
        self.assertIn('id="next"', html)
        self.assertIn("after_id", html)
        self.assertIn("{ ids: ids }", html)
        self.assertIn(ISSUE_LIST_PATH, html)
        self.assertIn(ISSUE_REVOKE_PATH, html)
        # Token is read from the password box into a JS variable, then
        # the input is cleared. It is not written back to the document
        # or to web storage.
        self.assertIn("token = value", html)
        self.assertIn('$("token").value = ""', html)
        self.assertNotIn("localStorage", html)


class IssueUiDocsTests(unittest.TestCase):
    def test_deploy_doc_matches_429_and_float_timestamps(self):
        text = (SERVER_DIR.parent / "docs" / "deploy" / "pair-redeem.md").read_text()
        self.assertIn("BV_PAIR_RATE_LIMITED", text)
        self.assertIn("retry_after_ms", text)
        self.assertIn('"exp": 1800000300.0', text)
        self.assertIn('"issued_at": 1800000000.0', text)
        self.assertIn("不要**原样返回 `events.detail`", text)
        self.assertIn(ISSUE_UI_PATH, text)
        self.assertIn("只留在该标签页的 JavaScript 内存", text)
