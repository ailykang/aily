#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Isolated Browser-Auth Mailbox UI & API for float_chat (AILY OSS).

Security boundaries enforced at the server layer:
- Dedicated SQLite database (`isolated_mailbox.sqlite3`), physically separate from `float_chat.sqlite3`.
- Hard-coded single isolated room (`isolated_mailbox`); reading/writing `main` or any other
  talk-room is structurally impossible.
- Token authentication strictly requires `scope == "mailbox_only"`, non-revoked status,
  and high-entropy token length (>= 32 chars); full-privilege or room tokens are rejected at `/mailbox/login`.
- Login failure rate limiting enforces both per-client and global sliding-window caps,
  honoring proxy client IP headers ONLY from trusted loopback peers (`127.0.0.1`, `::1`).
- Secrets are never accepted in URL query parameters and never echoed into cookies,
  HTML, JSON responses, or logs.
- Browser session uses opaque server-side session IDs in `HttpOnly; Secure; SameSite=Strict`
  cookies + per-session CSRF tokens + strict HTTPS Same-Origin checks (Origin or Referer required).
- Active sessions are validated on every request against session expiry AND current token
  validity (revocation/rotation immediately invalidates live sessions using a keyed HMAC digest
  without storing the raw token in session memory).
- All responses carry `Cache-Control: no-store`, `X-Robots-Tag: noindex, nofollow, noarchive`,
  `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: same-origin`,
  and a strict nonce-based Content-Security-Policy.
- Replies require explicit user confirmation (`confirmed: true`), enforce `sender = "mailbox"`,
  apply strict length & control-character sanitization, HTML-escape output, and NEVER
  trigger any local agent mentions (`enqueue_command` / `ext_trigger` is never imported or called).
"""
from collections import deque
from contextlib import contextmanager
import datetime
import hashlib
import hmac
import html
from http.cookies import SimpleCookie
import ipaddress
import json
import os
import re
import secrets
import sqlite3
import threading
import time
import urllib.parse
from pathlib import Path

MAILBOX_ROOM_ID = "isolated_mailbox"
MAILBOX_SCOPE = "mailbox_only"
MAILBOX_SENDER = "mailbox"
DEFAULT_BRIDGE_OPERATORS = frozenset(
    name.strip()
    for name in os.environ.get("FLOAT_CHAT_MAILBOX_OPERATORS", "owner,operator").split(",")
    if name.strip()
)
ALLOWED_BRIEF_SENDERS = frozenset({"operator", "system"})
ALLOWED_KINDS = frozenset({"brief", "reply", "note"})

COOKIE_NAME = "mailbox_session"
SESSION_TTL_SECONDS = 8 * 3600
MAX_SESSIONS = 64

# High-entropy dedicated token requirement (issue_token uses fc_ext_ + 32-byte urlsafe = 50 chars)
MIN_MAILBOX_TOKEN_CHARS = 32

# Login failure rate limiting (sliding window)
LOGIN_RL_WINDOW_SECONDS = 300
LOGIN_RL_MAX_CLIENT_FAILURES = 5
LOGIN_RL_MAX_GLOBAL_FAILURES = 20
LOGIN_RL_MAX_TRACKED_CLIENTS = 1024
TRUSTED_PROXY_PEERS = frozenset({"127.0.0.1", "::1"})

MAX_LOGIN_BODY_BYTES = 2 * 1024
MAX_REPLY_BODY_BYTES = 16 * 1024
MAX_TITLE_CHARS = 160
MAX_CONTENT_CHARS = 4000

FORBIDDEN_URL_PARAMS = frozenset(
    {"token", "auth", "authorization", "key", "api_key", "apikey", "secret", "password", "cookie", "session"}
)

# 제어 문자(\n, \r, \t 제외) 제거용
_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

WELCOME_NOTICE = {
    "id": "welcome-synthetic",
    "room_id": MAILBOX_ROOM_ID,
    "sender": "system",
    "kind": "note",
    "title": "격리 웹 메일박스 (Isolated Mailbox 안내)",
    "content": (
        "이 화면은 메인 톡방·다른 업무방·임의 에이전트 호출과 물리적으로 분리된 전용 창구(isolated_mailbox)입니다. "
        "운영자가 전달한 업무 브리프 열람과 확인된 회신(발신: mailbox)만 저장됩니다."
    ),
    "created": 0.0,
    "synthetic": True,
}


def sanitize_text(value, max_chars):
    """Strip disallowed control characters and enforce strict length bounds."""
    if not isinstance(value, str):
        return None
    cleaned = _CTRL_RE.sub("", value).replace("\r\n", "\n").replace("\r", "\n").strip()
    if len(cleaned) > max_chars:
        return None
    return cleaned


def _normalize_ip(raw_ip):
    if not isinstance(raw_ip, str):
        return None
    cand = raw_ip.strip()
    if not cand:
        return None
    try:
        return str(ipaddress.ip_address(cand))
    except ValueError:
        return None


def resolve_client_ip(peer_ip, headers, trusted_proxies=TRUSTED_PROXY_PEERS):
    """Resolve client IP respecting proxy trust boundary.

    Only trusts `CF-Connecting-IP` when the TCP peer is in `trusted_proxies`
    (e.g., local cloudflared tunnel on 127.0.0.1 / ::1). Untrusted peers cannot
    spoof client IPs via headers.
    """
    norm_peer = _normalize_ip(peer_ip) or "unknown"
    if norm_peer in trusted_proxies and headers is not None:
        cf_ip = _normalize_ip(headers.get("CF-Connecting-IP", ""))
        if cf_ip:
            return cf_ip
    return norm_peer


class LoginRateLimiter:
    """Thread-safe sliding-window login failure limiter (per-client + global)."""

    def __init__(
        self,
        window_seconds=LOGIN_RL_WINDOW_SECONDS,
        max_client_failures=LOGIN_RL_MAX_CLIENT_FAILURES,
        max_global_failures=LOGIN_RL_MAX_GLOBAL_FAILURES,
        max_clients=LOGIN_RL_MAX_TRACKED_CLIENTS,
        now_fn=time.time,
    ):
        self.window_seconds = int(window_seconds)
        self.max_client_failures = int(max_client_failures)
        self.max_global_failures = int(max_global_failures)
        self.max_clients = int(max_clients)
        self.now_fn = now_fn
        self._lock = threading.Lock()
        self._global_fails = deque()
        self._client_fails = {}

    def _prune_locked(self, now):
        cutoff = now - self.window_seconds
        while self._global_fails and self._global_fails[0] <= cutoff:
            self._global_fails.popleft()
        empty_keys = []
        for key, dq in self._client_fails.items():
            while dq and dq[0] <= cutoff:
                dq.popleft()
            if not dq:
                empty_keys.append(key)
        for key in empty_keys:
            self._client_fails.pop(key, None)

    def check_blocked(self, client_key):
        """Return retry_after seconds (> 0) if blocked, else 0."""
        now = float(self.now_fn())
        with self._lock:
            self._prune_locked(now)
            retry_global = 0
            if len(self._global_fails) >= self.max_global_failures:
                retry_global = max(1, int(self.window_seconds - (now - self._global_fails[0])) + 1)
            dq = self._client_fails.get(client_key)
            retry_client = 0
            if dq and len(dq) >= self.max_client_failures:
                retry_client = max(1, int(self.window_seconds - (now - dq[0])) + 1)
            return max(retry_global, retry_client)

    def record_failure(self, client_key):
        """Record a failed login attempt (never stores secrets)."""
        now = float(self.now_fn())
        with self._lock:
            self._prune_locked(now)
            self._global_fails.append(now)
            if client_key not in self._client_fails and len(self._client_fails) >= self.max_clients:
                oldest = min(self._client_fails, key=lambda k: self._client_fails[k][-1])
                self._client_fails.pop(oldest, None)
            dq = self._client_fails.setdefault(client_key, deque())
            dq.append(now)

    def record_success(self, client_key):
        """Clear per-client failures on legitimate login."""
        with self._lock:
            self._client_fails.pop(client_key, None)


class IsolatedMailboxStore:
    """Dedicated SQLite store strictly scoped to `isolated_mailbox`."""

    def __init__(self, db_path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    @contextmanager
    def _connect(self):
        conn = sqlite3.connect(str(self.db_path), timeout=10)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
        finally:
            conn.close()

    def _init_db(self):
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS mailbox_messages (
                    id TEXT PRIMARY KEY,
                    room_id TEXT NOT NULL CHECK (room_id = 'isolated_mailbox'),
                    sender TEXT NOT NULL CHECK (sender IN ('mailbox', 'operator', 'system')),
                    kind TEXT NOT NULL CHECK (kind IN ('brief', 'reply', 'note')),
                    title TEXT NOT NULL DEFAULT '',
                    content TEXT NOT NULL,
                    meta_json TEXT NOT NULL DEFAULT '{}',
                    created REAL NOT NULL
                )
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_mailbox_messages_created ON mailbox_messages(room_id, created)"
            )
            conn.commit()

    def list_messages(self, limit=50, after=0.0):
        clamped = max(1, min(100, int(limit)))
        after_ts = float(after)
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT id, room_id, sender, kind, title, content, created "
                "FROM mailbox_messages WHERE room_id = ? AND created > ? "
                "ORDER BY created DESC LIMIT ?",
                (MAILBOX_ROOM_ID, after_ts, clamped),
            ).fetchall()
        return [dict(r) for r in reversed(rows)]

    def add_reply(self, content, title=""):
        """Store a mailbox reply with server-enforced sender='mailbox' and zero agent triggers."""
        clean_content = sanitize_text(content, MAX_CONTENT_CHARS)
        clean_title = sanitize_text(title if title is not None else "", MAX_TITLE_CHARS)
        if not clean_content or clean_title is None:
            return None
        msg_id = "reply_" + secrets.token_hex(8)
        now = time.time()
        meta = json.dumps(
            {"isolated_mailbox": True, "mentions_disabled": True, "trigger_blocked": True},
            ensure_ascii=False,
        )
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO mailbox_messages (id, room_id, sender, kind, title, content, meta_json, created) "
                "VALUES (?, ?, ?, 'reply', ?, ?, ?, ?)",
                (msg_id, MAILBOX_ROOM_ID, MAILBOX_SENDER, clean_title, clean_content, meta, now),
            )
            conn.commit()
        return {
            "id": msg_id,
            "room_id": MAILBOX_ROOM_ID,
            "sender": MAILBOX_SENDER,
            "kind": "reply",
            "title": clean_title,
            "content": clean_content,
            "created": now,
        }

    def add_brief(self, content, title="", sender="operator", kind="brief"):
        """Store an operator-approved brief or note in the isolated mailbox."""
        if sender not in ALLOWED_BRIEF_SENDERS:
            return None
        if kind not in ALLOWED_KINDS or kind == "reply":
            return None
        clean_content = sanitize_text(content, MAX_CONTENT_CHARS)
        clean_title = sanitize_text(title if title is not None else "", MAX_TITLE_CHARS)
        if not clean_content or clean_title is None:
            return None
        msg_id = "brief_" + secrets.token_hex(8)
        now = time.time()
        meta = json.dumps({"isolated_mailbox": True, "dispatched_by": sender}, ensure_ascii=False)
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO mailbox_messages (id, room_id, sender, kind, title, content, meta_json, created) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (msg_id, MAILBOX_ROOM_ID, sender, kind, clean_title, clean_content, meta, now),
            )
            conn.commit()
        return {
            "id": msg_id,
            "room_id": MAILBOX_ROOM_ID,
            "sender": sender,
            "kind": kind,
            "title": clean_title,
            "content": clean_content,
            "created": now,
        }


class MailboxSessionStore:
    """In-memory opaque browser session and CSRF token registry with live revocation checks."""

    def __init__(self, ttl_seconds=SESSION_TTL_SECONDS, max_sessions=MAX_SESSIONS, now_fn=time.time):
        self.ttl_seconds = int(ttl_seconds)
        self.max_sessions = int(max_sessions)
        self.now_fn = now_fn
        self._fp_key = secrets.token_bytes(32)
        self._lock = threading.Lock()
        self._sessions = {}

    def fingerprint(self, token_str):
        return hmac.new(self._fp_key, str(token_str).encode("utf-8"), hashlib.sha256).hexdigest()

    def _prune_locked(self, now):
        expired = [sid for sid, rec in self._sessions.items() if rec["expires_at"] <= now]
        for sid in expired:
            self._sessions.pop(sid, None)
        while len(self._sessions) >= self.max_sessions:
            oldest = min(self._sessions, key=lambda k: self._sessions[k]["created_at"])
            self._sessions.pop(oldest, None)

    def create(self, agent_id, display_name, token_fp):
        now = float(self.now_fn())
        sid = secrets.token_urlsafe(32)
        csrf = secrets.token_urlsafe(32)
        record = {
            "sid": sid,
            "agent_id": MAILBOX_SENDER,
            "display_name": str(display_name or "Mailbox Guest"),
            "scope": MAILBOX_SCOPE,
            "csrf_token": csrf,
            "token_fp": str(token_fp),
            "created_at": now,
            "expires_at": now + self.ttl_seconds,
        }
        with self._lock:
            self._prune_locked(now)
            self._sessions[sid] = record
        return dict(record)

    def get_by_cookie_header(self, cookie_header, tokens_dict=None):
        """Resolve session cookie, enforcing both TTL expiry and live token revocation/rotation."""
        if not cookie_header:
            return None
        cookie = SimpleCookie()
        try:
            cookie.load(cookie_header)
        except Exception:
            return None
        morsel = cookie.get(COOKIE_NAME)
        if not morsel or not morsel.value:
            return None
        supplied = morsel.value.strip()
        if not supplied:
            return None
        now = float(self.now_fn())
        matched = None
        with self._lock:
            for sid, rec in list(self._sessions.items()):
                if rec["expires_at"] <= now:
                    self._sessions.pop(sid, None)
                    continue
                if hmac.compare_digest(supplied, sid):
                    matched = dict(rec)
                    break
        if not matched:
            return None
        if tokens_dict is not None:
            if not self._is_token_fp_still_active(matched.get("token_fp", ""), tokens_dict):
                self.destroy(matched["sid"])
                return None
        return matched

    def _is_token_fp_still_active(self, expected_fp, tokens_dict):
        if not expected_fp or not isinstance(tokens_dict, dict):
            return False
        for info in tokens_dict.values():
            if not isinstance(info, dict):
                continue
            if info.get("revoked"):
                continue
            if info.get("scope") != MAILBOX_SCOPE:
                continue
            tok = str(info.get("token") or "")
            if len(tok) < MIN_MAILBOX_TOKEN_CHARS:
                continue
            if hmac.compare_digest(expected_fp, self.fingerprint(tok)):
                return True
        return False

    def destroy(self, sid):
        if not sid:
            return
        with self._lock:
            self._sessions.pop(sid, None)

    @staticmethod
    def verify_csrf(session, supplied_csrf):
        if not session or not isinstance(supplied_csrf, str) or not supplied_csrf:
            return False
        expected = str(session.get("csrf_token") or "")
        return bool(expected) and hmac.compare_digest(supplied_csrf.strip(), expected)


def is_mailbox_scoped_agent(agent_info):
    """Return True iff the token record is restricted to `mailbox_only`."""
    if not isinstance(agent_info, dict):
        return False
    if agent_info.get("scope") == MAILBOX_SCOPE:
        return True
    if agent_info.get("agent_id") == MAILBOX_SENDER:
        return True
    return False


def is_mailbox_bridge_operator(agent_info, allowed_operators=None):
    """Return True ONLY for allowlisted operators who are not revoked or mailbox_only."""
    if not isinstance(agent_info, dict):
        return False
    if agent_info.get("revoked"):
        return False
    if is_mailbox_scoped_agent(agent_info):
        return False
    operators = DEFAULT_BRIDGE_OPERATORS if allowed_operators is None else frozenset(allowed_operators)
    return str(agent_info.get("agent_id") or "") in operators


def verify_mailbox_login_token(supplied_token, tokens_dict):
    """Verify a login token against tokens_dict.

    Returns (status_code, agent_or_error):
      - (200, agent_info) for a valid, non-revoked, high-entropy `mailbox_only` token
      - (403, "mailbox_scope_required") if a valid non-mailbox token was submitted
      - (401, "invalid_token") otherwise (including revoked or low-entropy tokens)
    """
    if not isinstance(supplied_token, str):
        return 401, "invalid_token"
    candidate = supplied_token.strip()
    if len(candidate) < MIN_MAILBOX_TOKEN_CHARS:
        return 401, "invalid_token"
    matched = None
    for info in (tokens_dict or {}).values():
        if not isinstance(info, dict):
            continue
        if info.get("revoked"):
            continue
        expected = str(info.get("token") or "")
        if len(expected) < MIN_MAILBOX_TOKEN_CHARS:
            continue
        if hmac.compare_digest(candidate, expected):
            matched = info
            break
    if not matched:
        return 401, "invalid_token"
    if matched.get("scope") != MAILBOX_SCOPE:
        return 403, "mailbox_scope_required"
    return 200, {
        "agent_id": MAILBOX_SENDER,
        "name": str(matched.get("name") or "Mailbox Guest"),
        "scope": MAILBOX_SCOPE,
    }


def has_forbidden_url_secret(query_string):
    if not query_string:
        return False
    parsed = urllib.parse.parse_qs(query_string, keep_blank_values=True)
    return any(k.lower() in FORBIDDEN_URL_PARAMS for k in parsed)


def is_same_origin(headers, allowed_hosts=None, allow_http_hosts=None):
    """Strict browser Same-Origin enforcement for state-changing POST requests.

    Rules:
    - Request MUST provide a `Host` header AND either `Origin` or `Referer`.
    - If neither `Origin` nor `Referer` is present -> REJECT (False).
    - If `allowed_hosts` is configured, `Host` must be in `allowed_hosts`.
    - `scheme` MUST be `https`, UNLESS `Host` is explicitly listed in `allow_http_hosts`
      (used only for local isolated testing).
    - If `Origin` is present, its scheme & netloc must match (even if Referer is also set).
    - Otherwise `Referer` scheme & netloc must match.
    """
    host = (headers.get("Host") or "").strip().lower()
    if not host:
        return False
    if allowed_hosts is not None:
        allowed_norm = {h.strip().lower() for h in allowed_hosts if h}
        if host not in allowed_norm:
            return False

    http_hosts = {h.strip().lower() for h in (allow_http_hosts or ()) if h}
    allowed_schemes = {"https", "http"} if host in http_hosts else {"https"}

    origin = (headers.get("Origin") or "").strip()
    referer = (headers.get("Referer") or "").strip()
    if not origin and not referer:
        return False

    if origin:
        if origin.lower() == "null":
            return False
        parsed = urllib.parse.urlsplit(origin)
        if parsed.scheme.lower() not in allowed_schemes:
            return False
        if parsed.netloc.lower() != host:
            return False
        return True

    parsed = urllib.parse.urlsplit(referer)
    if parsed.scheme.lower() not in allowed_schemes:
        return False
    if parsed.netloc.lower() != host:
        return False
    return True


def format_session_cookie(sid, max_age=SESSION_TTL_SECONDS):
    return f"{COOKIE_NAME}={sid}; Path=/mailbox; HttpOnly; Secure; SameSite=Strict; Max-Age={int(max_age)}"


def format_clear_cookie():
    return f"{COOKIE_NAME}=; Path=/mailbox; HttpOnly; Secure; SameSite=Strict; Max-Age=0"


def security_headers(nonce=None):
    script_src = f"'nonce-{nonce}'" if nonce else "'none'"
    csp = (
        f"default-src 'none'; "
        f"style-src 'unsafe-inline'; "
        f"script-src {script_src}; "
        f"connect-src 'self'; "
        f"form-action 'self'; "
        f"frame-ancestors 'none'; "
        f"base-uri 'none'"
    )
    return {
        "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
        "Pragma": "no-cache",
        "X-Robots-Tag": "noindex, nofollow, noarchive",
        "X-Content-Type-Options": "nosniff",
        "X-Frame-Options": "DENY",
        "Referrer-Policy": "same-origin",
        "Content-Security-Policy": csp,
    }


def _fmt_time(ts):
    if not ts:
        return "안내"
    return datetime.datetime.fromtimestamp(float(ts)).strftime("%Y-%m-%d %H:%M")


def render_login_html(error_msg=""):
    err_block = (
        f'<p class="err" role="alert">{html.escape(error_msg, quote=True)}</p>'
        if error_msg
        else ""
    )
    return f"""<!DOCTYPE html>
<html lang="ko">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex, nofollow, noarchive">
<title>격리 웹 메일박스 · 로그인</title>
<style>
  * {{ box-sizing: border-box; }}
  body {{ margin: 0; background: #0b1020; color: #e2e8f0; font-family: -apple-system, BlinkMacSystemFont, "Malgun Gothic", sans-serif; min-height: 100vh; display: grid; place-items: center; padding: 20px; }}
  main {{ width: 100%; max-width: 440px; background: #131b31; border: 1px solid #263354; border-radius: 14px; padding: 24px; }}
  h1 {{ margin: 0 0 8px; font-size: 1.25rem; color: #f8fafc; }}
  p {{ margin: 0 0 14px; font-size: 0.9rem; line-height: 1.55; color: #cbd5e1; }}
  .badge {{ display: inline-block; margin-bottom: 12px; padding: 3px 9px; border-radius: 999px; background: #1e293b; border: 1px solid #334155; font-size: 0.75rem; color: #93c5fd; }}
  label {{ display: block; font-size: 0.85rem; font-weight: 700; margin-bottom: 6px; }}
  input[type="password"] {{ width: 100%; padding: 11px 12px; border-radius: 9px; border: 1px solid #3b4b75; background: #0b1020; color: #f8fafc; font-size: 0.95rem; margin-bottom: 12px; }}
  button {{ width: 100%; padding: 11px 14px; border: 0; border-radius: 9px; background: #2563eb; color: #fff; font-weight: 700; font-size: 0.95rem; cursor: pointer; }}
  .err {{ padding: 10px 12px; border-radius: 8px; background: #450a0a; border: 1px solid #991b1b; color: #fecaca; font-size: 0.86rem; }}
  .note {{ margin-top: 14px; font-size: 0.78rem; color: #94a3b8; }}
</style>
</head>
<body>
<main>
  <span class="badge">ISOLATED MAILBOX · isolated_mailbox</span>
  <h1>격리 웹 메일박스</h1>
  <p>외부 웹 브라우저 전용 격리 업무함입니다. 메인 톡방·다른 업무방·로컬 에이전트 호출과 완전히 분리되어 있습니다.</p>
  {err_block}
  <form method="POST" action="/mailbox/login" autocomplete="off">
    <label for="mailbox-token">메일박스 전용 액세스 토큰</label>
    <input id="mailbox-token" name="token" type="password" required autocomplete="off" spellcheck="false" placeholder="전용 토큰을 입력하세요">
    <button type="submit">전용 세션으로 로그인</button>
  </form>
  <p class="note">보안 안내: URL 주소창에 토큰을 입력하지 마세요. 일반 톡방 토큰은 이 화면에서 거부됩니다.</p>
</main>
</body>
</html>"""


def render_mailbox_html(session, messages, nonce):
    csrf = html.escape(session["csrf_token"], quote=True)
    name = html.escape(session["display_name"], quote=True)
    items = messages if messages else [WELCOME_NOTICE]
    cards = []
    for m in items:
        sender = html.escape(str(m.get("sender") or ""), quote=True)
        kind = html.escape(str(m.get("kind") or "note"), quote=True)
        title = html.escape(str(m.get("title") or ""), quote=True)
        content = html.escape(str(m.get("content") or ""), quote=True)
        ts = html.escape(_fmt_time(m.get("created")), quote=True)
        title_html = f"<h3>{title}</h3>" if title else ""
        cards.append(
            f'<article class="msg msg-{sender}">'
            f'<div class="meta"><strong>{sender}</strong><span>{kind} · {ts}</span></div>'
            f"{title_html}"
            f'<pre class="body">{content}</pre>'
            f"</article>"
        )
    cards_html = "\n".join(cards)

    return f"""<!DOCTYPE html>
<html lang="ko">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex, nofollow, noarchive">
<meta name="csrf-token" content="{csrf}">
<title>격리 웹 메일박스 · {name}</title>
<style>
  * {{ box-sizing: border-box; }}
  body {{ margin: 0; background: #0b1020; color: #e2e8f0; font-family: -apple-system, BlinkMacSystemFont, "Malgun Gothic", sans-serif; line-height: 1.55; }}
  header {{ background: #131b31; border-bottom: 1px solid #263354; padding: 14px 18px; display: flex; flex-wrap: wrap; align-items: center; gap: 10px; justify-content: space-between; }}
  header h1 {{ margin: 0; font-size: 1.05rem; color: #f8fafc; }}
  .pills {{ display: flex; flex-wrap: wrap; gap: 6px; }}
  .pill {{ padding: 3px 9px; border-radius: 999px; background: #1e293b; border: 1px solid #334155; font-size: 0.74rem; color: #93c5fd; }}
  .pill.safe {{ color: #86efac; border-color: #166534; }}
  main {{ max-width: 820px; margin: 0 auto; padding: 18px 16px 48px; display: grid; gap: 18px; }}
  section {{ background: #131b31; border: 1px solid #263354; border-radius: 12px; padding: 16px; }}
  h2 {{ margin: 0 0 12px; font-size: 0.98rem; color: #f8fafc; }}
  #feed {{ display: grid; gap: 10px; }}
  .msg {{ background: #0f172a; border: 1px solid #263354; border-radius: 10px; padding: 12px; }}
  .msg-mailbox {{ border-left: 3px solid #38bdf8; }}
  .msg-operator {{ border-left: 3px solid #a78bfa; }}
  .msg-system {{ border-left: 3px solid #94a3b8; }}
  .meta {{ display: flex; justify-content: space-between; font-size: 0.78rem; color: #94a3b8; margin-bottom: 6px; }}
  .msg h3 {{ margin: 0 0 6px; font-size: 0.92rem; color: #f8fafc; }}
  .body {{ margin: 0; white-space: pre-wrap; word-break: break-word; font-family: inherit; font-size: 0.9rem; color: #e2e8f0; }}
  label {{ display: block; font-size: 0.82rem; font-weight: 700; margin: 10px 0 4px; color: #cbd5e1; }}
  input[type="text"], textarea {{ width: 100%; padding: 10px 11px; border-radius: 8px; border: 1px solid #334155; background: #0b1020; color: #f8fafc; font: inherit; font-size: 0.92rem; }}
  textarea {{ min-height: 110px; resize: vertical; }}
  .counter {{ font-size: 0.76rem; color: #94a3b8; text-align: right; margin-top: 4px; }}
  .confirm-box {{ margin-top: 12px; padding: 12px; border-radius: 9px; background: #0f172a; border: 1px solid #3b4b75; display: none; }}
  .confirm-box.open {{ display: block; }}
  .preview-text {{ margin: 8px 0; padding: 8px; border-radius: 6px; background: #0b1020; white-space: pre-wrap; word-break: break-word; font-size: 0.86rem; }}
  .check-row {{ display: flex; align-items: flex-start; gap: 8px; font-size: 0.84rem; margin: 10px 0; cursor: pointer; }}
  .actions {{ display: flex; flex-wrap: wrap; gap: 8px; margin-top: 10px; }}
  button {{ padding: 9px 14px; border-radius: 8px; border: 1px solid #334155; background: #1e293b; color: #f8fafc; font: inherit; font-size: 0.88rem; font-weight: 700; cursor: pointer; }}
  button.primary {{ background: #2563eb; border-color: #2563eb; }}
  button:disabled {{ opacity: 0.45; cursor: not-allowed; }}
  #status {{ margin-top: 8px; font-size: 0.84rem; color: #93c5fd; min-height: 1.2em; }}
</style>
</head>
<body>
<header>
  <div>
    <h1>격리 웹 메일박스 · {name}</h1>
    <div class="pills">
      <span class="pill">방: isolated_mailbox</span>
      <span class="pill safe">발신 고정: mailbox</span>
      <span class="pill safe">임의 멘션 실행 차단</span>
      <span class="pill safe">다른 업무방 접근 불가</span>
    </div>
  </div>
  <form method="POST" action="/mailbox/logout">
    <input type="hidden" name="csrf_token" value="{csrf}">
    <button type="submit">로그아웃</button>
  </form>
</header>
<main>
  <section aria-label="격리 메일박스 메시지 목록">
    <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:10px;">
      <h2 style="margin:0;">업무 메시지 및 회신</h2>
      <button type="button" id="refresh-btn">새로고침</button>
    </div>
    <div id="feed">
      {cards_html}
    </div>
  </section>

  <section aria-label="격리 메일박스 회신 작성">
    <h2>회신 제출 (사용자 확인 후 전송)</h2>
    <form id="reply-form" method="POST" action="/mailbox/reply" autocomplete="off">
      <input type="hidden" name="csrf_token" value="{csrf}">
      <label for="reply-title">제목 (선택, 최대 {MAX_TITLE_CHARS}자)</label>
      <input id="reply-title" name="title" type="text" maxlength="{MAX_TITLE_CHARS}" placeholder="예: 콘텐츠 초안 회신">
      <label for="reply-content">회신 내용 (필수, 최대 {MAX_CONTENT_CHARS}자)</label>
      <textarea id="reply-content" name="content" maxlength="{MAX_CONTENT_CHARS}" required placeholder="업무 결과나 초안 내용을 입력하세요. 본문의 @멘션은 자동 실행되지 않습니다."></textarea>
      <div class="counter"><span id="char-count">0</span> / {MAX_CONTENT_CHARS}</div>

      <div class="actions">
        <button type="button" id="preview-btn">1단계: 제출 내용 미리보기 및 확인</button>
      </div>

      <div id="confirm-box" class="confirm-box">
        <strong>제출 전 최종 확인 (발신자: mailbox · 대상: isolated_mailbox)</strong>
        <div id="preview-title" style="font-weight:700;margin-top:6px;"></div>
        <div id="preview-text" class="preview-text"></div>
        <label class="check-row">
          <input type="checkbox" id="confirm-check" name="confirmed" value="yes">
          <span>위 내용을 확인했으며, 격리 메일박스 회신(발신: mailbox)으로 제출합니다.</span>
        </label>
        <div class="actions">
          <button type="submit" id="submit-btn" class="primary" disabled>2단계: 확인 완료 · 회신 제출</button>
        </div>
      </div>
      <div id="status" role="status" aria-live="polite"></div>
    </form>
  </section>
</main>
<script nonce="{html.escape(nonce, quote=True)}">
(function () {{
  const csrf = document.querySelector('meta[name="csrf-token"]').getAttribute('content') || '';
  const feed = document.getElementById('feed');
  const titleEl = document.getElementById('reply-title');
  const contentEl = document.getElementById('reply-content');
  const countEl = document.getElementById('char-count');
  const previewBtn = document.getElementById('preview-btn');
  const confirmBox = document.getElementById('confirm-box');
  const previewTitle = document.getElementById('preview-title');
  const previewText = document.getElementById('preview-text');
  const confirmCheck = document.getElementById('confirm-check');
  const submitBtn = document.getElementById('submit-btn');
  const statusEl = document.getElementById('status');
  const form = document.getElementById('reply-form');
  const refreshBtn = document.getElementById('refresh-btn');

  function fmtTime(ts) {{
    if (!ts) return '안내';
    const d = new Date(ts * 1000);
    return d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0') + '-' +
      String(d.getDate()).padStart(2, '0') + ' ' + String(d.getHours()).padStart(2, '0') + ':' +
      String(d.getMinutes()).padStart(2, '0');
  }}

  function renderMessages(list) {{
    feed.replaceChildren();
    for (const m of list) {{
      const art = document.createElement('article');
      art.className = 'msg msg-' + String(m.sender || 'system').replace(/[^a-z0-9_-]/gi, '');
      const meta = document.createElement('div');
      meta.className = 'meta';
      const strong = document.createElement('strong');
      strong.textContent = String(m.sender || '');
      const span = document.createElement('span');
      span.textContent = String(m.kind || 'note') + ' · ' + fmtTime(m.created);
      meta.append(strong, span);
      art.append(meta);
      if (m.title) {{
        const h3 = document.createElement('h3');
        h3.textContent = String(m.title);
        art.append(h3);
      }}
      const pre = document.createElement('pre');
      pre.className = 'body';
      pre.textContent = String(m.content || '');
      art.append(pre);
      feed.append(art);
    }}
  }}

  async function refresh() {{
    try {{
      const r = await fetch('/mailbox/api/messages', {{ credentials: 'same-origin' }});
      if (!r.ok) {{
        statusEl.textContent = '조회 오류 (' + r.status + ')';
        return;
      }}
      const data = await r.json();
      renderMessages(data.messages || []);
    }} catch (_) {{
      statusEl.textContent = '네트워크 오류로 목록을 불러오지 못했습니다.';
    }}
  }}

  function resetConfirm() {{
    confirmCheck.checked = false;
    submitBtn.disabled = true;
    confirmBox.classList.remove('open');
  }}

  contentEl.addEventListener('input', function () {{
    countEl.textContent = String(contentEl.value.length);
    resetConfirm();
  }});
  titleEl.addEventListener('input', resetConfirm);

  previewBtn.addEventListener('click', function () {{
    const text = contentEl.value.trim();
    if (!text) {{
      statusEl.textContent = '회신 내용을 먼저 입력하세요.';
      return;
    }}
    previewTitle.textContent = titleEl.value.trim() ? '제목: ' + titleEl.value.trim() : '';
    previewText.textContent = text;
    confirmCheck.checked = false;
    submitBtn.disabled = true;
    confirmBox.classList.add('open');
    statusEl.textContent = '미리보기를 확인한 뒤 체크박스를 선택해 제출하세요.';
  }});

  confirmCheck.addEventListener('change', function () {{
    submitBtn.disabled = !confirmCheck.checked;
  }});

  refreshBtn.addEventListener('click', refresh);

  form.addEventListener('submit', async function (ev) {{
    ev.preventDefault();
    if (!confirmCheck.checked) {{
      statusEl.textContent = '제출 전 확인 체크박스를 선택해야 합니다.';
      return;
    }}
    submitBtn.disabled = true;
    statusEl.textContent = '제출 중...';
    try {{
      const res = await fetch('/mailbox/api/reply', {{
        method: 'POST',
        credentials: 'same-origin',
        headers: {{
          'Content-Type': 'application/json',
          'X-CSRF-Token': csrf
        }},
        body: JSON.stringify({{
          title: titleEl.value.trim(),
          content: contentEl.value.trim(),
          confirmed: true
        }})
      }});
      const data = await res.json();
      if (!res.ok) {{
        statusEl.textContent = '제출 실패: ' + String(data.error || res.status);
        submitBtn.disabled = !confirmCheck.checked;
        return;
      }}
      titleEl.value = '';
      contentEl.value = '';
      countEl.textContent = '0';
      resetConfirm();
      statusEl.textContent = '회신이 격리 메일박스에 저장되었습니다 (발신: mailbox).';
      await refresh();
    }} catch (_) {{
      statusEl.textContent = '제출 중 통신 오류가 발생했습니다.';
      submitBtn.disabled = !confirmCheck.checked;
    }}
  }});
}})();
</script>
</body>
</html>"""


class IsolatedMailboxController:
    """Handles all `/mailbox` and `/mailbox/*` requests cleanly inside BaseHTTPRequestHandler."""

    def __init__(
        self,
        mailbox_db_path,
        load_tokens_fn,
        allowed_hosts=None,
        allow_http_hosts=None,
        session_ttl_seconds=SESSION_TTL_SECONDS,
        now_fn=time.time,
        login_rate_limiter=None,
        trusted_proxies=TRUSTED_PROXY_PEERS,
        bridge_operators=None,
    ):
        self.store = IsolatedMailboxStore(mailbox_db_path)
        self.sessions = MailboxSessionStore(ttl_seconds=session_ttl_seconds, now_fn=now_fn)
        self.load_tokens_fn = load_tokens_fn
        self.allowed_hosts = set(allowed_hosts) if allowed_hosts is not None else None
        self.allow_http_hosts = set(allow_http_hosts) if allow_http_hosts else set()
        self.rate_limiter = login_rate_limiter or LoginRateLimiter(now_fn=now_fn)
        self.trusted_proxies = frozenset(trusted_proxies)
        self.bridge_operators = (
            DEFAULT_BRIDGE_OPERATORS if bridge_operators is None else frozenset(bridge_operators)
        )

    def _send_bytes(self, handler, status, content_type, raw, extra_headers=None, nonce=None):
        handler.send_response(status)
        handler.send_header("Content-Type", content_type)
        handler.send_header("Content-Length", str(len(raw)))
        for k, v in security_headers(nonce=nonce).items():
            handler.send_header(k, v)
        for k, v in (extra_headers or {}).items():
            handler.send_header(k, v)
        handler.end_headers()
        handler.wfile.write(raw)

    def _send_json(self, handler, status, payload, extra_headers=None):
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self._send_bytes(handler, status, "application/json; charset=utf-8", raw, extra_headers=extra_headers)

    def _send_html(self, handler, status, body_html, extra_headers=None, nonce=None):
        raw = body_html.encode("utf-8")
        self._send_bytes(handler, status, "text/html; charset=utf-8", raw, extra_headers=extra_headers, nonce=nonce)

    def _send_redirect(self, handler, location, extra_headers=None):
        handler.send_response(303)
        handler.send_header("Location", location)
        handler.send_header("Content-Length", "0")
        for k, v in security_headers().items():
            handler.send_header(k, v)
        for k, v in (extra_headers or {}).items():
            handler.send_header(k, v)
        handler.end_headers()

    def _read_body(self, handler, max_bytes):
        try:
            length = int(handler.headers.get("Content-Length") or "0")
        except ValueError:
            return None, "invalid_content_length"
        if length <= 0 or length > max_bytes:
            return None, "body_too_large_or_empty"
        return handler.rfile.read(length), None

    def _parse_payload(self, handler, raw):
        ctype = (handler.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
        if ctype == "application/json":
            try:
                obj = json.loads(raw.decode("utf-8"))
                return (obj if isinstance(obj, dict) else None), True
            except Exception:
                return None, True
        if ctype in ("application/x-www-form-urlencoded", ""):
            try:
                qs = urllib.parse.parse_qs(raw.decode("utf-8"), keep_blank_values=True)
                return {k: (v[0] if v else "") for k, v in qs.items()}, False
            except Exception:
                return None, False
        return None, False

    def _active_session(self, handler):
        tokens = self.load_tokens_fn()
        return self.sessions.get_by_cookie_header(handler.headers.get("Cookie", ""), tokens_dict=tokens)

    @staticmethod
    def _drain_small_body(handler, limit=MAX_REPLY_BODY_BYTES):
        try:
            length = int(handler.headers.get("Content-Length") or "0")
        except ValueError:
            return
        if 0 < length <= limit:
            try:
                handler.rfile.read(length)
            except OSError:
                pass

    def handle_get(self, handler, parsed):
        path = parsed.path.rstrip("/")
        if has_forbidden_url_secret(parsed.query):
            return self._send_json(handler, 400, {"error": "secret_in_url_forbidden"})

        session = self._active_session(handler)

        if path == "/mailbox":
            if not session:
                return self._send_html(handler, 200, render_login_html())
            nonce = secrets.token_urlsafe(16)
            msgs = self.store.list_messages(limit=50)
            return self._send_html(handler, 200, render_mailbox_html(session, msgs, nonce), nonce=nonce)

        if path == "/mailbox/api/messages":
            if not session:
                return self._send_json(handler, 401, {"error": "unauthorized"})
            qs = urllib.parse.parse_qs(parsed.query)
            requested_room = (qs.get("room_id") or [MAILBOX_ROOM_ID])[0]
            if requested_room != MAILBOX_ROOM_ID:
                return self._send_json(handler, 403, {"error": "room_forbidden"})
            try:
                limit = max(1, min(100, int((qs.get("limit") or ["50"])[0])))
                after = float((qs.get("after") or ["0"])[0])
            except ValueError:
                return self._send_json(handler, 400, {"error": "invalid_query_parameters"})
            msgs = self.store.list_messages(limit=limit, after=after)
            synthetic_only = len(msgs) == 0 and after == 0.0
            out_msgs = [WELCOME_NOTICE] if synthetic_only else msgs
            return self._send_json(
                handler,
                200,
                {
                    "ok": True,
                    "room_id": MAILBOX_ROOM_ID,
                    "isolated": True,
                    "sender_fixed": MAILBOX_SENDER,
                    "mentions_disabled": True,
                    "synthetic_only": synthetic_only,
                    "messages": out_msgs,
                },
            )

        return self._send_json(handler, 404, {"error": "not_found"})

    def handle_post(self, handler, parsed):
        path = parsed.path.rstrip("/")
        if has_forbidden_url_secret(parsed.query):
            self._drain_small_body(handler)
            return self._send_json(handler, 400, {"error": "secret_in_url_forbidden"})

        if not is_same_origin(
            handler.headers,
            allowed_hosts=self.allowed_hosts,
            allow_http_hosts=self.allow_http_hosts,
        ):
            self._drain_small_body(handler)
            return self._send_json(handler, 403, {"error": "origin_mismatch"})

        if path == "/mailbox/login":
            peer_ip = handler.client_address[0] if getattr(handler, "client_address", None) else ""
            client_key = resolve_client_ip(peer_ip, handler.headers, trusted_proxies=self.trusted_proxies)
            retry_after = self.rate_limiter.check_blocked(client_key)
            if retry_after > 0:
                self._drain_small_body(handler, limit=MAX_LOGIN_BODY_BYTES)
                return self._send_json(
                    handler,
                    429,
                    {"error": "rate_limited", "retry_after": retry_after},
                    extra_headers={"Retry-After": str(retry_after)},
                )

            raw, err = self._read_body(handler, MAX_LOGIN_BODY_BYTES)
            if err:
                return self._send_json(handler, 400, {"error": err})
            payload, is_json = self._parse_payload(handler, raw)
            if payload is None:
                return self._send_json(handler, 400, {"error": "invalid_payload"})
            token = payload.get("token", "")
            status, result = verify_mailbox_login_token(token, self.load_tokens_fn())
            if status != 200:
                self.rate_limiter.record_failure(client_key)
                if is_json:
                    return self._send_json(handler, status, {"error": result})
                msg = (
                    "일반 톡방 토큰은 사용할 수 없습니다. 메일박스 전용 토큰만 허용됩니다."
                    if status == 403
                    else "유효하지 않은 전용 토큰입니다."
                )
                return self._send_html(handler, status, render_login_html(msg))
            self.rate_limiter.record_success(client_key)
            token_fp = self.sessions.fingerprint(token.strip())
            sess = self.sessions.create(result["agent_id"], result["name"], token_fp=token_fp)
            cookie_hdr = {"Set-Cookie": format_session_cookie(sess["sid"])}
            if is_json:
                return self._send_json(
                    handler,
                    200,
                    {
                        "ok": True,
                        "room_id": MAILBOX_ROOM_ID,
                        "sender": MAILBOX_SENDER,
                        "scope": MAILBOX_SCOPE,
                        "csrf_token": sess["csrf_token"],
                    },
                    extra_headers=cookie_hdr,
                )
            return self._send_redirect(handler, "/mailbox", extra_headers=cookie_hdr)

        session = self._active_session(handler)
        if not session:
            self._drain_small_body(handler)
            return self._send_json(handler, 401, {"error": "unauthorized"})

        if path == "/mailbox/logout":
            raw, err = self._read_body(handler, MAX_LOGIN_BODY_BYTES)
            payload = {}
            is_json = False
            if not err:
                parsed_body, is_json = self._parse_payload(handler, raw)
                if parsed_body is not None:
                    payload = parsed_body
            supplied_csrf = handler.headers.get("X-CSRF-Token") or payload.get("csrf_token", "")
            if not self.sessions.verify_csrf(session, supplied_csrf):
                return self._send_json(handler, 403, {"error": "csrf_invalid"})
            self.sessions.destroy(session["sid"])
            clear_hdr = {"Set-Cookie": format_clear_cookie()}
            if is_json:
                return self._send_json(handler, 200, {"ok": True}, extra_headers=clear_hdr)
            return self._send_redirect(handler, "/mailbox", extra_headers=clear_hdr)

        if path in ("/mailbox/api/reply", "/mailbox/reply"):
            raw, err = self._read_body(handler, MAX_REPLY_BODY_BYTES)
            if err:
                return self._send_json(handler, 400, {"error": err})
            payload, is_json = self._parse_payload(handler, raw)
            if payload is None:
                return self._send_json(handler, 400, {"error": "invalid_payload"})
            supplied_csrf = handler.headers.get("X-CSRF-Token") or payload.get("csrf_token", "")
            if not self.sessions.verify_csrf(session, supplied_csrf):
                return self._send_json(handler, 403, {"error": "csrf_invalid"})

            requested_room = payload.get("room_id")
            if requested_room is not None and requested_room != MAILBOX_ROOM_ID:
                return self._send_json(handler, 403, {"error": "room_forbidden"})

            confirmed_raw = payload.get("confirmed")
            confirmed = confirmed_raw is True or str(confirmed_raw).strip().lower() in ("true", "yes", "1", "on")
            if not confirmed:
                return self._send_json(handler, 400, {"error": "confirmation_required"})

            # sender는 클라이언트가 무엇을 보내든 무시하고 서버가 항상 'mailbox'로 고정한다.
            saved = self.store.add_reply(
                content=payload.get("content"),
                title=payload.get("title", ""),
            )
            if not saved:
                return self._send_json(
                    handler,
                    400,
                    {
                        "error": "invalid_content",
                        "max_content_chars": MAX_CONTENT_CHARS,
                        "max_title_chars": MAX_TITLE_CHARS,
                    },
                )
            if is_json or path == "/mailbox/api/reply":
                return self._send_json(
                    handler,
                    201,
                    {
                        "ok": True,
                        "message": saved,
                        "triggered": False,
                        "mentions_disabled": True,
                    },
                )
            return self._send_redirect(handler, "/mailbox")

        return self._send_json(handler, 404, {"error": "not_found"})
