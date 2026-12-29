#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Isolated browser mailbox & 7-room ACL regression tests (synthetic data only)."""
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import engine as eng  # noqa: E402
import ext_api  # noqa: E402
import isolated_mailbox  # noqa: E402

SEVEN_ROOMS = (
    ("main", "Main Talk Room"),
    ("room_alpha", "Room Alpha"),
    ("room_beta", "Room Beta"),
    ("room_content", "Room Content"),
    ("room_design", "Room Design"),
    ("room_ops", "Room Ops"),
    ("room_dev", "Room Dev"),
)
SEVEN_ROOM_IDS = tuple(rid for rid, _ in SEVEN_ROOMS)
NON_MAIN_ROOM_IDS = tuple(rid for rid in SEVEN_ROOM_IDS if rid != "main")


class NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class IsolatedMailboxAndSevenRoomTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.db_path = root / "float_chat.sqlite3"
        self.mailbox_db_path = root / "isolated_mailbox.sqlite3"
        self.tokens_path = root / "ext_api_tokens.local.json"

        self.clock = [1766700000.0]
        self.now_fn = lambda: self.clock[0]

        self.engine = eng.FloatChatEngine(db_path=self.db_path)
        for rid, name in SEVEN_ROOMS:
            if rid != "main":
                self.engine.create_room(name, workdir=str(root), room_id=rid)
                self.engine.set_setting(rid,"owner_tools_private","0")  # legacy fixture

        self.room_secrets = {}
        for rid in SEVEN_ROOM_IDS:
            msg = f"SYNTH_SECRET_{rid.upper()}_88421"
            self.room_secrets[rid] = msg
            self.engine.add_message(rid, "user", "user", msg, status="done")

        self.legacy_tok = ext_api.issue_token("legacy_bot", "LegacyBot", tokens_file=self.tokens_path)
        self.content_tok = ext_api.issue_token(
            "content_bot", "ContentBot", tokens_file=self.tokens_path, rooms=["room_content"]
        )
        self.all_bot_tok = ext_api.issue_token(
            "all_bot", "AllBot", tokens_file=self.tokens_path, rooms=["*"]
        )
        self.locked_tok = ext_api.issue_token(
            "locked_bot", "LockedBot", tokens_file=self.tokens_path, rooms=[]
        )
        self.owner_tok = ext_api.issue_token(
            "owner", "Owner", tokens_file=self.tokens_path, rooms=["*"]
        )
        self.operator_tok = ext_api.issue_token(
            "operator", "Operator", tokens_file=self.tokens_path, rooms=["*"]
        )
        # Even if caller passes rooms with scope=mailbox_only, rooms must be stripped to []
        self.mailbox_tok = ext_api.issue_token(
            "guest_writer",
            "Guest Writer",
            tokens_file=self.tokens_path,
            rooms=["room_content"],
            scope=isolated_mailbox.MAILBOX_SCOPE,
        )

        self.rate_limiter = isolated_mailbox.LoginRateLimiter(
            window_seconds=300, max_client_failures=5, max_global_failures=12, now_fn=self.now_fn
        )
        self.server = ThreadingHTTPServer(
            ("127.0.0.1", 0),
            ext_api.make_handler(
                db_path=self.db_path,
                tokens_file=self.tokens_path,
                mailbox_db_path=self.mailbox_db_path,
                mailbox_session_ttl=600,
                mailbox_now_fn=self.now_fn,
                mailbox_rate_limiter=self.rate_limiter,
            ),
        )
        self.port = self.server.server_address[1]
        self.prod_host = "chat.example.com"
        self.prod_origin = f"https://{self.prod_host}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.opener = urllib.request.build_opener(NoRedirectHandler)

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        self.tmp.cleanup()

    def _req(self, method, path, body=None, headers=None, port=None):
        p = port or self.port
        hdrs = dict(headers or {})
        data = None
        if isinstance(body, dict):
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            hdrs.setdefault("Content-Type", "application/json")
        elif isinstance(body, bytes):
            data = body
        elif isinstance(body, str):
            data = body.encode("utf-8")
        req = urllib.request.Request(
            f"http://127.0.0.1:{p}{path}", data=data, headers=hdrs, method=method
        )
        try:
            with self.opener.open(req, timeout=5) as resp:
                return resp.status, resp.read(), resp.headers
        except urllib.error.HTTPError as exc:
            try:
                return exc.code, exc.read(), exc.headers
            finally:
                exc.close()

    def _ext_json(self, method, path, token, body=None):
        st, raw, _ = self._req(
            method, path, body=body, headers={"Authorization": f"Bearer {token}"}
        )
        return st, json.loads(raw.decode("utf-8"))

    def _login_mailbox(self, cf_ip="198.51.100.10", token=None):
        st, raw, hdrs = self._req(
            "POST",
            "/mailbox/login",
            body={"token": token if token is not None else self.mailbox_tok},
            headers={
                "Host": self.prod_host,
                "Origin": self.prod_origin,
                "CF-Connecting-IP": cf_ip,
            },
        )
        self.assertEqual(st, 200)
        data = json.loads(raw.decode("utf-8"))
        cookie_hdr = hdrs.get("Set-Cookie", "")
        cookie_pair = cookie_hdr.split(";", 1)[0]
        return cookie_pair, data["csrf_token"], cookie_hdr, data

    def _assert_security_headers(self, headers):
        self.assertIn("no-store", headers.get("Cache-Control", ""))
        self.assertIn("noindex", headers.get("X-Robots-Tag", ""))
        self.assertIn("nofollow", headers.get("X-Robots-Tag", ""))
        self.assertEqual(headers.get("X-Content-Type-Options"), "nosniff")
        self.assertEqual(headers.get("X-Frame-Options"), "DENY")
        self.assertEqual(headers.get("Referrer-Policy"), "same-origin")
        self.assertIn("default-src 'none'", headers.get("Content-Security-Policy", ""))

    # 1. 7-room ACL regression
    def test_01_seven_room_acl_regression(self):
        # Wildcard & operators see all 7 rooms
        for tok in (self.owner_tok, self.operator_tok, self.all_bot_tok):
            st, data = self._ext_json("GET", "/api/ext/rooms", tok)
            self.assertEqual(st, 200)
            self.assertEqual([r["id"] for r in data["rooms"]], list(SEVEN_ROOM_IDS))

        # Legacy token sees ONLY main; other 6 rooms 403
        st, data = self._ext_json("GET", "/api/ext/rooms", self.legacy_tok)
        self.assertEqual(st, 200)
        self.assertEqual([r["id"] for r in data["rooms"]], ["main"])
        st, _ = self._ext_json("GET", "/api/ext/rooms/main/messages", self.legacy_tok)
        self.assertEqual(st, 200)
        for rid in NON_MAIN_ROOM_IDS:
            st, err = self._ext_json("GET", f"/api/ext/rooms/{rid}/messages", self.legacy_tok)
            self.assertEqual(st, 403, rid)
            self.assertEqual(err["error"], "room_forbidden", rid)
            st, err = self._ext_json(
                "POST", f"/api/ext/rooms/{rid}/messages", self.legacy_tok, {"content": "deny", "mentions": []}
            )
            self.assertEqual(st, 403, rid)

        # Single-room token sees ONLY room_content
        st, data = self._ext_json("GET", "/api/ext/rooms", self.content_tok)
        self.assertEqual(st, 200)
        self.assertEqual([r["id"] for r in data["rooms"]], ["room_content"])
        for rid in SEVEN_ROOM_IDS:
            st, _ = self._ext_json("GET", f"/api/ext/rooms/{rid}/messages", self.content_tok)
            self.assertEqual(st, 200 if rid == "room_content" else 403, rid)

        # Empty-rooms token sees 0 rooms (fail-closed)
        st, data = self._ext_json("GET", "/api/ext/rooms", self.locked_tok)
        self.assertEqual(st, 200)
        self.assertEqual(data["rooms"], [])
        for rid in SEVEN_ROOM_IDS:
            st, _ = self._ext_json("GET", f"/api/ext/rooms/{rid}/messages", self.locked_tok)
            self.assertEqual(st, 403, rid)

    # 2. Mailbox-only token blocked across all /api/ext/* and 7 rooms
    def test_02_mailbox_token_blocked_from_all_ext_api_and_seven_rooms(self):
        st, raw, _ = self._req("GET", "/api/ext/health")
        self.assertEqual(st, 200)
        self.assertTrue(json.loads(raw.decode("utf-8"))["ok"])

        tokens = ext_api.load_tokens(self.tokens_path)
        self.assertEqual(tokens["guest_writer"]["scope"], "mailbox_only")
        self.assertEqual(tokens["guest_writer"]["rooms"], [])
        self.assertEqual(tokens["guest_writer"]["allowed_rooms"], ["isolated_mailbox"])

        # Defense-in-depth on helper even if token record is misconfigured
        misconfigured = {"agent_id": "owner", "scope": "mailbox_only", "rooms": ["*"]}
        self.assertEqual(ext_api.agent_rooms(misconfigured), [])
        for rid in SEVEN_ROOM_IDS:
            self.assertFalse(ext_api.can_access_room(misconfigured, rid))

        for path in ("/api/ext/rooms", "/api/ext/mailbox/messages"):
            st, err = self._ext_json("GET", path, self.mailbox_tok)
            self.assertEqual(st, 403, path)
            self.assertEqual(err["error"], "scope_forbidden", path)

        st, err = self._ext_json("POST", "/api/ext/mailbox/messages", self.mailbox_tok, {"content": "forged"})
        self.assertEqual(st, 403)
        self.assertEqual(err["error"], "scope_forbidden")

        for rid in SEVEN_ROOM_IDS:
            st, err = self._ext_json("GET", f"/api/ext/rooms/{rid}/messages", self.mailbox_tok)
            self.assertEqual(st, 403, rid)
            self.assertEqual(err["error"], "scope_forbidden", rid)
            st, err = self._ext_json(
                "POST", f"/api/ext/rooms/{rid}/messages", self.mailbox_tok, {"content": "intrude"}
            )
            self.assertEqual(st, 403, rid)
            self.assertEqual(err["error"], "scope_forbidden", rid)

    # 3. Operator bridge allowlist (owner & operator ONLY)
    def test_03_mailbox_bridge_allowlist_permits_only_operators(self):
        for denied_tok in (self.legacy_tok, self.content_tok, self.all_bot_tok, self.locked_tok):
            st, err = self._ext_json("GET", "/api/ext/mailbox/messages", denied_tok)
            self.assertEqual(st, 403)
            self.assertEqual(err["error"], "mailbox_operator_only")
            st, err = self._ext_json(
                "POST", "/api/ext/mailbox/messages", denied_tok, {"title": "blocked", "content": "nope"}
            )
            self.assertEqual(st, 403)
            self.assertEqual(err["error"], "mailbox_operator_only")

        for allowed_tok, title in ((self.owner_tok, "Owner Brief"), (self.operator_tok, "Operator Note")):
            st, res = self._ext_json(
                "POST",
                "/api/ext/mailbox/messages",
                allowed_tok,
                {"title": title, "content": f"{title} synthetic content"},
            )
            self.assertEqual(st, 201)
            self.assertEqual(res["message"]["room_id"], "isolated_mailbox")
            st, listed = self._ext_json("GET", "/api/ext/mailbox/messages", allowed_tok)
            self.assertEqual(st, 200)
            self.assertTrue(any(m["title"] == title for m in listed["messages"]))

    # 4. Login rate limiting, proxy trust boundary, high-entropy token
    def test_04_login_rate_limit_proxy_trust_and_high_entropy(self):
        self.assertEqual(
            isolated_mailbox.resolve_client_ip("127.0.0.1", {"CF-Connecting-IP": "203.0.113.9"}),
            "203.0.113.9",
        )
        self.assertEqual(
            isolated_mailbox.resolve_client_ip("198.51.100.5", {"CF-Connecting-IP": "203.0.113.9"}),
            "198.51.100.5",
        )

        # Short low-entropy token rejected even if saved in file
        tokens = ext_api.load_tokens(self.tokens_path)
        tokens["weak_guest"] = {"agent_id": "weak", "name": "Weak", "token": "short_1234", "scope": "mailbox_only"}
        self.tokens_path.write_text(json.dumps(tokens, ensure_ascii=False), encoding="utf-8")
        st, raw, _ = self._req(
            "POST",
            "/mailbox/login",
            body={"token": "short_1234"},
            headers={"Host": self.prod_host, "Origin": self.prod_origin, "CF-Connecting-IP": "198.51.100.1"},
        )
        self.assertEqual(st, 401)
        self.assertEqual(json.loads(raw.decode("utf-8"))["error"], "invalid_token")

        # 5 client failures -> 6th blocked with 429 + Retry-After
        for _ in range(5):
            st, _, _ = self._req(
                "POST",
                "/mailbox/login",
                body={"token": "bad_" + "z" * 40},
                headers={"Host": self.prod_host, "Origin": self.prod_origin, "CF-Connecting-IP": "198.51.100.3"},
            )
            self.assertEqual(st, 401)
        st, raw, hdrs = self._req(
            "POST",
            "/mailbox/login",
            body={"token": self.mailbox_tok},
            headers={"Host": self.prod_host, "Origin": self.prod_origin, "CF-Connecting-IP": "198.51.100.3"},
        )
        self.assertEqual(st, 429)
        self.assertTrue(int(hdrs.get("Retry-After", "0")) >= 1)
        self.assertNotIn(self.mailbox_tok, raw.decode("utf-8"))

        # Sliding window expiry restores login
        self.clock[0] += 301.0
        cookie, _, _, _ = self._login_mailbox(cf_ip="198.51.100.3")
        self.assertTrue(cookie.startswith("mailbox_session="))

    # 5. Strict HTTPS Same-Origin & explicit local HTTP test mode
    def test_05_strict_https_same_origin(self):
        # Missing Origin & Referer -> 403
        st, raw, _ = self._req("POST", "/mailbox/login", body={"token": self.mailbox_tok}, headers={"Host": self.prod_host})
        self.assertEqual(st, 403)
        self.assertEqual(json.loads(raw.decode("utf-8"))["error"], "origin_mismatch")

        # HTTP Origin -> 403
        st, _, _ = self._req(
            "POST",
            "/mailbox/login",
            body={"token": self.mailbox_tok},
            headers={"Host": self.prod_host, "Origin": f"http://{self.prod_host}"},
        )
        self.assertEqual(st, 403)

        # Null Origin -> 403
        st, _, _ = self._req(
            "POST",
            "/mailbox/login",
            body={"token": self.mailbox_tok},
            headers={"Host": self.prod_host, "Origin": "null"},
        )
        self.assertEqual(st, 403)

        # HTTPS Referer matching Host -> 200
        st, _, _ = self._req(
            "POST",
            "/mailbox/login",
            body={"token": self.mailbox_tok},
            headers={"Host": self.prod_host, "Referer": f"{self.prod_origin}/mailbox"},
        )
        self.assertEqual(st, 200)

    # 6. Token revocation, rotation, deletion, session TTL expiry
    def test_06_revocation_rotation_deletion_and_ttl_expiry(self):
        cookie, csrf, _, _ = self._login_mailbox(cf_ip="198.51.100.30")
        st, _, _ = self._req("GET", "/mailbox/api/messages", headers={"Host": self.prod_host, "Cookie": cookie})
        self.assertEqual(st, 200)

        # TTL expiry
        self.clock[0] += 601.0
        st, _, _ = self._req("GET", "/mailbox/api/messages", headers={"Host": self.prod_host, "Cookie": cookie})
        self.assertEqual(st, 401)

        # Revocation immediately invalidates live session AND Bearer auth
        cookie, csrf, _, _ = self._login_mailbox(cf_ip="198.51.100.31")
        tokens = ext_api.load_tokens(self.tokens_path)
        tokens["guest_writer"]["revoked"] = True
        tokens["owner"]["revoked"] = True
        self.tokens_path.write_text(json.dumps(tokens, ensure_ascii=False), encoding="utf-8")

        st, _, _ = self._req("GET", "/mailbox/api/messages", headers={"Host": self.prod_host, "Cookie": cookie})
        self.assertEqual(st, 401)
        st, _, _ = self._req(
            "POST",
            "/mailbox/api/reply",
            body={"content": "blocked", "confirmed": True},
            headers={"Host": self.prod_host, "Origin": self.prod_origin, "Cookie": cookie, "X-CSRF-Token": csrf},
        )
        self.assertEqual(st, 401)
        st, _ = self._ext_json("GET", "/api/ext/rooms", self.owner_tok)
        self.assertEqual(st, 401)

        # Rotation immediately invalidates previous session
        tok_v2 = ext_api.issue_token("guest_writer", "Guest v2", tokens_file=self.tokens_path, scope="mailbox_only")
        cookie_v2, _, _, _ = self._login_mailbox(cf_ip="198.51.100.32", token=tok_v2)
        st, _, _ = self._req("GET", "/mailbox/api/messages", headers={"Host": self.prod_host, "Cookie": cookie_v2})
        self.assertEqual(st, 200)
        ext_api.issue_token("guest_writer", "Guest v3", tokens_file=self.tokens_path, scope="mailbox_only")
        st, _, _ = self._req("GET", "/mailbox/api/messages", headers={"Host": self.prod_host, "Cookie": cookie_v2})
        self.assertEqual(st, 401)

    # 7. Full browser workflow: URL secret block, 7-room 403, CSRF, confirmation, XSS, zero mention trigger, logout
    def test_07_browser_auth_isolation_reply_and_logout(self):
        # Unauthenticated login page
        st, raw, hdrs = self._req("GET", "/mailbox", headers={"Host": self.prod_host})
        self.assertEqual(st, 200)
        self._assert_security_headers(hdrs)
        self.assertNotIn(self.mailbox_tok, raw.decode("utf-8"))
        for secret in self.room_secrets.values():
            self.assertNotIn(secret, raw.decode("utf-8"))

        st, _, _ = self._req("GET", "/mailbox/api/messages", headers={"Host": self.prod_host})
        self.assertEqual(st, 401)

        # URL secret forbidden
        st, raw, hdrs = self._req(
            "GET",
            f"/mailbox?token={urllib.parse.quote(self.mailbox_tok)}",
            headers={"Host": self.prod_host},
        )
        self.assertEqual(st, 400)
        self.assertEqual(json.loads(raw.decode("utf-8"))["error"], "secret_in_url_forbidden")
        self.assertIsNone(hdrs.get("Set-Cookie"))

        # Full/room tokens rejected at /mailbox/login
        for tok in (self.owner_tok, self.legacy_tok, self.content_tok):
            st, raw, _ = self._req(
                "POST",
                "/mailbox/login",
                body={"token": tok},
                headers={"Host": self.prod_host, "Origin": self.prod_origin, "CF-Connecting-IP": "198.51.100.40"},
            )
            self.assertEqual(st, 403)
            self.assertEqual(json.loads(raw.decode("utf-8"))["error"], "mailbox_scope_required")

        # Operator posts synthetic brief
        st, _ = self._ext_json(
            "POST",
            "/api/ext/mailbox/messages",
            self.operator_tok,
            {"title": "Daily Draft Brief", "content": "Please prepare a draft summary and submit reply."},
        )
        self.assertEqual(st, 201)

        # HTML form login
        form_login = urllib.parse.urlencode({"token": self.mailbox_tok}).encode("utf-8")
        st, _, hdrs = self._req(
            "POST",
            "/mailbox/login",
            body=form_login,
            headers={
                "Host": self.prod_host,
                "Origin": self.prod_origin,
                "Content-Type": "application/x-www-form-urlencoded",
                "CF-Connecting-IP": "198.51.100.41",
            },
        )
        self.assertEqual(st, 303)
        self.assertEqual(hdrs.get("Location"), "/mailbox")
        cookie_hdr = hdrs.get("Set-Cookie", "")
        for flag in ("HttpOnly", "Secure", "SameSite=Strict", "Path=/mailbox"):
            self.assertIn(flag, cookie_hdr)
        self.assertNotIn(self.mailbox_tok, cookie_hdr)
        cookie = cookie_hdr.split(";", 1)[0]

        st, html_raw, hdrs = self._req("GET", "/mailbox", headers={"Host": self.prod_host, "Cookie": cookie})
        self.assertEqual(st, 200)
        self._assert_security_headers(hdrs)
        page = html_raw.decode("utf-8")
        self.assertIn("Daily Draft Brief", page)
        for secret in self.room_secrets.values():
            self.assertNotIn(secret, page)
        m = re.search(r'<meta name="csrf-token" content="([^"]+)"', page)
        self.assertIsNotNone(m)
        csrf = m.group(1)

        # All 7 talk rooms blocked from mailbox session
        for rid in SEVEN_ROOM_IDS:
            st, raw, _ = self._req(
                "GET",
                f"/mailbox/api/messages?room_id={urllib.parse.quote(rid)}",
                headers={"Host": self.prod_host, "Cookie": cookie},
            )
            self.assertEqual(st, 403, rid)
            self.assertEqual(json.loads(raw.decode("utf-8"))["error"], "room_forbidden", rid)

            st, raw, _ = self._req(
                "POST",
                "/mailbox/api/reply",
                body={"room_id": rid, "content": "cross-room", "confirmed": True},
                headers={"Host": self.prod_host, "Origin": self.prod_origin, "Cookie": cookie, "X-CSRF-Token": csrf},
            )
            self.assertEqual(st, 403, rid)
            self.assertEqual(json.loads(raw.decode("utf-8"))["error"], "room_forbidden", rid)

        # CSRF & confirmation required
        st, raw, _ = self._req(
            "POST",
            "/mailbox/api/reply",
            body={"content": "no csrf", "confirmed": True},
            headers={"Host": self.prod_host, "Origin": self.prod_origin, "Cookie": cookie},
        )
        self.assertEqual(st, 403)
        self.assertEqual(json.loads(raw.decode("utf-8"))["error"], "csrf_invalid")

        st, raw, _ = self._req(
            "POST",
            "/mailbox/api/reply",
            body={"content": "unconfirmed"},
            headers={"Host": self.prod_host, "Origin": self.prod_origin, "Cookie": cookie, "X-CSRF-Token": csrf},
        )
        self.assertEqual(st, 400)
        self.assertEqual(json.loads(raw.decode("utf-8"))["error"], "confirmation_required")

        # Confirmed reply with @mentions & XSS payload -> fixed sender='mailbox', zero triggers, zero room writes
        payload_text = "@claude @codex @agy @all run <script>alert(1)</script>\nSynthetic draft reply\x00done"
        st, raw, _ = self._req(
            "POST",
            "/mailbox/api/reply",
            body={"sender": "owner", "title": "<b>Draft</b>", "content": payload_text, "confirmed": True},
            headers={"Host": self.prod_host, "Origin": self.prod_origin, "Cookie": cookie, "X-CSRF-Token": csrf},
        )
        self.assertEqual(st, 201)
        res = json.loads(raw.decode("utf-8"))
        self.assertTrue(res["ok"])
        self.assertFalse(res["triggered"])
        self.assertTrue(res["mentions_disabled"])
        self.assertEqual(res["message"]["sender"], "mailbox")
        self.assertEqual(res["message"]["room_id"], "isolated_mailbox")
        self.assertNotIn("\x00", res["message"]["content"])

        for rid in SEVEN_ROOM_IDS:
            msgs = self.engine.list_messages(rid, limit=20)
            self.assertEqual([m["content"] for m in msgs], [self.room_secrets[rid]], rid)
            self.assertEqual(self.engine.pop_pending_commands(rid), [], rid)

        st, html_raw, _ = self._req("GET", "/mailbox", headers={"Host": self.prod_host, "Cookie": cookie})
        self.assertEqual(st, 200)
        html_str = html_raw.decode("utf-8")
        self.assertNotIn("<script>alert(1)</script>", html_str)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", html_str)

        # Logout clears cookie & invalidates session
        st, _, hdrs = self._req(
            "POST",
            "/mailbox/logout",
            body={"csrf_token": csrf},
            headers={"Host": self.prod_host, "Origin": self.prod_origin, "Cookie": cookie, "X-CSRF-Token": csrf},
        )
        self.assertEqual(st, 200)
        self.assertIn("Max-Age=0", hdrs.get("Set-Cookie", ""))
        st, _, _ = self._req("GET", "/mailbox/api/messages", headers={"Host": self.prod_host, "Cookie": cookie})
        self.assertEqual(st, 401)

    # 8. CLI --issue --scope mailbox_only --no-print never echoes secret
    def test_08_cli_issue_no_print(self):
        cli_tokens = Path(self.tmp.name) / "cli_tokens.json"
        proc = subprocess.run(
            [
                sys.executable,
                str(BASE_DIR / "ext_api.py"),
                "--tokens",
                str(cli_tokens),
                "--issue",
                "guest_writer",
                "Guest Writer",
                "--scope",
                "mailbox_only",
                "--no-print",
            ],
            capture_output=True,
            text=True,
            check=True,
        )
        out = json.loads(proc.stdout)
        self.assertTrue(out["ok"])
        self.assertEqual(out["scope"], "mailbox_only")
        self.assertNotIn("token", out)
        self.assertNotIn("fc_ext_", proc.stdout)
        saved = json.loads(cli_tokens.read_text(encoding="utf-8"))
        self.assertTrue(saved["guest_writer"]["token"].startswith("fc_ext_"))
        self.assertEqual(saved["guest_writer"]["rooms"], [])
        self.assertEqual(saved["guest_writer"]["allowed_rooms"], ["isolated_mailbox"])


if __name__ == "__main__":
    unittest.main()
