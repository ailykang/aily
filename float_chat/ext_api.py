#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Standalone Inbound External Agent API for float_chat (AILY OSS).

Allows external hosted agents (e.g., custom bots or cloud assistants)
to read float_chat rooms/messages and post replies using Bearer token auth,
without relying on any third-party relay service.

Endpoints:
  GET  /api/ext/health
  GET  /api/ext/rooms
  GET  /api/ext/rooms/<room_id>/messages?limit=30&after=0
  POST /api/ext/rooms/<room_id>/messages   {"content": "...", "mentions": ["agy"]}  (mentions optional)
  GET  /api/ext/mailbox/messages           (allowlisted bridge operators only)
  POST /api/ext/mailbox/messages           (allowlisted bridge operators only)
  GET/POST /mailbox, /mailbox/*            (isolated browser-auth mailbox UI/API)

Tokens are stored locally in `ext_api_tokens.local.json` (git-ignored).
"""
import argparse
from contextlib import contextmanager
import hmac
import json
import delivery_status as delivery
import re
import secrets
import sqlite3
import sys
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))
import isolated_mailbox  # noqa: E402

DEFAULT_DB = BASE_DIR / "float_chat.sqlite3"
DEFAULT_MAILBOX_DB = BASE_DIR / "isolated_mailbox.sqlite3"
DEFAULT_TOKENS_FILE = BASE_DIR / "ext_api_tokens.local.json"
MAX_BODY_BYTES = 64 * 1024
MAX_CONTENT_CHARS = 12000


def _ensure_engine():
    if str(BASE_DIR) not in sys.path:
        sys.path.insert(0, str(BASE_DIR))
    import engine as eng
    return eng


def load_tokens(tokens_file=None):
    path = Path(tokens_file) if tokens_file else DEFAULT_TOKENS_FILE
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


DEFAULT_TOKEN_ROOMS = ("main",)


def issue_token(agent_id, display_name, tokens_file=None, rooms=None, scope=None):
    """Create or rotate a Bearer token for an external agent."""
    path = Path(tokens_file) if tokens_file else DEFAULT_TOKENS_FILE
    tokens = load_tokens(path)
    token = "fc_ext_" + secrets.token_urlsafe(32)
    entry = {
        "agent_id": agent_id,
        "name": display_name,
        "token": token,
        "created_at": time.time(),
    }
    if scope == isolated_mailbox.MAILBOX_SCOPE:
        entry["scope"] = isolated_mailbox.MAILBOX_SCOPE
        entry["rooms"] = []
        entry["allowed_rooms"] = [isolated_mailbox.MAILBOX_ROOM_ID]
    else:
        if rooms is not None:
            entry["rooms"] = rooms
        if scope:
            entry["scope"] = str(scope)
    tokens[agent_id] = entry
    path.write_text(json.dumps(tokens, ensure_ascii=False, indent=2), encoding="utf-8")
    return token


def external_mention_status(content, sender, private_room=False):
    """Receipt-time observation only. Never send or schedule notifications here."""
    tags=set(re.findall(r"(?<![\w@])@([\w-]+)",content,re.I))
    tags={tag.lower() for tag in tags}
    tags-= {"aily","codex","claude","agy","grok","all","user","owner","system"}
    out=[]
    for tag in sorted(tags):
        target = "dot" if tag in {"dot","닷츠","엘리닷","엘리"} else tag
        if any(row["target"]==target for row in out):continue
        status="mentioned"
        # No external wake transport is promised by the public standalone API.
        out.append({"target":target,"status":status,"delivery_verified":False})
    return out

def agent_rooms(agent):
    """None means every room. Missing rooms keeps existing tokens on main only; explicit [] denies all rooms."""
    if not isinstance(agent, dict):
        return list(DEFAULT_TOKEN_ROOMS)
    if isolated_mailbox.is_mailbox_scoped_agent(agent):
        return []
    if "rooms" not in agent:
        return list(DEFAULT_TOKEN_ROOMS)
    raw = agent.get("rooms")
    if raw is None or raw == "":
        return list(DEFAULT_TOKEN_ROOMS)
    if raw == "*" or raw == ["*"]:
        return None
    if isinstance(raw, str):
        return [raw]
    if isinstance(raw, (list, tuple)):
        return [str(item) for item in raw if str(item).strip()]
    return list(DEFAULT_TOKEN_ROOMS)


def can_access_room(agent, room_id, db_path=None):
    # Rooms made by the owner web tool remain private until a separate explicit
    # invitation/permission lifecycle is introduced. Legacy wildcard grants
    # continue to cover existing legacy rooms; they do not silently expand here.
    if db_path is not None:
        with _connect(db_path) as conn:
            flag = conn.execute("SELECT value FROM room_settings WHERE room_id=? AND key IN ('owner_tools_private','archived') AND value='1'", (room_id,)).fetchone()
        if flag and flag[0] == '1':
            return False
    allowed = agent_rooms(agent)
    return allowed is None or room_id in allowed


def authenticate(auth_header, tokens_file=None):
    if not auth_header or not auth_header.startswith("Bearer "):
        return None
    supplied = auth_header[7:].strip()
    if not supplied:
        return None
    for info in load_tokens(tokens_file).values():
        if not isinstance(info, dict) or info.get("revoked"):
            continue
        expected = str(info.get("token") or "")
        if expected and hmac.compare_digest(supplied, expected):
            return info
    return None


@contextmanager
def _connect(db_path):
    conn = sqlite3.connect(str(db_path), timeout=10)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
    finally:
        conn.close()


def make_handler(
    db_path=DEFAULT_DB,
    tokens_file=DEFAULT_TOKENS_FILE,
    mailbox_db_path=None,
    mailbox_allowed_hosts=None,
    mailbox_allow_http_hosts=None,
    mailbox_session_ttl=isolated_mailbox.SESSION_TTL_SECONDS,
    mailbox_now_fn=time.time,
    mailbox_rate_limiter=None,
    mailbox_trusted_proxies=isolated_mailbox.TRUSTED_PROXY_PEERS,
    mailbox_bridge_operators=None,
):
    resolved_mailbox_db = (
        Path(mailbox_db_path)
        if mailbox_db_path is not None
        else Path(db_path).with_name("isolated_mailbox.sqlite3")
    )
    mailbox_ctrl = isolated_mailbox.IsolatedMailboxController(
        mailbox_db_path=resolved_mailbox_db,
        load_tokens_fn=lambda: load_tokens(tokens_file),
        allowed_hosts=mailbox_allowed_hosts,
        allow_http_hosts=mailbox_allow_http_hosts,
        session_ttl_seconds=mailbox_session_ttl,
        now_fn=mailbox_now_fn,
        login_rate_limiter=mailbox_rate_limiter,
        trusted_proxies=mailbox_trusted_proxies,
        bridge_operators=mailbox_bridge_operators,
    )

    class ExtAPIHandler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            pass

        def _json(self, status, payload):
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(raw)

        def _require_auth(self, allow_mailbox_scope=False):
            agent = authenticate(self.headers.get("Authorization", ""), tokens_file)
            if not agent:
                self._json(401, {"error": "unauthorized"})
                return None
            if not allow_mailbox_scope and isolated_mailbox.is_mailbox_scoped_agent(agent):
                self._json(403, {"error": "scope_forbidden"})
                return None
            return agent

        def _read_optional_json(self, limit):
            try:
                length = int(self.headers.get("Content-Length") or "0")
            except ValueError:
                return None
            if length < 0 or length > limit:
                return None
            if length == 0:
                return {}
            try:
                data = json.loads(self.rfile.read(length).decode("utf-8"))
            except Exception:
                return None
            return data if isinstance(data, dict) else None

        def do_GET(self):
            parsed = urllib.parse.urlsplit(self.path)
            path = parsed.path.rstrip("/")
            qs = urllib.parse.parse_qs(parsed.query)

            if path == "/mailbox" or path.startswith("/mailbox/"):
                return mailbox_ctrl.handle_get(self, parsed)

            if path == "/api/ext/health":
                return self._json(200, {"ok": True, "service": "float_chat_ext_api"})

            agent = self._require_auth()
            if not agent:
                return

            if path == "/api/ext/mailbox/messages":
                if not isolated_mailbox.is_mailbox_bridge_operator(agent, mailbox_ctrl.bridge_operators):
                    return self._json(403, {"error": "mailbox_operator_only"})
                try:
                    limit = max(1, min(100, int((qs.get("limit") or ["50"])[0])))
                    after = float((qs.get("after") or ["0"])[0])
                except ValueError:
                    return self._json(400, {"error": "invalid query parameters"})
                items = mailbox_ctrl.store.list_messages(limit=limit, after=after)
                return self._json(200, {"room_id": isolated_mailbox.MAILBOX_ROOM_ID, "messages": items})

            if path == "/api/ext/rooms":
                with _connect(db_path) as conn:
                    rows = conn.execute("SELECT id, name, workdir, created FROM rooms ORDER BY created ASC").fetchall()
                rooms = [dict(r) for r in rows if can_access_room(agent, r["id"], db_path)]
                return self._json(200, {"rooms": rooms})

            parts = [p for p in path.split("/") if p]
            # /api/ext/rooms/<room_id>/messages
            if len(parts) == 5 and parts[:3] == ["api", "ext", "rooms"] and parts[4] == "messages":
                room_id = parts[3]
                if not can_access_room(agent, room_id, db_path):
                    return self._json(403, {"error": "room_forbidden"})
                try:
                    limit = max(1, min(100, int((qs.get("limit") or ["30"])[0])))
                    after = float((qs.get("after") or ["0"])[0])
                except ValueError:
                    return self._json(400, {"error": "invalid query parameters"})
                with _connect(db_path) as conn:
                    rows = conn.execute(
                        "SELECT id, room_id, sender, role, content, status, created, meta_json "
                        "FROM messages WHERE room_id = ? AND created > ? "
                        "ORDER BY created DESC LIMIT ?",
                        (room_id, after, limit),
                    ).fetchall()
                items=[]
                for row in reversed(rows):
                    item=dict(row)
                    try: meta=json.loads(item.pop("meta_json") or "{}")
                    except (TypeError,ValueError):meta={}
                    item.update(delivery.message_fields(item,meta))
                    items.append(item)
                return self._json(200, {"room_id": room_id, "messages": items})

            return self._json(404, {"error": "not_found"})

        def do_POST(self):
            parsed = urllib.parse.urlsplit(self.path)
            path = parsed.path.rstrip("/")
            if path == "/mailbox" or path.startswith("/mailbox/"):
                return mailbox_ctrl.handle_post(self, parsed)

            agent = self._require_auth()
            if not agent:
                return

            if path == "/api/ext/mailbox/messages":
                if not isolated_mailbox.is_mailbox_bridge_operator(agent, mailbox_ctrl.bridge_operators):
                    return self._json(403, {"error": "mailbox_operator_only"})
                body = self._read_optional_json(isolated_mailbox.MAX_REPLY_BODY_BYTES)
                if not body:
                    return self._json(400, {"error": "invalid_json"})
                saved = mailbox_ctrl.store.add_brief(
                    content=body.get("content"),
                    title=body.get("title", ""),
                    sender="operator",
                    kind=body.get("kind", "brief"),
                )
                if not saved:
                    return self._json(400, {"error": "invalid_content"})
                return self._json(201, {"ok": True, "message": saved})

            parts = [p for p in path.split("/") if p]
            if not (len(parts) == 5 and parts[:3] == ["api", "ext", "rooms"] and parts[4] == "messages"):
                return self._json(404, {"error": "not_found"})

            room_id = parts[3]
            if not can_access_room(agent, room_id, db_path):
                return self._json(403, {"error": "room_forbidden"})
            try:
                length = int(self.headers.get("Content-Length") or "0")
            except ValueError:
                return self._json(400, {"error": "invalid content-length"})
            if length <= 0 or length > MAX_BODY_BYTES:
                return self._json(400, {"error": "body_too_large_or_empty"})
            try:
                body = json.loads(self.rfile.read(length).decode("utf-8"))
            except Exception:
                return self._json(400, {"error": "invalid_json"})

            content = str(body.get("content") or "").strip()
            if not content or len(content) > MAX_CONTENT_CHARS:
                return self._json(400, {"error": "invalid_content"})

            explicit_mentions = body.get("mentions", None)
            if explicit_mentions is not None:
                if not isinstance(explicit_mentions, list) or not all(isinstance(x, str) for x in explicit_mentions):
                    return self._json(400, {"error": "invalid_mentions"})

            eng = _ensure_engine()
            targets = [t for t in eng.parse_external_mentions(content, explicit_mentions=explicit_mentions) if t in eng.FloatChatEngine(db_path=db_path).selected_room_agents(room_id)]
            requested_targets=list(targets)
            triggered = bool(targets)
            external_status = external_mention_status(content, agent["agent_id"])

            msg_id = secrets.token_hex(8)
            now = time.time()
            sender = agent["agent_id"]
            meta = json.dumps({"external_agent": True, "display_name": agent["name"], "external_mentions": external_status}, ensure_ascii=False)
            with _connect(db_path) as conn:
                conn.execute('BEGIN IMMEDIATE')
                exists = conn.execute("SELECT 1 FROM rooms WHERE id = ? AND NOT EXISTS(SELECT 1 FROM room_settings s WHERE s.room_id=rooms.id AND s.key='archived' AND s.value='1')", (room_id,)).fetchone()
                if not exists:
                    return self._json(404, {"error": "room_not_found"})
                conn.execute(
                    "INSERT INTO messages (id, room_id, sender, role, content, status, meta_json, created) "
                    "VALUES (?, ?, ?, 'assistant', ?, 'done', ?, ?)",
                    (msg_id, room_id, sender, content, meta, now),
                )
                conn.commit()
            if triggered:
                trigger_payload = json.dumps(
                    {
                        "msg_id": msg_id,
                        "sender": sender,
                        "display_name": agent["name"],
                        "targets": targets,
                        "content": content,
                    },
                    ensure_ascii=False,
                )
                triggered=bool(eng.FloatChatEngine(db_path=db_path).enqueue_command(room_id, "ext_trigger", trigger_payload))
                if not triggered:targets=[]
            return self._json(
                201,
                {
                    "ok": True,
                    "id": msg_id,
                    "room_id": room_id,
                    "sender": sender,
                    "triggered": triggered,
                    "execution_receipt": delivery.dispatch_receipt(requested_targets,targets),
                    "local_triggered": triggered,
                    "local_targets": targets,
                    "external_mentions": external_status,
                    "targets": targets,
                    "created": now,
                },
            )

    return ExtAPIHandler


def main():
    ap = argparse.ArgumentParser(description="float_chat External Agent API Server")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8771)
    ap.add_argument("--db", default=str(DEFAULT_DB))
    ap.add_argument("--mailbox-db", default=None, help="Isolated mailbox SQLite path (default: next to --db)")
    ap.add_argument("--tokens", default=str(DEFAULT_TOKENS_FILE))
    ap.add_argument("--issue", nargs=2, metavar=("AGENT_ID", "DISPLAY_NAME"), help="Issue a Bearer token and exit")
    ap.add_argument("--scope", default=None, help="Optional token scope when using --issue (e.g. mailbox_only)")
    ap.add_argument("--no-print", action="store_true", help="Do not print the issued token to stdout")
    args = ap.parse_args()

    if args.issue:
        tok = issue_token(args.issue[0], args.issue[1], args.tokens, scope=args.scope)
        if args.no_print:
            print(
                json.dumps(
                    {
                        "ok": True,
                        "agent_id": args.issue[0],
                        "name": args.issue[1],
                        "scope": args.scope,
                        "written": True,
                    },
                    ensure_ascii=False,
                )
            )
        else:
            print(json.dumps({"agent_id": args.issue[0], "name": args.issue[1], "token": tok}, ensure_ascii=False))
        return

    server = ThreadingHTTPServer(
        (args.host, args.port),
        make_handler(args.db, args.tokens, mailbox_db_path=args.mailbox_db),
    )
    print(f"float_chat External Agent API listening on http://{args.host}:{args.port}", flush=True)
    try:
        server.serve_forever()
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
