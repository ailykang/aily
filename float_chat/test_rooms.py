# -*- coding: utf-8 -*-
"""Synthetic multi-room isolation tests. Does not touch a live talk-room DB."""
import json
import os
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import engine as eng
import ext_api
import mobile_server as msrv


class RoomEngineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "rooms.sqlite3"
        self.engine = eng.FloatChatEngine(db_path=self.db_path)
        self.workdir = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def test_create_room_keeps_main_and_isolates_messages_sessions_settings(self):
        main = self.engine.get_room("main")
        self.assertIsNotNone(main)
        created = self.engine.create_room(
            "개발 공용",
            workdir=self.workdir,
            room_id="dev",
            owner="Owner",
            collaborators="Claude,Codex,AGY",
            purpose="개발",
        )
        self.assertEqual(created["id"], "dev")
        self.assertEqual(self.engine.get_room("main")["name"], main["name"])
        self.engine.add_message("main", "user", "user", "메인만")
        self.engine.add_message("dev", "user", "user", "개발만")
        self.assertEqual([m["content"] for m in self.engine.list_messages("main")], ["메인만"])
        self.assertEqual([m["content"] for m in self.engine.list_messages("dev")], ["개발만"])
        self.engine.set_session_id("main", "claude", "sess-main")
        self.engine.set_session_id("dev", "claude", "sess-dev")
        self.assertEqual(self.engine.get_session_id("main", "claude"), "sess-main")
        self.assertEqual(self.engine.get_session_id("dev", "claude"), "sess-dev")
        self.engine.set_setting("main", "exec_mode", "work")
        self.engine.set_setting("dev", "exec_mode", "read-only")
        self.assertEqual(self.engine.get_setting("main", "exec_mode"), "work")
        self.assertEqual(self.engine.get_setting("dev", "exec_mode"), "read-only")
        self.engine.enqueue_command("main", "send", "@claude 메인")
        self.engine.enqueue_command("dev", "send", "@claude 개발")
        self.assertEqual(self.engine.pop_pending_commands("main")[0]["payload"], "@claude 메인")
        self.assertEqual(self.engine.pop_pending_commands("dev")[0]["payload"], "@claude 개발")
        self.assertEqual(self.engine.pop_pending_commands("main"), [])

    def test_duplicate_and_main_overwrite_are_rejected(self):
        self.engine.create_room("개발", workdir=self.workdir, room_id="dev")
        with self.assertRaises(ValueError):
            self.engine.create_room("다시", workdir=self.workdir, room_id="dev")
        with self.assertRaises(ValueError):
            self.engine.create_room("메인복제", workdir=self.workdir, room_id="main")
        self.assertEqual(self.engine.get_room("main")["id"], "main")

    def test_korean_name_gets_generated_ascii_id(self):
        created = self.engine.create_room("회의", workdir=self.workdir)
        self.assertTrue(created["id"].startswith("room-"))
        self.assertEqual(created["name"], "회의")


class RoomUiIsolationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication

        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "ui.sqlite3"
        self.engine = eng.FloatChatEngine(db_path=self.db_path)
        self.engine.create_room(
            "개발 공용",
            workdir=self.tmp.name,
            room_id="dev",
            owner="Owner",
            collaborators="Claude",
            purpose="개발",
        )
        import app

        self.app_mod = app
        with patch.object(app.FloatingChatWindow, "_start_mobile_server", lambda self: None):
            self.win = app.FloatingChatWindow(chat_engine=self.engine)

    def tearDown(self):
        self.win._sync_timer.stop()
        self.win._report_timer.stop()
        self.win.hide()
        # Synthetic placeholder workers are not actual QThreads; do not open an exit dialog in teardown.
        self.win._workers.clear();self.win._worker_rooms.clear()
        self.win.close()
        self.app.processEvents()
        self.win.deleteLater()
        self.app.processEvents()
        try:
            self.tmp.cleanup()
        except PermissionError:
            pass

    def test_startup_selects_main_even_if_another_room_is_newer(self):
        self.assertEqual(self.win.room_id, "main")
        self.assertGreaterEqual(self.win.room_cb.count(), 2)
        self.assertIn("담당", self.win.room_meta_lbl.text())

    def test_native_unread_badge_and_room_ack(self):
        self.engine.add_message('dev','codex','assistant','fixture unread')
        self.win._refresh_unread_badges()
        idx=self.win.room_cb.findData('dev')
        self.assertFalse(self.win.room_cb.itemIcon(idx).isNull())
        self.assertEqual(self.engine.unread_counts()['dev'],1)
        self.win.show();self.app.processEvents();self.win.switch_room('dev');self.app.processEvents()
        self.win._ack_visible_room(self.engine.list_messages('dev'))
        self.assertNotIn('dev',self.engine.unread_counts())
        self.assertTrue(self.win.room_cb.itemIcon(idx).isNull())

    def test_switch_room_does_not_mix_history_or_stop_other_room_workers(self):
        self.engine.add_message("main", "user", "user", "메인 기록")
        self.engine.add_message("dev", "user", "user", "개발 기록")
        self.win._load_history()
        self.assertTrue(any("메인 기록" in b.body_lbl.text() for b in self.win._bubbles.values()))
        self.win._workers["fake-main"] = object()
        self.win._worker_rooms["fake-main"] = "main"
        self.win.switch_room("dev")
        self.assertEqual(self.win.room_id, "dev")
        texts = [b.body_lbl.text() for b in self.win._bubbles.values()]
        self.assertTrue(any("개발 기록" in t for t in texts))
        self.assertFalse(any("메인 기록" in t for t in texts))
        self.assertIn("fake-main", self.win._workers)
        self.win._stop_room("dev")
        self.assertIn("fake-main", self.win._workers)
        running_main = self.engine.add_message("main", "claude", "assistant", "실행 중", status="running")
        self.win._stop_room("main")
        updated = self.engine.get_message(running_main["id"])
        self.assertIn(updated["status"], ("cancelled", "stopped"))


class MobileRoomTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "mobile.sqlite3"
        self.engine = eng.FloatChatEngine(db_path=self.db_path)
        self.engine.create_room("개발 공용", workdir=self.tmp.name, room_id="dev")
        self.engine.set_setting("dev","owner_tools_private","0")  # legacy pre-private-room fixture
        self.engine.add_message("main", "user", "user", "메인만")
        self.engine.add_message("dev", "user", "user", "개발만")
        self.engine.set_session_id("main", "claude", "sess-main")
        self.engine.set_session_id("dev", "claude", "sess-dev")
        self.token = "mobile-test-token-123456"
        self.server = msrv.MobileWebServer(
            self.engine, room_id="main", host="127.0.0.1", port=0, token=self.token
        )
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), self.server._make_handler())
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=2)
        self.tmp.cleanup()

    def _json(self, method, path, body=None):
        data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}",
            data=data,
            headers={"X-Float-Token": self.token, "Content-Type": "application/json"},
            method=method,
        )
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))

    def test_mobile_lists_rooms_and_keeps_messages_queues_sessions_apart(self):
        status, data = self._json("GET", "/api/rooms")
        self.assertEqual(status, 200)
        self.assertEqual([r["id"] for r in data["rooms"]], ["main", "dev"])
        self.assertEqual([r["unread"] for r in data["rooms"]],[0,0])
        _, main_msgs = self._json("GET", "/api/messages?room_id=main")
        _, dev_msgs = self._json("GET", "/api/messages?room_id=dev")
        self.assertEqual([m["content"] for m in main_msgs["messages"]], ["메인만"])
        self.assertEqual([m["content"] for m in dev_msgs["messages"]], ["개발만"])
        self._json("POST", "/api/send", {"text": "개발 전송", "room_id": "dev"})
        self.assertEqual(self.engine.pop_pending_commands("main"), [])
        cmds = self.engine.pop_pending_commands("dev")
        self.assertEqual(cmds[0]["payload"], "개발 전송")
        self._json("POST", "/api/stop", {"room_id": "dev"})
        self.assertEqual(self.engine.pop_pending_commands("main"), [])
        self.assertEqual(self.engine.pop_pending_commands("dev")[0]["kind"], "stop_all")
        self.assertEqual(self.engine.get_session_id("main", "claude"), "sess-main")
        self.assertEqual(self.engine.get_session_id("dev", "claude"), "sess-dev")
        missing = None
        try:
            self._json("GET", "/api/messages?room_id=missing")
        except urllib.error.HTTPError as exc:
            missing = exc.code
            exc.close()
        self.assertEqual(missing, 404)


class ExtApiRoomScopeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "float_chat.sqlite3"
        self.tokens_path = Path(self.tmp.name) / "ext_api_tokens.local.json"
        self.engine = eng.FloatChatEngine(db_path=self.db_path)
        self.engine.create_room("개발 공용", workdir=self.tmp.name, room_id="dev")
        self.engine.set_setting("dev","owner_tools_private","0")  # legacy pre-private-room fixture
        self.legacy = ext_api.issue_token("legacy_bot", "LegacyBot", tokens_file=self.tokens_path)
        self.scoped = ext_api.issue_token(
            "dev_bot", "DevBot", tokens_file=self.tokens_path, rooms=["dev"]
        )
        self.server = ThreadingHTTPServer(
            ("127.0.0.1", 0),
            ext_api.make_handler(db_path=self.db_path, tokens_file=self.tokens_path),
        )
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        self.tmp.cleanup()

    def _req(self, method, path, token, body=None):
        data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}",
            data=data,
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
            method=method,
        )
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            try:
                return exc.code, json.loads(exc.read().decode("utf-8"))
            finally:
                exc.close()

    def test_legacy_token_stays_on_main_and_cannot_open_new_room(self):
        status, data = self._req("GET", "/api/ext/rooms", self.legacy)
        self.assertEqual(status, 200)
        self.assertEqual([r["id"] for r in data["rooms"]], ["main"])
        denied, body = self._req("GET", "/api/ext/rooms/dev/messages", self.legacy)
        self.assertEqual(denied, 403)
        self.assertEqual(body["error"], "room_forbidden")
        posted, post_body = self._req(
            "POST", "/api/ext/rooms/dev/messages", self.legacy, {"content": "새 방 침범"}
        )
        self.assertEqual(posted, 403)
        self.assertEqual(post_body["error"], "room_forbidden")
        self.assertEqual(self.engine.list_messages("dev"), [])

    def test_scoped_token_sees_only_granted_room(self):
        status, data = self._req("GET", "/api/ext/rooms", self.scoped)
        self.assertEqual(status, 200)
        self.assertEqual([r["id"] for r in data["rooms"]], ["dev"])
        denied, _ = self._req("GET", "/api/ext/rooms/main/messages", self.scoped)
        self.assertEqual(denied, 403)
        ok, posted = self._req(
            "POST", "/api/ext/rooms/dev/messages", self.scoped, {"content": "개발 방만"}
        )
        self.assertEqual(ok, 201)
        self.assertEqual(posted["room_id"], "dev")
        self.assertEqual(self.engine.list_messages("main"), [])
        self.assertEqual(self.engine.list_messages("dev")[0]["content"], "개발 방만")

    def test_wildcard_and_empty_rooms_scope(self):
        all_tok = ext_api.issue_token("all_bot", "AllBot", tokens_file=self.tokens_path, rooms=["*"])
        none_tok = ext_api.issue_token("none_bot", "NoneBot", tokens_file=self.tokens_path, rooms=[])
        status_all, data_all = self._req("GET", "/api/ext/rooms", all_tok)
        self.assertEqual(status_all, 200)
        self.assertEqual({r["id"] for r in data_all["rooms"]}, {"main", "dev"})
        status_none, data_none = self._req("GET", "/api/ext/rooms", none_tok)
        self.assertEqual(status_none, 200)
        self.assertEqual(data_none["rooms"], [])
        denied, _ = self._req("GET", "/api/ext/rooms/main/messages", none_tok)
        self.assertEqual(denied, 403)


if __name__ == "__main__":
    unittest.main()
