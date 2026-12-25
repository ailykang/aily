# -*- coding: utf-8 -*-
"""Authenticated loopback web companion for the floating chat."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import hmac
import json
import secrets
import threading
import urllib.parse
from pathlib import Path

from aily_config import CONFIG

BASE_DIR = Path(__file__).resolve().parent
TOKEN_FILE = BASE_DIR / 'mobile_access.key'
DEFAULT_PORT = 8770


def get_or_create_mobile_token(token_file=None):
    tf = Path(token_file) if token_file else TOKEN_FILE
    tf.parent.mkdir(parents=True, exist_ok=True)
    if tf.is_file():
        tok = tf.read_text(encoding='ascii', errors='replace').strip()
        if len(tok) >= 16:
            return tok
    tok = secrets.token_urlsafe(24)
    tf.write_text(tok, encoding='ascii')
    return tok


MOBILE_HTML = r"""<!DOCTYPE html>
<html lang="ko">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, maximum-scale=1, viewport-fit=cover">
<title>멀티 AI 플로팅 톡방 · 모바일</title>
<style>
  * { box-sizing: border-box; margin: 0; padding: 0; }
  body { background: #0f172a; color: #e2e8f0; font-family: -apple-system, BlinkMacSystemFont, "Malgun Gothic", sans-serif; height: 100dvh; display: flex; flex-direction: column; }
  header { background: #1e293b; border-bottom: 1px solid #334155; padding: 10px 12px; display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
  header h1 { font-size: 15px; font-weight: 700; flex: 1; color: #f8fafc; }
  #roomSel { background: #0f172a; color: #f8fafc; border: 1px solid #475569; border-radius: 8px; padding: 6px 8px; font-size: 12px; max-width: 46%; }
  .hbtn { background: #334155; color: #f1f5f9; border: 1px solid #475569; border-radius: 8px; padding: 6px 10px; font-size: 12px; font-weight: 600; }
  .hbtn.stop { background: #991b1b; border-color: #dc2626; }
  .hbtn.report { background: #0f766e; border-color: #14b8a6; }
  #feed { flex: 1; overflow-y: auto; padding: 10px 10px 14px; display: flex; flex-direction: column; gap: 8px; }
  .msg { max-width: 90%; padding: 8px 11px; border-radius: 12px; border: 1px solid #334155; background: #1e293b; word-break: break-word; white-space: pre-wrap; font-size: 14px; line-height: 1.45; }
  .msg.user { align-self: flex-end; background: #1d4ed8; border-color: #3b82f6; color: #fff; }
  .msg.system { align-self: center; max-width: 95%; background: #162032; color: #94a3b8; font-size: 12px; }
  .meta { font-size: 11px; font-weight: 700; margin-bottom: 4px; display: flex; justify-content: space-between; gap: 10px; }
  .time { color: #94a3b8; font-weight: 400; }
  .bar { background: #1e293b; border-top: 1px solid #334155; padding: 8px; display: flex; flex-direction: column; gap: 6px; }
  .chips { display: flex; gap: 5px; overflow-x: auto; padding-bottom: 2px; }
  .chip { background: #0f172a; color: #e2e8f0; border: 1px solid #475569; border-radius: 14px; padding: 4px 9px; font-size: 12px; white-space: nowrap; }
  .inrow { display: flex; gap: 6px; }
  textarea { flex: 1; background: #0f172a; color: #f8fafc; border: 1px solid #475569; border-radius: 10px; padding: 8px 10px; font-size: 14px; resize: none; height: 46px; }
  .send { background: #2563eb; color: #fff; border: none; border-radius: 10px; padding: 0 16px; font-size: 14px; font-weight: 700; }
  #status { font-size: 11px; color: #94a3b8; text-align: center; padding: 2px 0; }
</style>
</head>
<body>
<header>
  <h1>💬 멀티 AI 톡방</h1>
  <select id="roomSel" onchange="changeRoom()"></select>
  <button class="hbtn report" onclick="triggerReport()">📋 중간보고</button>
  <button class="hbtn stop" onclick="stopAll()">■ 이 방 중지</button>
</header>
<div id="feed"></div>
<div class="bar">
  <div id="status">연결 중...</div>
  <div class="chips">
    <button class="chip" onclick="addTag('@aily')">@aily</button>
    <button class="chip" onclick="addTag('@codex')">@codex</button>
    <button class="chip" onclick="addTag('@claude')">@claude</button>
    <button class="chip" onclick="addTag('@agy')">@agy</button>
    <button class="chip" onclick="addTag('@ssh')">@ssh</button>
    <button class="chip" onclick="addTag('@cu')">@cu</button>
    <button class="chip" onclick="addTag('@all')">@all</button>
  </div>
  <div class="inrow">
    <textarea id="txt" placeholder="@aily / @codex / @claude / @agy / @ssh ..."></textarea>
    <button class="send" onclick="sendMsg()">전송</button>
  </div>
</div>
<script>
const COLORS = { user:'#dbeafe', aily:'#10b981', codex:'#f59e0b', claude:'#a855f7', agy:'#06b6d4', ssh:'#ec4899', cu:'#f43f5e', system:'#94a3b8' };
const LABELS = { user:'나', aily:'AILY (로컬)', codex:'Codex', claude:'Claude', agy:'Antigravity', ssh:'SSH 원격', cu:'Computer Use', system:'시스템' };
const qsToken = new URLSearchParams(location.search).get('token');
if (qsToken) localStorage.setItem('fc_token', qsToken);
const TOKEN = qsToken || localStorage.getItem('fc_token') || '';
let ROOM = localStorage.getItem('fc_room') || 'main';
let lastSig = '';
let stickBottom = true;
const feed = document.getElementById('feed');
feed.addEventListener('scroll', () => { stickBottom = (feed.scrollHeight - feed.scrollTop - feed.clientHeight) < 60; });

function hdrs() { return { 'Content-Type': 'application/json', 'X-Float-Token': TOKEN }; }
function roomQs() { return 'room_id=' + encodeURIComponent(ROOM); }
async function loadRooms() {
  try {
    const r = await fetch('/api/rooms', { headers: hdrs() });
    if (!r.ok) return;
    const data = await r.json();
    const rooms = data.rooms || [];
    const sel = document.getElementById('roomSel');
    sel.innerHTML = rooms.map(rm => `<option value="${esc(rm.id)}">${esc(rm.name || rm.id)}</option>`).join('');
    if (![...sel.options].some(o => o.value === ROOM)) ROOM = (rooms[0] && rooms[0].id) || 'main';
    sel.value = ROOM;
    localStorage.setItem('fc_room', ROOM);
  } catch (e) {}
}
function changeRoom() {
  ROOM = document.getElementById('roomSel').value || 'main';
  localStorage.setItem('fc_room', ROOM);
  lastSig = '';
  poll();
}
function addTag(t) {
  const el = document.getElementById('txt');
  if (!el.value.includes(t + ' ')) el.value = t + ' ' + el.value;
  el.focus();
}
function fmtTime(ts) {
  const d = new Date((ts || Date.now()/1000) * 1000);
  return d.toTimeString().slice(0, 5);
}
function esc(s) {
  return String(s || '').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;');
}
async function poll() {
  try {
    const r = await fetch('/api/messages?' + roomQs(), { headers: hdrs() });
    if (!r.ok) { document.getElementById('status').textContent = '인증 오류 (' + r.status + ')'; return; }
    const data = await r.json();
    const msgs = data.messages || [];
    const sig = msgs.map(m => m.id + ':' + m.status + ':' + (m.content || '').length).join('|');
    document.getElementById('status').textContent = '실시간 동기화 중 · 메시지 ' + msgs.length + '건';
    if (sig === lastSig) return;
    lastSig = sig;
    feed.innerHTML = msgs.map(m => {
      const cls = m.sender === 'user' ? 'msg user' : (m.sender === 'system' ? 'msg system' : 'msg');
      const c = COLORS[m.sender] || '#94a3b8';
      const lbl = LABELS[m.sender] || m.sender;
      const st = (m.status === 'running' || m.status === 'streaming') ? ' · 진행 중...' : '';
      return `<div class="${cls}" style="border-color:${c}"><div class="meta"><span style="color:${c}">${esc(lbl)}</span><span class="time">${fmtTime(m.created)}${st}</span></div><div>${esc(m.content)}</div></div>`;
    }).join('');
    if (stickBottom) feed.scrollTop = feed.scrollHeight;
  } catch (e) {
    document.getElementById('status').textContent = 'PC 연결 대기 중...';
  }
}
async function sendMsg() {
  const el = document.getElementById('txt');
  const text = el.value.trim();
  if (!text) return;
  el.value = '';
  stickBottom = true;
  await fetch('/api/send', { method: 'POST', headers: hdrs(), body: JSON.stringify({ text, room_id: ROOM }) });
  setTimeout(poll, 250);
}
async function stopAll() {
  await fetch('/api/stop', { method: 'POST', headers: hdrs(), body: JSON.stringify({ room_id: ROOM }) });
  setTimeout(poll, 250);
}
async function triggerReport() {
  await fetch('/api/checkin', { method: 'POST', headers: hdrs(), body: JSON.stringify({ room_id: ROOM }) });
  setTimeout(poll, 300);
}
loadRooms();
poll();
setInterval(poll, 1500);
setInterval(loadRooms, 5000);
</script>
</body>
</html>
"""


class MobileWebServer:
    """Thread-safe loopback HTTP server for mobile monitoring and control."""

    def __init__(self, chat_engine, room_id='main', host=None, port=DEFAULT_PORT, token=None):
        self.engine = chat_engine
        self.room_id = room_id
        self.host = host or '127.0.0.1'
        self.port = int(port)
        self.token = token
        self._httpd = None
        self._thread = None

    @property
    def url(self):
        return f'http://{self.host}:{self.port}/?token={self.token}'

    def _make_handler(self):
        srv = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _is_authed(self):
                parsed = urllib.parse.urlparse(self.path)
                qs = urllib.parse.parse_qs(parsed.query)
                cand = (
                    (qs.get('token') or [''])[0]
                    or self.headers.get('X-Float-Token', '')
                    or self._cookie_token()
                )
                return bool(cand) and hmac.compare_digest(cand.encode('utf-8'), srv.token.encode('utf-8'))

            def _cookie_token(self):
                raw = self.headers.get('Cookie', '')
                for part in raw.split(';'):
                    k, _, v = part.strip().partition('=')
                    if k == 'fc_token':
                        return v
                return ''

            def _reply_json(self, code, obj):
                data = json.dumps(obj, ensure_ascii=False).encode('utf-8')
                self.send_response(code)
                self.send_header('Content-Type', 'application/json; charset=utf-8')
                self.send_header('Content-Length', str(len(data)))
                self.send_header('Cache-Control', 'no-store')
                self.end_headers()
                self.wfile.write(data)

            def _read_json(self):
                n = int(self.headers.get('Content-Length', '0') or '0')
                if n <= 0 or n > 262144:
                    return {}
                try:
                    return json.loads(self.rfile.read(n).decode('utf-8', errors='replace'))
                except ValueError:
                    return {}

            def _room_id(self, body=None):
                parsed = urllib.parse.urlparse(self.path)
                qs = urllib.parse.parse_qs(parsed.query)
                cand = ''
                if body and isinstance(body, dict):
                    cand = str(body.get('room_id') or '').strip()
                if not cand:
                    cand = str((qs.get('room_id') or [''])[0]).strip()
                room_id = cand or srv.room_id or 'main'
                if not srv.engine.get_room(room_id):
                    return None
                return room_id

            def do_GET(self):
                if not self._is_authed():
                    return self._reply_json(401, {'error': 'unauthorized'})
                path = urllib.parse.urlparse(self.path).path
                if path == '/':
                    body = MOBILE_HTML.encode('utf-8')
                    self.send_response(200)
                    self.send_header('Content-Type', 'text/html; charset=utf-8')
                    self.send_header('Content-Length', str(len(body)))
                    self.send_header('Set-Cookie', f'fc_token={srv.token}; Path=/; HttpOnly; SameSite=Lax')
                    self.send_header('Cache-Control', 'no-store')
                    self.end_headers()
                    self.wfile.write(body)
                    return
                if path == '/api/rooms':
                    rooms = [
                        {'id': r['id'], 'name': r.get('name') or r['id'], 'workdir': r.get('workdir') or ''}
                        for r in srv.engine.get_rooms()
                    ]
                    rooms.sort(key=lambda r: (r['id'] != 'main', r['name'], r['id']))
                    return self._reply_json(200, {'ok': True, 'rooms': rooms})
                if path == '/api/messages':
                    room_id = self._room_id()
                    if not room_id:
                        return self._reply_json(404, {'error': 'room_not_found'})
                    msgs = srv.engine.list_messages(room_id, limit=80)
                    return self._reply_json(200, {'ok': True, 'room_id': room_id, 'messages': msgs})
                if path == '/api/health':
                    return self._reply_json(200, {'ok': True, 'host': srv.host, 'port': srv.port})
                return self._reply_json(404, {'error': 'not found'})

            def do_POST(self):
                if not self._is_authed():
                    return self._reply_json(401, {'error': 'unauthorized'})
                path = urllib.parse.urlparse(self.path).path
                body = self._read_json()
                room_id = self._room_id(body)
                if path in ('/api/send', '/api/stop', '/api/checkin', '/api/post') and not room_id:
                    return self._reply_json(404, {'error': 'room_not_found'})
                if path == '/api/send':
                    txt = str(body.get('text') or '').strip()
                    if not txt:
                        return self._reply_json(400, {'error': 'empty text'})
                    cid = srv.engine.enqueue_command(room_id, 'send', txt)
                    return self._reply_json(200, {'ok': True, 'id': cid, 'room_id': room_id})
                if path == '/api/stop':
                    cid = srv.engine.enqueue_command(room_id, 'stop_all', '')
                    return self._reply_json(200, {'ok': True, 'id': cid, 'room_id': room_id})
                if path == '/api/checkin':
                    cid = srv.engine.enqueue_command(room_id, 'checkin', '')
                    return self._reply_json(200, {'ok': True, 'id': cid, 'room_id': room_id})
                if path == '/api/post':
                    # External monitor/cron proactive alert push
                    sender = str(body.get('sender') or 'system')
                    content = str(body.get('content') or '').strip()
                    if not content:
                        return self._reply_json(400, {'error': 'empty content'})
                    m = srv.engine.add_message(room_id, sender, 'assistant', content, status='done')
                    return self._reply_json(200, {'ok': True, 'message_id': m['id'], 'room_id': room_id})
                return self._reply_json(404, {'error': 'not found'})

        return Handler

    def start(self):
        if self._httpd is not None:
            return True
        if not CONFIG['enable_mobile']:
            raise ValueError('모바일 웹 서버 설정 안 됨')
        if self.host != '127.0.0.1':
            raise ValueError('모바일 웹 서버는 127.0.0.1에서만 실행할 수 있습니다.')
        self.token = self.token or get_or_create_mobile_token()
        self._httpd = ThreadingHTTPServer((self.host, self.port), self._make_handler())
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)
        self._thread.start()
        return True

    def stop(self):
        if self._httpd is not None:
            try:
                self._httpd.shutdown()
                self._httpd.server_close()
            except OSError:
                pass
            self._httpd = None
