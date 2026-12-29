#!/usr/bin/env python3
# -*- coding: utf-8 -*-
import json
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import engine as eng
import ext_api
from room_tools import RoomTools


class ExternalApiAndMentionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "float_chat.sqlite3"
        self.tokens_path = Path(self.tmp.name) / "ext_api_tokens.local.json"
        self.engine = eng.FloatChatEngine(db_path=self.db_path)
        self.configured=patch.object(eng.FloatChatEngine,"configured_agents",return_value=[{"agent_id":"agy","configured":True}]);self.configured.start();self.addCleanup(self.configured.stop)
        self.room_id = self.engine.get_rooms()[0]["id"]
        RoomTools(self.engine).assign_member(self.room_id,{"agent_id":"agy","display_name":"AGY","role":"review"})
        self.token = ext_api.issue_token("external_bot", "ExternalBot", tokens_file=self.tokens_path)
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

    def _post(self, path, body):
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}",
            data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
            headers={
                "Authorization": f"Bearer {self.token}",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            try:
                return exc.code, json.loads(exc.read().decode("utf-8"))
            finally:
                exc.close()

    def test_parse_mentions_ignores_inline_and_fenced_code(self):
        text = (
            "@agy Please review.\n"
            "1. Local AI delegates to `@codex` and `@claude`.\n"
            "```\n@codex @claude @all\n```"
        )
        targets, cleaned = eng.parse_mentions(text)
        self.assertEqual(targets, ["agy"])
        self.assertIn("`@codex`", cleaned)

    def test_parse_external_mentions_only_triggers_leading_and_blocks_privileged(self):
        msg = (
            "@agy Hello from external bot!\n"
            "1. Example mentioning `@codex` and `@claude` in code spans\n"
            "2. Explanatory mention of @codex and @claude mid-sentence should be ignored."
        )
        self.assertEqual(eng.parse_external_mentions(msg), ["agy"])

        multi_line = "@other_bot hello\n@agy please check\n- @claude cross-review"
        self.assertEqual(eng.parse_external_mentions(multi_line), ["agy", "claude"])

        self.assertEqual(eng.parse_external_mentions("@ssh hostname\n@cu click"), [])
        self.assertEqual(eng.parse_external_mentions("@all hello"), [])
        self.assertEqual(eng.parse_external_mentions("Codex please review"), [])
        self.assertEqual(
            eng.parse_external_mentions("@agy do not trigger", explicit_mentions=[]),
            [],
        )
        self.assertEqual(
            eng.parse_external_mentions("no inline mention", explicit_mentions=["@agy", "ssh", "cu"]),
            ["agy"],
        )

    def test_ext_api_preserves_sender_and_enqueues_ext_trigger(self):
        content = "@agy Hello!\n1. Delegates to `@codex` and `@claude`\n2. Mid-sentence @claude note"
        status, data = self._post(f"/api/ext/rooms/{self.room_id}/messages", {"content": content})
        self.assertEqual(status, 201)
        self.assertTrue(data["ok"])
        self.assertEqual(data["sender"], "external_bot")
        self.assertTrue(data["triggered"])
        self.assertEqual(data["targets"], ["agy"])

        msgs = self.engine.list_messages(self.room_id, limit=10)
        self.assertEqual(len(msgs), 1)
        self.assertEqual(msgs[0]["id"], data["id"])
        self.assertEqual(msgs[0]["sender"], "external_bot")
        self.assertEqual(msgs[0]["role"], "assistant")
        self.assertFalse(msgs[0]["content"].startswith("📱"))
        self.assertEqual(msgs[0]["meta"]["display_name"], "ExternalBot")

        cmds = self.engine.pop_pending_commands(self.room_id)
        self.assertEqual(len(cmds), 1)
        self.assertEqual(cmds[0]["kind"], "ext_trigger")
        payload = json.loads(cmds[0]["payload"])
        self.assertEqual(payload["msg_id"], data["id"])
        self.assertEqual(payload["sender"], "external_bot")
        self.assertEqual(payload["display_name"], "ExternalBot")
        self.assertEqual(payload["targets"], ["agy"])

    def test_ext_api_explicit_empty_mentions_suppresses_trigger(self):
        status, data = self._post(
            f"/api/ext/rooms/{self.room_id}/messages",
            {"content": "@agy informational note", "mentions": []},
        )
        self.assertEqual(status, 201)
        self.assertEqual(data["sender"], "external_bot")
        self.assertFalse(data["triggered"])
        self.assertEqual(data["targets"], [])
        self.assertEqual(self.engine.pop_pending_commands(self.room_id), [])

        bad_status, bad_data = self._post(
            f"/api/ext/rooms/{self.room_id}/messages",
            {"content": "hello", "mentions": "agy"},
        )
        self.assertEqual(bad_status, 400)
        self.assertEqual(bad_data["error"], "invalid_mentions")

    def test_app_handle_ext_trigger_dispatches_without_creating_user_bubble(self):
        import app

        win = MagicMock()
        win.engine.selected_room_agents.return_value=["agy"]
        payload = json.dumps(
            {
                "msg_id": "abc12345",
                "sender": "external_bot",
                "display_name": "ExternalBot",
                "targets": ["agy", "ssh"],
                "content": "@agy check status",
            },
            ensure_ascii=False,
        )
        app.FloatingChatWindow._handle_ext_trigger(win, payload)
        win.engine.add_message.assert_not_called()
        win._dispatch_target.assert_called_once_with(
            "agy",
            "[ExternalBot] check status",
            relay_depth=0,
            requested_by="external:external_bot",
            room_id=win.room_id,
            restricted=True,
        )

    def test_run_ext_bridge_command_builder(self):
        import importlib.machinery
        import importlib.util

        bridge_path = Path(__file__).resolve().parent / "run_ext_bridge.pyw"
        loader = importlib.machinery.SourceFileLoader("run_ext_bridge_mod", str(bridge_path))
        spec = importlib.util.spec_from_loader(loader.name, loader)
        mod = importlib.util.module_from_spec(spec)
        loader.exec_module(mod)

        ext_only, cf_none = mod.build_bridge_commands(
            host="127.0.0.1", port=8771, cloudflared_bin=None, tunnel_config=None, python_exe="python"
        )
        self.assertIn("ext_api.py", ext_only[3])
        self.assertIsNone(cf_none)

        _, cf_cmd = mod.build_bridge_commands(
            host="127.0.0.1",
            port=8771,
            cloudflared_bin="cloudflared.exe",
            tunnel_config="config.yml",
            python_exe="python",
        )
        self.assertEqual(cf_cmd, ["cloudflared.exe", "tunnel", "--config", "config.yml", "--no-autoupdate", "run"])


if __name__ == "__main__":
    unittest.main()
