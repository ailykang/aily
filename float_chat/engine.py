# -*- coding: utf-8 -*-
"""Standalone Multi-AI Floating Chat Room Engine (AILY + Codex + Claude + AGY + SSH).

Features:
- Independent SQLite DB (float_chat.sqlite3)
- Immediate execution on @mention with live line-by-line streaming & cancel
- Per-room persistent CLI sessions (codex resume / --last, claude --resume / -c, agy -r / -c)
- Per-agent model selection (AILY, Codex, Claude, AGY) persisted in SQLite
- Mode toggle: read-only (plan) vs work (workspace-write / acceptEdits / auto)
- SSH remote execution (@ssh / @회사 or running CLIs on the configured remote host)
- Subscription-safe env (strips API keys so CLIs use subscription/OAuth logins) & secret redaction
"""
from contextlib import contextmanager
import datetime
import json
import logging
import os
import re
import secrets
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

_ROOT_DIR = str(Path(__file__).resolve().parent.parent)
if _ROOT_DIR not in sys.path:
    sys.path.insert(0, _ROOT_DIR)

from aily_config import CONFIG, FORBIDDEN_PREFIXES, LOCAL_KEYFILE
from group_chat_policy import group_chat_policy

BASE_DIR = Path(__file__).resolve().parent
DEFAULT_DB = BASE_DIR / 'float_chat.sqlite3'
DEFAULT_WORKDIR = BASE_DIR.parent
AILY_LOCAL_API = 'http://127.0.0.1:8765'
MAC_API = CONFIG['mac_gateway_url'].rstrip('/')
KEYFILE = LOCAL_KEYFILE

AILY_SPACES = {
    'auto': '공간: 자동',
    'hq': '공간: HQ(업무)',
    'personal': '공간: 개인',
}
FACT_TYPES = {
    'confirmed_fact': '확정 사실',
    'claim': '당사자 주장',
    'ai_analysis': 'AI 분석',
}

PROVIDERS = ('aily', 'codex', 'claude', 'agy')
CLI_PROVIDERS = ('codex', 'claude', 'agy')
DEFAULT_RELAY_LIMIT = 8
MEETING_PAUSE = '⏸ 대표님 결정 대기'
MEETING_RULE = ('[회의 릴레이] 확인 결과와 근거를 이 톡방에 남기세요. '
                '답변 마지막 줄에 @다음담당 요청내용을 적으세요. '
                '대표 결정이 필요하면 마지막 줄에 “⏸ 대표님 결정 대기”를 적으세요. '
                '두 형식이 없으면 톡방에 경고가 남습니다.')
ALL_TARGETS = ('aily', 'codex', 'claude', 'agy', 'ssh', 'cu')

PROVIDER_LABELS = {
    'aily': 'AILY (로컬 AI)',
    'codex': 'Codex',
    'claude': 'Claude',
    'agy': 'Antigravity (agy)',
    'ssh': 'SSH 원격',
    'cu': 'Computer Use',
}
PROVIDER_COLORS = {
    'user': '#3b82f6',
    'aily': '#10b981',
    'codex': '#f59e0b',
    'claude': '#a855f7',
    'agy': '#06b6d4',
    'ssh': '#ec4899',
    'cu': '#f43f5e',
    'system': '#64748b',
}

AILY_MODELS = {
    'auto': '자동 선택 (v0.9.1)',
    'fast': 'Qwen3 0.6B (빠름)',
    'normal': 'Qwen3 1.7B (균형)',
    'deep': 'Qwen3 4B (정밀)',
}
AGENT_MODEL_PRESETS = {
    'aily': ['auto', 'fast', 'normal', 'deep'],
    'codex': ['', 'gpt-5.4', 'gpt-5.3-codex', 'o3', 'o4-mini'],
    'claude': ['', 'sonnet', 'opus', 'haiku'],
    'agy': ['', 'gemini-4-neon', 'gemini-3.5-pro', 'gemini-3.5-flash'],
}

EXEC_MODES = {
    'read-only': '🛡️ 읽기 전용 (plan)',
    'work': '⚡ 작업 허용 (edit/auto)',
}
SESSION_LAST = '__LAST__'

CLI_TIMEOUT_SECONDS = int(os.environ.get('FLOAT_CHAT_CLI_TIMEOUT', '900'))   # 기본 15분 안전 상한 (0 = 무제한)
SSH_TIMEOUT_SECONDS = 0   # 0 = 무제한 (사용자가 [■ 중지]로 직접 중단)
MAX_OUTPUT_CHARS = 32000
MAX_CONTEXT_MESSAGES = 8
MAX_CONTEXT_MSG_CHARS = 900

API_KEY_ENVS = (
    'OPENAI_API_KEY',
    'ANTHROPIC_API_KEY',
    'GEMINI_API_KEY',
    'GOOGLE_API_KEY',
    'CODEX_API_KEY', 'CODEX_ACCESS_TOKEN', 'ANTHROPIC_AUTH_TOKEN',
    'CLAUDE_CODE_OAUTH_TOKEN', 'ANTHROPIC_BASE_URL', 'OPENAI_BASE_URL',
    'CLAUDE_CODE_USE_BEDROCK', 'CLAUDE_CODE_USE_VERTEX', 'CLAUDE_CODE_USE_FOUNDRY',
)

MENTION_ALIASES = {
    'aily': 'aily',
    '에일리': 'aily',
    '로컬': 'aily',
    'codex': 'codex',
    '코덱스': 'codex',
    'claude': 'claude',
    '클로드': 'claude',
    'agy': 'agy',
    'antigravity': 'agy',
    '안티': 'agy',
    '안티그래비티': 'agy',
    'ssh': 'ssh',
    '회사': 'ssh',
    '원격': 'ssh',
    'cu': 'cu',
    '화면': 'cu',
    '조작': 'cu',
    '컴퓨터': 'cu',
    'all': 'all',
    '전체': 'all',
    '모두': 'all',
}


def _load_ext_agents():
    p = BASE_DIR / 'ext_api_tokens.local.json'
    if not p.exists():
        return {}
    try:
        data = json.loads(p.read_text(encoding='utf-8'))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


_EXT_MENTIONS = set()
for _aid, _info in _load_ext_agents().items():
    _name = str((_info or {}).get('name') or _aid).strip()
    PROVIDER_LABELS[_aid] = _name
    PROVIDER_COLORS[_aid] = '#84cc16' if _aid == 'pickle' else '#0ea5e9'
    _EXT_MENTIONS.add(_aid.casefold())
    if _name:
        _EXT_MENTIONS.add(_name.casefold())

_SECRET_PATTERNS = (
    (re.compile(r'(?i)(bearer\s+)[A-Za-z0-9._\-]{16,}'), r'\1[REDACTED]'),
    (re.compile(r'\bsk-[A-Za-z0-9_\-]{16,}\b'), '[REDACTED_KEY]'),
    (re.compile(r'\bAIza[0-9A-Za-z\-_]{20,}\b'), '[REDACTED_KEY]'),
    (re.compile(r'\bgh[pousr]_[A-Za-z0-9]{20,}\b'), '[REDACTED_TOKEN]'),
    (re.compile(r'(?i)((?:api[_-]?key|password|passwd|secret|token)\s*[:=]\s*)["\']?[^\s"\']{8,}["\']?'), r'\1[REDACTED]'),
)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())


def _smart_decode(raw_bytes):
    """Decode bytes trying UTF-8 first, falling back to Windows Korean CP949."""
    if not raw_bytes:
        return ''
    try:
        return raw_bytes.decode('utf-8')
    except UnicodeDecodeError:
        try:
            return raw_bytes.decode('cp949')
        except UnicodeDecodeError:
            return raw_bytes.decode('utf-8', errors='replace')


def redact(text):
    if not text:
        return ''
    out = str(text)
    for pat, repl in _SECRET_PATTERNS:
        out = pat.sub(repl, out)
    return re.sub(r'fc_(?:rwp|rwa|ext)_[A-Za-z0-9_-]{20,}', '[REDACTED]', out)


AUTH_MODE_PROVIDERS = ('codex', 'claude')


def cli_auth_plan(provider, mode, exe, *, check=True):
    """Return a sanitized env and provider-native auth flags; never perform inference or login."""
    env, _ = subscription_safe_env()
    if mode not in ('subscription', 'api'):
        raise ValueError('지원하지 않는 인증 모드입니다.')
    if provider == 'agy':
        if mode != 'subscription':raise ValueError('AGY API 전환은 지원하지 않습니다.')
        return env, []  # Existing account-only CLI; no billing-mode selector exists.
    if provider not in AUTH_MODE_PROVIDERS:raise ValueError('지원하지 않는 인증 제공자입니다.')
    if provider == 'codex':
        forced = 'chatgpt' if mode == 'subscription' else 'api'
        flags = ['-c', f'forced_login_method="{forced}"', '-c', 'model_provider="openai"']
        if mode == 'api':
            key = os.environ.get('CODEX_API_KEY') or os.environ.get('OPENAI_API_KEY')
            if key:env['CODEX_API_KEY'] = key
        status = [exe, 'login', 'status', *flags]
    else:
        flags = ['--setting-sources', '', '--settings', json.dumps({'forceLoginMethod': 'claudeai' if mode == 'subscription' else 'console'})] if mode == 'subscription' else ['--bare', '--setting-sources', '']
        if mode == 'api':
            key = os.environ.get('ANTHROPIC_API_KEY')
            if not key:raise ValueError('Claude API 키 환경 변수가 없습니다.')
            env['ANTHROPIC_API_KEY'] = key
        status = [exe, *flags, 'auth', 'status', '--json'] if mode == 'subscription' else [exe, 'auth', 'status', '--json']
    if check:
        try:
            r = subprocess.run(status, env=env, capture_output=True, encoding='utf-8', errors='replace', timeout=20, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            if provider == 'codex':
                output = (r.stdout + r.stderr).lower()
                verified = r.returncode == 0 and ('logged in using chatgpt' in output if mode == 'subscription' else 'logged in using an api key' in output or 'logged in using api key' in output)
            else:
                info=json.loads(r.stdout)
                verified = r.returncode == 0 and info.get('loggedIn') is True and info.get('apiProvider') == 'firstParty' and info.get('authMethod') == ('claude.ai' if mode == 'subscription' else 'api_key')
        except (OSError, ValueError, subprocess.SubprocessError):verified=False
        if not verified:raise ValueError('선택한 인증 방식이 확인되지 않아 실행하지 않았습니다. CLI 인증 상태를 확인하세요.')
    return env, flags


def subscription_safe_env():
    """Strip pay-per-token API keys so CLIs only use existing subscription/OAuth logins."""
    env = os.environ.copy()
    stripped = []
    for k in API_KEY_ENVS:
        if k in env:
            env.pop(k, None)
            stripped.append(k)
    agy_bin = str(Path.home() / 'AppData' / 'Local' / 'agy' / 'bin')
    if agy_bin not in env.get('PATH', ''):
        env['PATH'] = agy_bin + os.pathsep + env.get('PATH', '')
    return env, stripped


def validate_workdir(raw_dir):
    if not isinstance(raw_dir, str) or not raw_dir.strip():
        raise ValueError('작업 폴더를 지정하세요.')
    wd = Path(os.path.abspath(os.path.expanduser(raw_dir.strip())))
    if not wd.is_dir():
        raise ValueError(f'존재하지 않는 폴더입니다: {wd}')
    norm = os.path.normcase(str(wd))
    for prefix in FORBIDDEN_PREFIXES:
        if norm == prefix or norm.startswith(prefix + os.sep):
            raise ValueError('실서버/금지 경로는 작업 폴더로 지정할 수 없습니다.')
    if KEYFILE.parent == wd or KEYFILE.parent in wd.parents:
        raise ValueError('인증 키 보관 경로는 작업 폴더로 지정할 수 없습니다.')
    return wd


ROOM_ID_RE = re.compile(r'^[a-z][a-z0-9_-]{0,31}$')


def normalize_room_id(raw_id, fallback_name=''):
    text = str(raw_id or '').strip().lower()
    if not text:
        slug = re.sub(r'[^a-z0-9]+', '-', str(fallback_name or '').strip().lower()).strip('-')
        text = slug[:32]
        if not ROOM_ID_RE.match(text or ''):
            text = 'room-' + secrets.token_hex(3)
    if not ROOM_ID_RE.match(text or ''):
        raise ValueError('방 ID는 영문 소문자로 시작하고 영문·숫자·_- 만 32자까지 됩니다.')
    return text


def list_ssh_hosts():
    host, user = CONFIG['ssh_host'], CONFIG['ssh_user']
    if not host:
        return []
    return [f'{user}@{host}' if user else host]


_FENCED_CODE_RE = re.compile(r'```[\s\S]*?```')
_INLINE_CODE_RE = re.compile(r'`[^`\r\n]+`')
_EXT_LEADING_LINE_RE = re.compile(
    r'^(?:(?:[-•*>]|\d{1,2}[.)])\s*)?((?:@[A-Za-z가-힣0-9_-]+(?:[,:]|\s|$)\s*)+)'
)
# 자연어 이름 호출(멘션 기호 @ 없이 줄 맨 앞에서 부를 때) — 모호한 일반 단어('로컬','화면','전체' 등)는 제외
_NAME_CALLOUT_ALIASES = {
    'aily': 'aily',
    '에일리': 'aily',
    'codex': 'codex',
    '코덱스': 'codex',
    'claude': 'claude',
    '클로드': 'claude',
    'agy': 'agy',
    'antigravity': 'agy',
    '안티그래비티': 'agy',
}
_CALLOUT_SUFFIX_RE = r'(?:님|씨|아|야|에게|한테|한테도|은|는|이|가|도)?'


def _extract_leading_name_callouts(text, allowed=PROVIDERS):
    """Extract agent names spoken at the start of a message without '@'.

    Returns (local_targets, ext_only, remainder).
    Only matches leading vocatives/addressing so ordinary mid-sentence mentions
    never wake agents accidentally.
    """
    raw = (text or '').strip()
    if not raw:
        return [], False, ''
    all_names = sorted(
        set(_NAME_CALLOUT_ALIASES.keys()) | set(_EXT_MENTIONS),
        key=len,
        reverse=True,
    )
    if not all_names:
        return [], False, raw
    name_alt = '|'.join(re.escape(n) for n in all_names)
    token_re = re.compile(
        rf'^(?:[-•*>]\s*)?({name_alt}){_CALLOUT_SUFFIX_RE}(?:[,:·]|\s+|$)\s*',
        re.I,
    )
    rest = raw
    targets = []
    ext_hit = False
    while rest:
        m = token_re.match(rest)
        if not m:
            break
        key = m.group(1).casefold()
        if key in _EXT_MENTIONS:
            ext_hit = True
        else:
            mapped = _NAME_CALLOUT_ALIASES.get(key)
            if mapped and mapped in allowed and mapped not in targets:
                targets.append(mapped)
        rest = rest[m.end():].lstrip()
    cleaned = rest.strip() or raw
    return targets, (ext_hit and not targets), cleaned


def strip_code_spans(text):
    """Remove fenced code blocks and inline backtick code spans before mention parsing."""
    raw = text or ''
    if '`' not in raw:
        return raw
    return _INLINE_CODE_RE.sub('', _FENCED_CODE_RE.sub('', raw))


def _resolve_mention_target(tok, allowed=ALL_TARGETS, expand_all=True):
    low = (tok or '').lstrip('@').strip().casefold()
    if not low or low in _EXT_MENTIONS:
        return []
    mapped = MENTION_ALIASES.get(low)
    if mapped == 'all':
        if not expand_all:
            return []
        return [p for p in PROVIDERS if p in allowed]
    if mapped and mapped in allowed:
        return [mapped]
    return []


def parse_mentions(text, default_target='aily', *, allowed=ALL_TARGETS, all_targets=()):
    raw = (text or '').strip()
    if not raw:
        return [], ''
    stripped = strip_code_spans(raw)
    tokens = re.findall(r'@([A-Za-z가-힣0-9_-]+)', stripped)
    targets = []
    ext_only = False
    for tok in tokens:
        low = tok.casefold()
        if low in _EXT_MENTIONS:
            ext_only = True
            continue
        mapped_targets=[a for a in all_targets if a in allowed] if MENTION_ALIASES.get(low)=='all' else _resolve_mention_target(tok,allowed=allowed)
        for mapped in mapped_targets:
            if mapped not in targets:
                targets.append(mapped)
    if not targets and not ext_only and not tokens:
        named_targets, named_ext_only, named_cleaned = _extract_leading_name_callouts(stripped, allowed=allowed)
        if named_targets:
            return named_targets, named_cleaned
        if named_ext_only:
            return [], raw
    if not targets and not ext_only and not tokens:
        t = default_target if default_target in allowed else ('aily' if 'aily' in allowed else None)
        targets = [t] if t else []
    cleaned = re.sub(r'^(?:\s*@[A-Za-z가-힣0-9_-]+)+\s*', '', raw).strip()
    if not cleaned:
        cleaned = raw
    return targets, cleaned


def parse_external_mentions(text, explicit_mentions=None):
    """Extract local AI targets for an external-agent message.

    - If explicit_mentions is provided (list/tuple), only those valid local targets are returned.
    - Otherwise, only leading explicit local @mentions trigger; no @all, inferred name callouts,
      remote shell or desktop automation.
    """
    targets = []
    if explicit_mentions is not None:
        for item in explicit_mentions:
            for mapped in _resolve_mention_target(str(item), allowed=PROVIDERS, expand_all=False):
                if mapped not in targets:
                    targets.append(mapped)
        return targets

    scan = strip_code_spans(text or '')
    for line in scan.splitlines():
        line_s = line.strip()
        if not line_s:
            continue
        m = _EXT_LEADING_LINE_RE.match(line_s)
        if not m:
            continue
        for tok in re.findall(r'@([A-Za-z가-힣0-9_-]+)', m.group(1)):
            low = tok.casefold()
            if MENTION_ALIASES.get(low) == 'all':
                continue
            for mapped in _resolve_mention_target(tok, allowed=PROVIDERS, expand_all=False):
                if mapped not in targets:
                    targets.append(mapped)
    return targets


class TargetCoalescer:
    """Per-target active/pending tracker that merges duplicate triggers while an agent is busy."""

    def __init__(self):
        self._lock = threading.Lock()
        self._active = {}     # target -> msg_id
        self._msg_target = {} # msg_id -> target
        self._pending = {}    # target -> {'prompts': [...], 'norms': set(), 'meta': {...}, 'count': int}

    def is_active(self, target):
        with self._lock:
            return target in self._active

    def active_msg_id(self, target):
        with self._lock:
            return self._active.get(target)

    def mark_active(self, target, msg_id):
        with self._lock:
            self._active[target] = msg_id
            self._msg_target[msg_id] = target

    def clear_active_by_msg(self, msg_id):
        with self._lock:
            target = self._msg_target.pop(msg_id, None)
            if target and self._active.get(target) == msg_id:
                self._active.pop(target, None)
            return target

    def enqueue_pending(self, target, prompt, **meta):
        norm = ' '.join((prompt or '').split())
        with self._lock:
            slot = self._pending.get(target)
            if slot is None:
                self._pending[target] = {
                    'prompts': [prompt],
                    'norms': {norm},
                    'meta': dict(meta),
                    'count': 1,
                }
                return 'queued', 1
            if norm in slot['norms']:
                slot['meta']['restricted']=bool(slot['meta'].get('restricted') or meta.get('restricted'))
                return 'deduped', slot['count']
            slot['prompts'].append(prompt)
            slot['norms'].add(norm)
            slot['count'] += 1
            restricted=bool(slot['meta'].get('restricted') or meta.get('restricted'))
            for k, v in meta.items():
                if v is not None:
                    slot['meta'][k] = v
            slot['meta']['restricted']=restricted
            return 'merged', slot['count']

    def pop_pending(self, target):
        with self._lock:
            slot = self._pending.pop(target, None)
        if not slot:
            return None
        prompts = slot['prompts']
        if len(prompts) == 1:
            merged_prompt = prompts[0]
        else:
            merged_prompt = prompts[0] + '\n\n' + '\n\n'.join(
                f'---\n[추가 요청 {i + 1}]\n{p}' for i, p in enumerate(prompts[1:], start=1)
            )
        return {'prompt': merged_prompt, 'count': slot['count'], 'meta': slot['meta']}

    def clear_all(self):
        with self._lock:
            self._pending.clear()
            self._active.clear()
            self._msg_target.clear()

    def clear_prefix(self, prefix):
        """Drop active/pending slots whose coalescer key starts with prefix (room isolation)."""
        prefix = str(prefix or '')
        if not prefix:
            return
        with self._lock:
            for key in [k for k in list(self._pending) if str(k).startswith(prefix)]:
                self._pending.pop(key, None)
            for key in [k for k in list(self._active) if str(k).startswith(prefix)]:
                mid = self._active.pop(key, None)
                if mid is not None:
                    self._msg_target.pop(mid, None)


AILY_RISKY = re.compile(
    r'삭제|지우|지워|제거|없애|비우|비워|초기화|리셋|덮어|배포|업로드|올려|올리|ftp|실서버|라이브|운영\s*(?:DB|서버|반영)|'
    r'마이그레이션|가격\s*(?:바꾸|바꿔|변경|수정)|관리자에서|공개|결제|송금|환불|발송|전송|문자|메일|쏴|보내|푸시|push|deploy|delete|'
    r'drop\s|truncate|update\s+\w+\s+set|insert\s+into|reset|upload|migrat|rm\s+-',
    re.I,
)
# "배포하지 말고", "실서버 반영은 사용자가" and the like forbid the risky step instead of asking for it.
AILY_NEGATED = re.compile(
    r'(?:삭제|배포|업로드|(?:운영|실서버|라이브)\s*(?:반영|적용)?|전송|발송|푸시|push|deploy)\s*(?:은|는|도)?\s*'
    r'(?:하지\s*말|하지\s*않|금지|없이|제외|사용자가|내가|직접)',
    re.I,
)
# Words miss paraphrases, and relayed jobs run with the room's work-mode rights, so every AILY job carries the limits too.
AILY_GUARD = ('\n\n[AILY 위임 안전 조건] 이 일은 로컬 AI(AILY)가 사용자 대신 맡긴 것입니다. 파일 삭제, 배포·업로드(FTP·서버 반영·git push), '
              '운영 DB·실서버·쇼핑몰 관리자 데이터 변경, 문자·메일 등 외부 발송, 결제, 원격 접속(ssh)은 하지 말고, 필요하면 그 앞에서 멈추고 사용자 승인을 요청하세요.')


def extract_agent_handoffs(sender, text):
    """Detect @agent mentions inside an AI's reply for agent-to-agent meeting relay.

    Ignores fenced code blocks and self-mentions. Returns ordered unique [(target, prompt)].
    """
    if not text or sender not in ALL_TARGETS:
        return []
    # Strip fenced code blocks so code examples don't trigger relays
    stripped = re.sub(r'```[\s\S]*?```', '', text)
    handoffs = []
    seen = set()
    for line in stripped.splitlines():
        line_s = line.strip()
        if not line_s:
            continue
        # Only a line that starts with @mention (optionally after a bullet) is a callout;
        # mid-sentence mentions like "**@ssh 릴레이" once ran prose as a remote shell command.
        # A numbered list item ("4. @codex …") counts too: AILY wrote one that was silently never sent (2026-12-06).
        # So does markup or a particle around the name ("`@codex`는 …"), which AILY also wrote and lost.
        plain = re.match(r'(?:[-•*>]\s*)?@([A-Za-z가-힣0-9_-]+)\s+(.+)$', line_s)
        m = re.match(r'(?:(?:[-•*>]|\d{1,2}[.)])\s*)?[`*]*@([A-Za-z가-힣0-9_-]+)[`*]*(?:는|은|이|가|에게|한테|께)?\s+(.+)$', line_s)
        if not m:
            continue
        tok = m.group(1).casefold()
        mapped = MENTION_ALIASES.get(tok) or MENTION_ALIASES.get(re.sub(r'(?:는|은|이|가|에게|한테|께)$', '', tok))
        if mapped in ('ssh', 'cu') and (not plain or MENTION_ALIASES.get(plain.group(1).casefold()) != mapped):
            continue
        # A local model must not reach a remote shell or the desktop through the relay.
        if not mapped or mapped == 'all' or mapped == sender or mapped in seen or (sender == 'aily' and mapped in ('ssh', 'cu')):
            continue
        task = m.group(2).strip()
        if re.match(r'(?:할\s*일\s*[:：]?\s*)?(?:없음|없습니다|none\b)', task, re.I):
            continue  # "@claude 할 일: 없음" is not a job; relaying it would wake that AI for nothing
        # Asking for a hold reason is a review task, while an action on hold stays blocked.
        action = re.sub(r'보류\s*(?:사유|이유|근거)', '', task)
        if re.search(r'승인\s*(?:대기|후|전|필요|받은\s*뒤|받고)|보류', action):
            continue  # a job still waiting for the owner's approval must not be sent; the AI might just do it
        if action != task and (mapped in ('ssh', 'cu') or AILY_RISKY.search(AILY_NEGATED.sub('', task))):
            continue
        # The local model asked for approval and still wrote the delete line (2026-12-05), so AILY never relays irreversible work.
        if sender == 'aily' and AILY_RISKY.search(AILY_NEGATED.sub('', task)):
            continue
        seen.add(mapped)
        handoffs.append((mapped, task + AILY_GUARD if sender == 'aily' else task))
    return handoffs


def meeting_tail(sender, output):
    tail = next((line.strip() for line in reversed(output.splitlines()) if line.strip()), '')
    if tail.strip('*`') == MEETING_PAUSE:
        return 'pause'
    if not extract_agent_handoffs(sender, output) or not extract_agent_handoffs(sender, tail):
        return 'missing'
    return 'handoff'


def completion_alert(who, status, output, elapsed, still_running):
    """대표에게 띄울 알림 (제목, 본문, 종류) 또는 None. 종류: fail · pause · all_done · done."""
    lines = [l.strip() for l in (output or '').splitlines() if l.strip()]
    first = lines[0][:120] if lines else ''
    if status != 'done':
        return (f'❌ {who} 실패', first or '응답 없음', 'fail')
    if lines and lines[-1].strip('*`') == MEETING_PAUSE:
        ask = lines[-2] if len(lines) > 1 else first
        return (f'⏸ 결정 필요 · {who}', ask[:160], 'pause')
    if still_running == 0:
        return (f'✅ 모두 끝남 · 마지막 {who}', first, 'all_done')
    if elapsed and float(elapsed) >= 15.0:
        return (f'✅ {who} 보고 도착 ({elapsed}s) · 진행 중 {still_running}', first, 'done')
    return None


def message_session_ref(message):
    """Exact local CLI session recorded on an assistant message, never room fallback."""
    if not isinstance(message, dict) or message.get('role') != 'assistant':
        return None
    provider = message.get('sender')
    meta = message.get('meta')
    if provider not in ('claude', 'codex', 'agy') or not isinstance(meta, dict) or meta.get('external_agent') or meta.get('session_remote'):
        return None
    sid = meta.get('session_id')
    if not isinstance(sid, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,127}', sid):
        return None
    return {'provider': provider, 'session_id': sid}


def session_log_path(provider, session_id, home=None):
    """작업 중인 세션의 기록 파일(JSONL). 없으면 None."""
    home = Path(home or Path.home())
    base, pattern = {
        'claude': (home / '.claude' / 'projects', f'*/{session_id}.jsonl'),
        'codex': (home / '.codex' / 'sessions', f'**/rollout-*{session_id}.jsonl'),
        'agy': (home / '.gemini' / 'antigravity-cli' / 'brain', f'{session_id}/.system_generated/logs/transcript.jsonl'),
    }.get(provider, (None, None))
    if not base or not session_id or not base.is_dir():
        return None
    found = sorted(base.glob(pattern), key=lambda p: p.stat().st_mtime)
    return found[-1] if found else None


def session_open_command(provider, session_id, running, exe=None, home=None, python_exe=None):
    """[세션에서 보기] 로 띄울 명령 (argv 또는 None, 안내 문구).

    같은 세션을 톡방과 터미널에서 동시에 열면 안 되므로, 작업 중이면 기록 파일만 따라 읽는다.
    """
    if not session_id:
        return None, '이 답에는 아직 기록된 세션이 없습니다. 끝난 뒤 다시 눌러 주세요.'
    if running:
        log = session_log_path(provider, session_id, home)
        if not log:
            return None, '작업 중에는 이어 열 수 없고, 따라 읽을 기록 파일도 찾지 못했습니다. 끝난 뒤 다시 눌러 주세요.'
        return [python_exe or sys.executable, str(BASE_DIR / 'session_view.py'), str(log)], '진행 내용 보기 (읽기 전용)'
    exe = exe or find_cli_path(provider) or provider
    argv = {'claude': [exe, '--resume', session_id], 'codex': [exe, 'resume', session_id],
            'agy': [exe, '--conversation', session_id]}.get(provider)
    return argv, ('세션 이어서 열기' if argv else '세션을 열 수 없는 담당입니다.')


def find_cli_path(provider):
    if provider == 'agy':
        candidates = [
            Path.home() / 'AppData' / 'Local' / 'agy' / 'bin' / 'agy.exe',
            Path(os.environ.get('LOCALAPPDATA', '')) / 'agy' / 'bin' / 'agy.exe',
        ]
        for c in candidates:
            if c.is_file():
                return str(c)
        w = shutil.which('agy.exe') or shutil.which('agy')
        return str(w) if w and Path(w).is_file() else None
    if provider in ('codex', 'claude'):
        appdata = os.environ.get('APPDATA', '')
        npm_dir = Path(appdata) / 'npm' if appdata else None
        if npm_dir and (npm_dir / f'{provider}.cmd').is_file():
            return str(npm_dir / f'{provider}.cmd')
        w = shutil.which(f'{provider}.cmd') or shutil.which(provider)
        return str(w) if w and Path(w).is_file() else None
    if provider == 'ssh':
        w = shutil.which('ssh.exe') or shutil.which('ssh')
        return str(w) if w and Path(w).is_file() else None
    return None


ROLES_FILE = Path(__file__).with_name('agent_roles.md')


def agent_roles(path=None):
    """{name: strength} of the AIs AILY may hand work to: the user's roles file minus CLIs not installed."""
    try:
        text = Path(path or ROLES_FILE).read_text(encoding='utf-8-sig')
    except OSError:
        text = '@codex: 코드·데이터·기존 폴더 조사와 구현\n@claude: 기획·비교 분석·교차 검증\n@agy: 화면·디자인 시안과 웹 조사'
    roles = {}
    for line in text.splitlines():
        m = re.match(r'@([A-Za-z]+)\s*[:：]\s*(.+)$', line.strip())
        name = m.group(1).casefold() if m else ''
        if name in CLI_PROVIDERS and name not in roles and find_cli_path(name):
            roles[name] = m.group(2).strip()
    return roles


def _read_aily_key():
    if not KEYFILE.is_file():
        return None
    try:
        return KEYFILE.read_text(encoding='ascii', errors='replace').strip()
    except OSError:
        return None


def check_aily_local_health(timeout=1.5):
    """Query local AILY v0.9.1 backend health at http://127.0.0.1:8765/api/v1/aily/health."""
    key = _read_aily_key()
    if not key:
        return {'ok': False, 'reason': 'api.key 없음'}
    req = urllib.request.Request(
        f'{AILY_LOCAL_API}/api/v1/aily/health',
        headers={'Authorization': f'Bearer {key}'},
    )
    try:
        with _OPENER.open(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode('utf-8', errors='replace'))
            if isinstance(data, dict) and data.get('ok'):
                return data
            return {'ok': False, 'reason': 'invalid health payload'}
    except (urllib.error.URLError, OSError, ValueError) as exc:
        return {'ok': False, 'reason': str(exc)}


def aily_pc_model(file=None, timeout=10):
    """List the PC models AILY can run ({}) or switch to one ({'file': ...}) through the local AILY API."""
    key = _read_aily_key()
    if not key:
        return {'error': 'api.key 없음'}
    req = urllib.request.Request(
        f'{AILY_LOCAL_API}/api/v1/aily/pc_model',
        data=json.dumps({'file': file} if file else {}).encode('utf-8'),
        headers={'Authorization': f'Bearer {key}', 'Content-Type': 'application/json'},
    )
    try:
        with _OPENER.open(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode('utf-8', errors='replace'))
    except urllib.error.HTTPError as exc:
        try:
            return {'error': json.loads(exc.read().decode('utf-8', errors='replace')).get('error', f'HTTP {exc.code}')}
        except ValueError:
            return {'error': f'HTTP {exc.code}'}
    except (urllib.error.URLError, OSError, ValueError) as exc:
        return {'error': str(exc)}


def _first_line(text, n=60):
    text = ' '.join(str(text or '').split())
    return text[:n] + ('…' if len(text) > n else '')


def recent_cli_sessions(provider, limit=15, home=None):
    """Recent local sessions of a CLI as [(session_id, 'MM-DD HH:MM · folder · first request')], newest first."""
    home = Path(home or Path.home())
    out = []
    try:
        if provider == 'codex':
            files = sorted((home / '.codex' / 'sessions').glob('*/*/*/rollout-*.jsonl'), key=lambda p: p.stat().st_mtime, reverse=True)
            for f in files[:limit]:
                sid = cwd = ask = ''
                with open(f, encoding='utf-8', errors='replace') as fh:
                    for i, ln in enumerate(fh):
                        if i > 60 or (sid and ask):
                            break
                        try:
                            o = json.loads(ln)
                        except ValueError:
                            continue
                        p = o.get('payload') or {}
                        if o.get('type') == 'session_meta':
                            sid, cwd = p.get('id', ''), p.get('cwd', '')
                        elif p.get('type') == 'message' and p.get('role') == 'user':
                            t = ''.join(c.get('text', '') for c in p.get('content', []) if isinstance(c, dict)).strip()
                            if t and not t.startswith(('<', '# AGENTS.md')):
                                ask = t
                        elif p.get('type') == 'user_message' and not ask:
                            ask = p.get('message', '')
                if sid:
                    out.append((sid, f.stat().st_mtime, cwd, ask))
        elif provider == 'claude':
            files = sorted((home / '.claude' / 'projects').glob('*/*.jsonl'), key=lambda p: p.stat().st_mtime, reverse=True)
            for f in files[:limit]:
                cwd = ask = ''
                with open(f, encoding='utf-8', errors='replace') as fh:
                    for i, ln in enumerate(fh):
                        if i > 80 or ask:
                            break
                        try:
                            o = json.loads(ln)
                        except ValueError:
                            continue
                        if o.get('type') == 'user' and not o.get('isMeta'):
                            cwd = cwd or o.get('cwd', '')
                            c = (o.get('message') or {}).get('content')
                            t = c if isinstance(c, str) else ''.join(x.get('text', '') for x in c or [] if isinstance(x, dict) and x.get('type') == 'text')
                            if t.strip() and not t.lstrip().startswith('<'):
                                ask = t
                out.append((f.stem, f.stat().st_mtime, cwd, ask))
        elif provider == 'agy':
            db = home / '.gemini' / 'antigravity-cli' / 'conversation_summaries.db'
            if db.is_file():
                with sqlite3.connect(f'file:{db}?mode=ro', uri=True) as c:
                    rows = c.execute('SELECT conversation_id, title, preview, last_modified_time, workspace_uris FROM conversation_summaries '
                                     'ORDER BY last_modified_time DESC LIMIT ?', (limit,)).fetchall()
                for cid, title, preview, mtime, ws in rows:
                    try:
                        ts = datetime.datetime.fromisoformat(str(mtime)[:19]).replace(tzinfo=datetime.timezone.utc).timestamp()
                    except ValueError:
                        ts = 0
                    try:
                        cwd = urllib.parse.unquote((json.loads(ws or '[]') or [''])[0].replace('file:///', ''))
                    except ValueError:
                        cwd = ''
                    out.append((cid, ts, cwd, title or preview))
    except OSError:
        pass
    return [(sid, f"{time.strftime('%m-%d %H:%M', time.localtime(ts))} · {Path(cwd).name or '-'} · {_first_line(redact(str(ask or '').lstrip('﻿').removeprefix('/plan ').lstrip('﻿')))}")
            for sid, ts, cwd, ask in out]


def detect_all_providers():
    home = Path.home()
    out = {}
    key_ok = KEYFILE.is_file()
    local_health = check_aily_local_health(timeout=1.0) if key_ok else {'ok': False}
    if local_health.get('ok'):
        ver = local_health.get('version', '0.9.1')
        idx_n = local_health.get('index_files', 0)
        mem_n = local_health.get('memory_count', 0)
        aily_note = f'AILY v{ver} 백엔드 연동됨 (색인 {idx_n} · 기억 {mem_n})'
        aily_path = AILY_LOCAL_API
    else:
        aily_note = '로컬 백엔드 연결 안 됨' if key_ok else 'api.key 없음'
        aily_path = AILY_LOCAL_API
    out['aily'] = {
        'installed': True,
        'available': key_ok,
        'v09_connected': bool(local_health.get('ok')),
        'path': aily_path,
        'auth_note': aily_note,
    }
    for name in CLI_PROVIDERS:
        path = find_cli_path(name)
        installed = bool(path)
        auth_ok = installed
        note = 'CLI 설치됨' if installed else 'CLI 미설치'
        if installed and name == 'codex':
            auth_ok = (home / '.codex' / 'auth.json').is_file()
            note = '구독 로그인 확인됨' if auth_ok else 'codex 로그인 필요'
        elif installed and name == 'claude':
            auth_ok = (home / '.claude' / '.credentials.json').is_file()
            note = '구독 로그인 확인됨' if auth_ok else 'claude 로그인 필요'
            try:
                # Console(/login managed key) login stores primaryApiKey, which overrides the subscription and bills API credits.
                if '"primaryApiKey"' in (home / '.claude.json').read_text(encoding='utf-8', errors='ignore'):
                    auth_ok = False
                    note = 'API 키(종량제) 로그인 상태 — claude auth logout 후 구독 계정으로 재로그인 필요'
            except OSError:
                pass
        elif installed and name == 'agy':
            auth_ok = True
            note = 'agy.exe 설치됨'
        out[name] = {
            'installed': installed,
            'available': installed and auth_ok,
            'path': path,
            'auth_note': note,
        }
    ssh_path = find_cli_path('ssh')
    ssh_hosts = list_ssh_hosts()
    out['ssh'] = {
        'installed': bool(ssh_path),
        'available': bool(ssh_path and ssh_hosts),
        'path': ssh_path,
        'hosts': ssh_hosts,
        'auth_note': f'등록 호스트: {", ".join(ssh_hosts)}' if ssh_hosts else '~/.ssh/config 호스트 없음',
    }
    out['cu'] = {
        'installed': True,
        'available': any(out[p]['available'] for p in CLI_PROVIDERS),
        'path': 'Windows SendInput + ScreenCapture',
        'auth_note': '화면 캡처 + 마우스/키보드 자동 조작 (ESC 즉시 중단)',
    }
    return out


# Reduce repeated tool context without changing the user's Codex configuration.
CODEX_LEAN = ('-c', 'features.multi_agent=false', '-c', 'features.apps=false', '-c', 'memories.use_memories=false')


def build_cli_command(provider, exe_path, workdir, prompt_text=None, session_id=None, mode='read-only', model=None, image_path=None):
    """Build CLI command with mode (read-only/work), model selection, session resume, optional image, and JSON streaming."""
    sid = (session_id or '').strip()
    mdl = (model or '').strip()
    img = str(image_path).strip() if image_path else ''
    is_work = (mode == 'work')

    if provider == 'codex':
        sb = 'workspace-write' if is_work else 'read-only'
        if sid:
            cmd = [exe_path, 'exec', 'resume']
            if sid == SESSION_LAST:
                cmd.append('--last')
            else:
                cmd.append(sid)
            cmd.extend(['--json', '--skip-git-repo-check', *CODEX_LEAN, '-c', f'sandbox_mode=\"{sb}\"', '-c', 'approval_policy=\"never\"'])
            if img:
                cmd.extend(['-i', img])
            if mdl:
                cmd.extend(['-m', mdl])
            cmd.append('-')
            return cmd
        cmd = [exe_path, 'exec', '--json', '--sandbox', sb, '--skip-git-repo-check', *CODEX_LEAN, '-c', 'approval_policy=\"never\"', '-C', str(workdir)]
        if img:
            cmd.extend(['-i', img])
        if mdl:
            cmd.extend(['-m', mdl])
        cmd.append('-')
        return cmd

    if provider == 'claude':
        cmd = [exe_path, '-p', '--output-format', 'stream-json', '--verbose']
        if is_work:
            cmd.extend(['--permission-mode', 'acceptEdits'])
            hosts = list_ssh_hosts()
            if hosts:
                cmd.extend(['--allowedTools', f'Bash(ssh {hosts[0]}:*)'])
            else:
                cmd.extend(['--disallowedTools', 'Bash'])
        else:
            cmd.extend([
                '--permission-mode', 'plan',
                '--tools', 'Read,Glob,Grep',
                '--disallowedTools', 'Edit,Write,Bash',
            ])
        if mdl:
            cmd.extend(['--model', mdl])
        if sid == SESSION_LAST:
            cmd.append('-c')
        elif sid:
            cmd.extend(['--resume', sid])
        return cmd

    if provider == 'agy':
        arg_prompt = (prompt_text or '위 요청에 답변하세요.')[:6000]
        if is_work:
            cmd = [
                exe_path, '-p', arg_prompt,
                '--mode', 'accept-edits',
                '--sandbox',
                '--output-format', 'stream-json',
            ]
        else:
            cmd = [
                exe_path, '-p', arg_prompt,
                '--mode', 'plan',
                '--sandbox',
                '--output-format', 'stream-json',
            ]
        if mdl:
            cmd.extend(['--model', mdl])
        if sid == SESSION_LAST:
            cmd.append('-c')
        elif sid:
            cmd.extend(['-r', sid])
        return cmd

    raise ValueError(f'지원하지 않는 CLI입니다: {provider}')


def build_ssh_command(ssh_exe, host, remote_command):
    """Build non-interactive key-based SSH command (BatchMode=yes, no password prompts)."""
    h = (host or '').strip()
    if not h or h not in list_ssh_hosts():
        raise ValueError('SSH 원격 실행 설정 안 됨 또는 등록되지 않은 대상입니다.')
    return [
        ssh_exe,
        '-o', 'BatchMode=yes',
        '-o', 'ConnectTimeout=10',
        h,
        remote_command,
    ]


def build_remote_cli_command(provider, session_id=None, mode='read-only', model=None, remote_workdir=None):
    """Build remote shell command string to run codex/claude/agy on an SSH host via stdin."""
    sid = (session_id or '').strip()
    mdl = (model or '').strip()
    is_work = (mode == 'work')
    if sid and sid != SESSION_LAST and not re.fullmatch(r'[A-Za-z0-9._\-]+', sid):
        raise ValueError('올바르지 않은 세션 ID 형식입니다.')
    if mdl and not re.fullmatch(r'[A-Za-z0-9._\-:/]+', mdl):
        raise ValueError('올바르지 않은 모델명 형식입니다.')
    cd_prefix = ''
    if remote_workdir and remote_workdir.strip():
        import shlex
        cd_prefix = 'cd -- '+shlex.quote(remote_workdir.strip())+' && '

    if provider == 'codex':
        sb = 'workspace-write' if is_work else 'read-only'
        m_flag = f' -m {mdl}' if mdl else ''
        if sid == SESSION_LAST:
            return f'{cd_prefix}codex exec resume --last --json --skip-git-repo-check -c sandbox_mode={sb} -c approval_policy=never{m_flag} -'
        if sid:
            return f'{cd_prefix}codex exec resume {sid} --json --skip-git-repo-check -c sandbox_mode={sb} -c approval_policy=never{m_flag} -'
        sb = 'workspace-write' if is_work else 'read-only'
        return f'{cd_prefix}codex exec --json --sandbox {sb} --skip-git-repo-check -c approval_policy=never{m_flag} -'

    if provider == 'claude':
        m_flag = f' --model {mdl}' if mdl else ''
        pm = 'acceptEdits' if is_work else 'plan'
        res = ' -c' if sid == SESSION_LAST else (f' --resume {sid}' if sid else '')
        return f'{cd_prefix}claude -p --output-format stream-json --verbose --permission-mode {pm}{m_flag}{res}'

    if provider == 'agy':
        m_flag = f' --model {mdl}' if mdl else ''
        am = 'accept-edits --sandbox' if is_work else 'plan --sandbox'
        res = ' -c' if sid == SESSION_LAST else (f' -r {sid}' if sid else '')
        return f'{cd_prefix}agy -p --mode {am} --output-format stream-json{m_flag}{res}'

    raise ValueError(f'지원하지 않는 원격 CLI입니다: {provider}')


def parse_stream_json_line(provider, raw_line, *, on_event=None):
    """Parse one JSONL line from codex/claude/agy. Returns (session_id, text_piece, status_note)."""
    s = (raw_line or '').strip()
    if not s:
        return None, '', ''
    if not s.startswith('{'):
        return None, s + '\n', ''
    try:
        obj = json.loads(s)
    except ValueError:
        return None, s + '\n', ''
    if not isinstance(obj, dict):
        return None, '', ''
    if on_event is not None:
        on_event(obj)

    sid = (
        obj.get('session_id')
        or obj.get('thread_id')
        or obj.get('conversation_id')
        or obj.get('conversationId')
    )
    if not sid and isinstance(obj.get('session'), dict):
        sid = obj['session'].get('id')

    etype = str(obj.get('type') or '')

    if provider == 'codex':
        item = obj.get('item') if isinstance(obj.get('item'), dict) else None
        if item:
            itype = item.get('type')
            if itype == 'agent_message' and item.get('text'):
                return sid, str(item['text']), ''
            if itype == 'reasoning' and item.get('text'):
                return sid, '', f'추론 중: {str(item["text"])[:80]}'
            if itype == 'command_execution':
                cmd = str(item.get('command') or '')[:80]
                return sid, '', f'명령 확인 중: {cmd}'
        if etype == 'turn.failed' and isinstance(obj.get('error'), dict):
            return sid, f'[오류] {obj["error"].get("message", "")}\n', ''
        return sid, '', ''

    if provider == 'claude':
        if etype == 'assistant' and isinstance(obj.get('message'), dict):
            parts = []
            tool_notes = []
            for blk in obj['message'].get('content', []) or []:
                if not isinstance(blk, dict):
                    continue
                if blk.get('type') == 'text' and blk.get('text'):
                    parts.append(str(blk['text']))
                elif blk.get('type') == 'tool_use':
                    tname = blk.get('name', 'tool')
                    tool_notes.append(f'도구 실행: {tname}')
            if parts:
                return sid, ''.join(parts), ''
            if tool_notes:
                return sid, '', ' / '.join(tool_notes)
        if etype == 'result' and obj.get('result'):
            return sid, str(obj['result']), 'RESULT_FINAL'
        return sid, '', ''

    if provider == 'agy':
        # Official agy --output-format stream-json schema:
        #   {"event":"step_update","step_update":{"conversation_id":...,"step_type":"agent_response","text_delta":"..."}}
        #   {"event":"result","result":{"conversation_id":...,"status":"SUCCESS","response":"..."}}
        ev = str(obj.get('event') or '')
        if ev == 'step_update' and isinstance(obj.get('step_update'), dict):
            su = obj['step_update']
            su_sid = su.get('conversation_id') or sid
            stype = str(su.get('step_type') or '')
            if isinstance(su.get('text_delta'), str) and su['text_delta']:
                return su_sid, su['text_delta'], ''
            if stype and stype not in ('user_input', 'agent_response'):
                return su_sid, '', f'{stype} 처리 중...'
            return su_sid, '', ''
        if ev == 'result' and isinstance(obj.get('result'), dict):
            res_obj = obj['result']
            res_sid = res_obj.get('conversation_id') or sid
            if isinstance(res_obj.get('response'), str) and res_obj['response']:
                return res_sid, res_obj['response'], 'RESULT_FINAL'
            return res_sid, '', ''
        if isinstance(obj.get('delta'), str):
            return sid, obj['delta'], ''
        if isinstance(obj.get('text'), str):
            return sid, obj['text'], ''
        if isinstance(obj.get('result'), str):
            return sid, obj['result'], 'RESULT_FINAL'
        if isinstance(obj.get('content'), str):
            return sid, obj['content'], ''
        if isinstance(obj.get('message'), dict):
            msg = obj['message']
            if isinstance(msg.get('text'), str):
                return sid, msg['text'], ''
            if isinstance(msg.get('content'), str):
                return sid, msg['content'], ''
        return sid, '', ''

    return sid, '', ''


USAGE_FIELDS = (
    'input_tokens', 'output_tokens', 'cache_read_tokens', 'cache_write_tokens',
    'reasoning_tokens', 'cost_usd',
)
CLI_QUOTA_ERROR = re.compile(
    r'RESOURCE_EXHAUSTED|\bquota (?:reached|exceeded|exhausted)\b|'
    r'\busage limit\b|\brate[ _-]limit(?:ed|[ _-]error)?\b|'
    r'\bhit (?:your |the )?limit\b|\btoo many requests\b|\b429\b', re.I,
)


def parse_cli_usage(provider, event):
    """Return normalized usage from a terminal event, omitting unavailable fields."""
    if provider == 'codex' and event.get('type') == 'turn.completed':
        result = event
        read_key, write_key, reasoning_key = 'cached_input_tokens', 'cache_write_input_tokens', 'reasoning_output_tokens'
    elif provider == 'claude' and event.get('type') == 'result':
        result = event
        read_key, write_key, reasoning_key = 'cache_read_input_tokens', 'cache_creation_input_tokens', None
    elif provider == 'agy' and event.get('event') == 'result' and isinstance(event.get('result'), dict):
        result = event['result']
        read_key, write_key, reasoning_key = 'cache_read_tokens', None, 'thinking_tokens'
    else:
        return {}

    raw = result.get('usage')
    raw = raw if isinstance(raw, dict) else {}
    keys = ('input_tokens', 'output_tokens', read_key, write_key, reasoning_key)
    usage = {}
    for name, key in zip(USAGE_FIELDS, keys):
        value = raw.get(key)
        if type(value) is int and 0 <= value < 2**63:
            usage[name] = value
    if provider == 'claude':
        # Claude reports uncached input separately from cache reads and writes.
        if 'input_tokens' in usage:
            usage['input_tokens'] += usage.get('cache_read_tokens', 0) + usage.get('cache_write_tokens', 0)
            if usage['input_tokens'] >= 2**63:
                del usage['input_tokens']
        cost = result.get('total_cost_usd')
        if type(cost) in (int, float) and 0 <= cost <= 1e308:
            usage['cost_usd'] = cost
    return usage


class FloatChatEngine:
    """SQLite-backed multi-AI chat room with persistent sessions, per-agent models, direct streaming, and SSH."""

    def __init__(self, db_path=None, cli_runner=None, aily_runner=None, ssh_runner=None):
        self.db_path = Path(db_path) if db_path else DEFAULT_DB
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._cli_runner = cli_runner
        self._aily_runner = aily_runner
        self._ssh_runner = ssh_runner
        self._lock = threading.RLock()
        self._active_procs = {}       # msg_id -> subprocess.Popen
        self._cli_stop_events = {}   # msg_id -> threading.Event
        self._active_aily_jobs = {}   # msg_id -> {'job_id': str, 'backend': 'local'|'mac'}
        self._session_locks = {}      # session_key -> threading.Lock (one writer per CLI session)
        self.init_db()

    @contextmanager
    def _db(self):
        conn = sqlite3.connect(str(self.db_path), timeout=15)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute('PRAGMA journal_mode=WAL')
            with conn:
                yield conn
        finally:
            conn.close()

    def init_db(self):
        with self._db() as c:
            c.executescript('''
            CREATE TABLE IF NOT EXISTS rooms(
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                workdir TEXT NOT NULL,
                created REAL NOT NULL,
                updated REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS messages(
                id TEXT PRIMARY KEY,
                room_id TEXT NOT NULL,
                sender TEXT NOT NULL,
                role TEXT NOT NULL,
                content TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'done',
                meta_json TEXT NOT NULL DEFAULT '{}',
                created REAL NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_fc_msg_room ON messages(room_id, created);
            CREATE TABLE IF NOT EXISTS room_sessions(
                room_id TEXT NOT NULL,
                provider TEXT NOT NULL,
                session_id TEXT NOT NULL,
                updated REAL NOT NULL,
                PRIMARY KEY (room_id, provider)
            );
            CREATE TABLE IF NOT EXISTS room_settings(
                room_id TEXT NOT NULL,
                key TEXT NOT NULL,
                value TEXT NOT NULL,
                PRIMARY KEY (room_id, key)
            );
            CREATE TABLE IF NOT EXISTS room_unread_events(
                seq INTEGER PRIMARY KEY AUTOINCREMENT,
                room_id TEXT NOT NULL,
                message_id TEXT NOT NULL UNIQUE
            );
            CREATE INDEX IF NOT EXISTS idx_unread_room_seq ON room_unread_events(room_id,seq);
            CREATE TABLE IF NOT EXISTS room_read_cursors(
                reader TEXT NOT NULL, room_id TEXT NOT NULL, seq INTEGER NOT NULL,
                PRIMARY KEY(reader,room_id)
            );
            CREATE TRIGGER IF NOT EXISTS fc_unread_on_insert AFTER INSERT ON messages
                WHEN NEW.role <> 'user' AND NEW.sender <> 'user'
                BEGIN INSERT OR IGNORE INTO room_unread_events(room_id,message_id) VALUES(NEW.room_id,NEW.id); END;
            CREATE TRIGGER IF NOT EXISTS fc_unread_on_delete AFTER DELETE ON messages
                BEGIN DELETE FROM room_unread_events WHERE message_id=OLD.id; END;
            CREATE TABLE IF NOT EXISTS mobile_commands(
                id TEXT PRIMARY KEY,
                room_id TEXT NOT NULL,
                kind TEXT NOT NULL,
                payload TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending',
                created REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS usage_log(
                id INTEGER PRIMARY KEY,
                created REAL NOT NULL,
                room_id TEXT NOT NULL,
                message_id TEXT NOT NULL,
                provider TEXT NOT NULL,
                requested_by TEXT,
                elapsed REAL NOT NULL,
                status TEXT NOT NULL,
                input_tokens INTEGER,
                output_tokens INTEGER,
                cache_read_tokens INTEGER,
                cache_write_tokens INTEGER,
                reasoning_tokens INTEGER,
                cost_usd REAL
            );
            CREATE INDEX IF NOT EXISTS idx_fc_usage_room_time ON usage_log(room_id, created);
            ''')
            row = c.execute('SELECT id FROM rooms LIMIT 1').fetchone()
            if not row:
                now = time.time()
                wd = str(DEFAULT_WORKDIR if DEFAULT_WORKDIR.is_dir() else Path.home())
                c.execute(
                    'INSERT INTO rooms(id, name, workdir, created, updated) VALUES(?,?,?,?,?)',
                    ('main', '멀티 AI 플로팅 톡방', wd, now, now),
                )

    def _record_cli_usage(self, room_id, msg_id, provider, requested_by, started, res):
        usage = res.get('usage', {})
        with self._db() as c:
            c.execute('''
                INSERT INTO usage_log(
                    created, room_id, message_id, provider, requested_by, elapsed, status,
                    input_tokens, output_tokens, cache_read_tokens, cache_write_tokens, reasoning_tokens, cost_usd
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ''', (started, room_id, msg_id, provider, requested_by, res['elapsed'], res['status'],
                  *(usage.get(key) for key in USAGE_FIELDS)))

    def usage_summary(self, room_id, days, *, today=None):
        today = today or datetime.date.today()
        start = datetime.datetime.combine(today - datetime.timedelta(days=days - 1), datetime.time.min)
        end = datetime.datetime.combine(today + datetime.timedelta(days=1), datetime.time.min)
        with self._db() as c:
            rows = c.execute('''
                SELECT provider, COUNT(*) AS runs, SUM(elapsed) AS elapsed,
                       SUM(input_tokens) AS input_tokens, SUM(output_tokens) AS output_tokens,
                       SUM(cache_read_tokens) AS cache_read_tokens, SUM(cache_write_tokens) AS cache_write_tokens,
                       SUM(cost_usd) AS cost_usd,
                       SUM(status = 'failed') AS failures, SUM(status = 'limited') AS limits,
                       SUM(status = 'stopped') AS stops
                FROM usage_log WHERE room_id=? AND created>=? AND created<? GROUP BY provider
            ''', (room_id, start.timestamp(), end.timestamp()))
            return {row['provider']: dict(row) for row in rows}

    def get_rooms(self, include_archived=False):
        with self._db() as c:
            condition="" if include_archived else " WHERE NOT EXISTS(SELECT 1 FROM room_settings s WHERE s.room_id=rooms.id AND s.key='archived' AND s.value='1')"
            return [dict(r) for r in c.execute('SELECT * FROM rooms'+condition+' ORDER BY updated DESC').fetchall()]

    def room_archived(self, room_id):
        return self.get_setting(room_id,'archived','0')=='1'

    def get_room(self, room_id):
        with self._db() as c:
            row = c.execute('SELECT * FROM rooms WHERE id=?', (room_id,)).fetchone()
            return dict(row) if row else None

    def room_profile(self, room_id):
        room = self.get_room(room_id) or {}
        return {
            'id': room.get('id') or room_id,
            'name': room.get('name') or room_id,
            'workdir': room.get('workdir') or '',
            'owner': self.get_setting(room_id, 'owner', ''),
            'collaborators': self.get_setting(room_id, 'collaborators', ''),
            'purpose': self.get_setting(room_id, 'purpose', ''),
        }

    def set_room_profile(self, room_id, *, owner=None, collaborators=None, purpose=None):
        if not self.get_room(room_id):
            raise ValueError(f'없는 방입니다: {room_id}')
        if owner is not None:
            self.set_setting(room_id, 'owner', owner)
        if collaborators is not None:
            self.set_setting(room_id, 'collaborators', collaborators)
        if purpose is not None:
            self.set_setting(room_id, 'purpose', purpose)
        return self.room_profile(room_id)

    def create_room(self, name, workdir=None, room_id=None, owner='', collaborators='', purpose='', member_ids=()):
        title = str(name or '').strip()
        if not title:
            raise ValueError('방 이름을 입력하세요.')
        rid = normalize_room_id(room_id, title)
        if self.get_room(rid):
            raise ValueError(f'이미 있는 방입니다: {rid}')
        wd = validate_workdir(workdir or str(DEFAULT_WORKDIR if DEFAULT_WORKDIR.is_dir() else Path.home()))
        now = time.time()
        from room_tools import RoomTools
        tools=RoomTools(self)
        members=tools.validate_initial_members(list(member_ids))
        with self._db() as c:
            c.execute('BEGIN IMMEDIATE')
            c.execute(
                'INSERT INTO rooms(id, name, workdir, created, updated) VALUES(?,?,?,?,?)',
                (rid, title, str(wd), now, now),
            )
            c.executemany('INSERT INTO room_settings(room_id,key,value) VALUES(?,?,?)',[(rid,'exec_mode','read-only'),(rid,'owner_tools_private','1'),(rid,'owner',owner),(rid,'collaborators',collaborators),(rid,'purpose',purpose)])
            tools.insert_initial_members(c,rid,members,now)
        return self.room_profile(rid)

    def update_room_workdir(self, room_id, raw_workdir):
        wd = validate_workdir(raw_workdir)
        now = time.time()
        with self._db() as c:
            c.execute('UPDATE rooms SET workdir=?, updated=? WHERE id=?', (str(wd), now, room_id))
        return str(wd)

    # --- Settings (models, mode, ssh target) ---
    def get_setting(self, room_id, key, default=''):
        with self._db() as c:
            row = c.execute('SELECT value FROM room_settings WHERE room_id=? AND key=?', (room_id, key)).fetchone()
            return row['value'] if row else default

    def set_setting(self, room_id, key, value):
        with self._db() as c:
            c.execute(
                '''INSERT INTO room_settings(room_id, key, value) VALUES(?,?,?)
                   ON CONFLICT(room_id, key) DO UPDATE SET value=excluded.value''',
                (room_id, key, str(value or '')),
            )

    def meeting_workboard(self, room_id):
        filename = self.get_setting(room_id, 'meeting_workboard')
        if not filename:
            return ''
        exports = (BASE_DIR.parent / 'exports').resolve()
        try:
            path = (exports / filename).resolve()
            if not path.is_relative_to(exports) or path.suffix.casefold() != '.md' or path.stat().st_size > 512_000:
                return ''
            with path.open(encoding='utf-8-sig') as source:
                note = redact(source.read()).strip()
        except (OSError, UnicodeError, ValueError):
            return ''
        # Prefer recent decisions when the board has grown beyond the prompt budget.
        if len(note) > 6200:
            note = note[:350] + '\n…(중간 생략)…\n' + note[-5800:]
        return note

    def get_agent_models(self, room_id):
        return {
            'aily': self.get_setting(room_id, 'model:aily', 'normal'),
            'codex': self.get_setting(room_id, 'model:codex', ''),
            'claude': self.get_setting(room_id, 'model:claude', ''),
            'agy': self.get_setting(room_id, 'model:agy', ''),
        }

    def set_agent_model(self, room_id, provider, model):
        self.set_setting(room_id, f'model:{provider}', (model or '').strip())

    def get_auth_modes(self, room_id):
        return {p:self.get_setting(room_id, 'auth_mode:'+p, 'subscription') for p in AUTH_MODE_PROVIDERS}

    def set_auth_mode(self, room_id, provider, mode):
        if provider not in AUTH_MODE_PROVIDERS or mode not in ('subscription','api'):
            raise ValueError('지원하지 않는 인증 모드입니다.')
        if not self.get_room(room_id) or self.room_archived(room_id):raise ValueError('방을 찾을 수 없습니다.')
        self.set_setting(room_id, 'auth_mode:'+provider, mode)

    # --- Session management ---
    def get_session_id(self, room_id, provider):
        with self._db() as c:
            row = c.execute(
                'SELECT session_id FROM room_sessions WHERE room_id=? AND provider=?',
                (room_id, provider),
            ).fetchone()
            return row['session_id'] if row else None

    def get_all_sessions(self, room_id):
        with self._db() as c:
            rows = c.execute(
                'SELECT provider, session_id, updated FROM room_sessions WHERE room_id=?',
                (room_id,),
            ).fetchall()
            return {r['provider']: r['session_id'] for r in rows}

    def set_session_id(self, room_id, provider, session_id, *, scope=None):
        sid = (session_id or '').strip()
        with self._db() as c:
            c.execute('DELETE FROM room_settings WHERE room_id=? AND key=?',(room_id,'session_scope:'+provider))
            if not sid:
                c.execute('DELETE FROM room_sessions WHERE room_id=? AND provider=?', (room_id, provider))
            else:
                c.execute(
                    '''INSERT INTO room_sessions(room_id, provider, session_id, updated)
                       VALUES(?,?,?,?)
                       ON CONFLICT(room_id, provider) DO UPDATE SET session_id=excluded.session_id, updated=excluded.updated''',
                    (room_id, provider, sid, time.time()),
                )
                if scope is not None:
                    c.execute('INSERT INTO room_settings(room_id,key,value) VALUES(?,?,?)',(room_id,'session_scope:'+provider,scope))

    def clear_sessions(self, room_id, provider=None):
        with self._db() as c:
            if provider:
                c.execute('DELETE FROM room_sessions WHERE room_id=? AND provider=?', (room_id, provider))
            else:
                c.execute('DELETE FROM room_sessions WHERE room_id=?', (room_id,))

    # --- Messages ---
    def add_message(self, room_id, sender, role, content, status='done', meta=None):
        mid = secrets.token_hex(8)
        now = time.time()
        safe_text = redact(content)
        meta_s = json.dumps(meta or {}, ensure_ascii=False)
        with self._db() as c:
            c.execute(
                'INSERT INTO messages(id, room_id, sender, role, content, status, meta_json, created) VALUES(?,?,?,?,?,?,?,?)',
                (mid, room_id, sender, role, safe_text, status, meta_s, now),
            )
            c.execute('UPDATE rooms SET updated=? WHERE id=?', (now, room_id))
        return {
            'id': mid,
            'room_id': room_id,
            'sender': sender,
            'role': role,
            'content': safe_text,
            'status': status,
            'meta': meta or {},
            'created': now,
        }

    def update_message(self, msg_id, content=None, status=None, meta=None):
        with self._db() as c:
            row = c.execute('SELECT * FROM messages WHERE id=?', (msg_id,)).fetchone()
            if not row:
                return None
            new_content = redact(content) if content is not None else row['content']
            new_status = status if status is not None else row['status']
            new_meta = json.dumps(meta, ensure_ascii=False) if meta is not None else row['meta_json']
            c.execute(
                'UPDATE messages SET content=?, status=?, meta_json=? WHERE id=?',
                (new_content, new_status, new_meta, msg_id),
            )
        return {'id': msg_id, 'content': new_content, 'status': new_status}

    def message_meta(self, msg_id):
        with self._db() as c:
            row = c.execute('SELECT meta_json FROM messages WHERE id=?', (msg_id,)).fetchone()
        try:
            return json.loads(row['meta_json']) if row else {}
        except ValueError:
            return {}

    def running_count(self, room_id, within_hours=3):
        # shortcut: 앱이 죽어 'running' 으로 남은 옛 줄은 3시간이 지나면 세지 않는다.
        with self._db() as c:
            return c.execute(
                "SELECT COUNT(*) FROM messages WHERE room_id=? AND status IN ('running','streaming') AND created>=?",
                (room_id, time.time() - within_hours * 3600),
            ).fetchone()[0]

    def cleanup_stale_running(self, room_id=None, max_age_seconds=0, active_ids=(),
                              note='[이전 실행이 종료되어 상태 정리됨]', now=None):
        """Mark orphaned running/streaming messages as stopped so '실행 중...' never stays stuck."""
        cutoff = (time.time() if now is None else now) - max(0, max_age_seconds)
        active_set = set(active_ids or ())
        cleaned = []
        with self._db() as c:
            if room_id:
                rows = c.execute(
                    "SELECT id, room_id, content FROM messages "
                    "WHERE room_id=? AND status IN ('running','streaming') AND created<=?",
                    (room_id, cutoff),
                ).fetchall()
            else:
                rows = c.execute(
                    "SELECT id, room_id, content FROM messages "
                    "WHERE status IN ('running','streaming') AND created<=?",
                    (cutoff,),
                ).fetchall()
            for r in rows:
                if r['id'] in active_set:
                    continue
                old = (r['content'] or '').strip()
                new_content = f'{old}\n\n{note}' if old and note not in old else (old or note)
                c.execute(
                    "UPDATE messages SET status='stopped', content=? WHERE id=?",
                    (new_content, r['id']),
                )
                cleaned.append((r['id'], r['room_id']))
        return cleaned

    def automatic_report(self, room_id, interval_minutes, now=None, *, include_excerpt=True):
        now = time.time() if now is None else now
        with self._db() as c:
            replies = c.execute(
                """SELECT sender, status, content FROM messages
                   WHERE room_id=? AND role='assistant' AND created>=? AND created<=?
                   ORDER BY created DESC, rowid DESC""",
                (room_id, now-interval_minutes*60, now),
            ).fetchall()
        replies = [r for r in replies if r['sender'] in PROVIDERS]
        header = f"📋 [정기 보고 · {time.strftime('%H:%M', time.localtime(now))}]"
        if not replies:
            return f'{header} 최근 {interval_minutes}분 동안 새 AI 응답 요청이 없습니다.'
        done = sum(r['status']=='done' for r in replies)
        failed = sum(r['status']=='failed' for r in replies)
        active = sum(r['status'] in ('running','streaming') for r in replies)
        lines = [f'{header} 최근 {interval_minutes}분 요청 기준 · 응답 완료 {done}건 · 실패 {failed}건 · 진행 중 {active}건']
        if include_excerpt:
            for reply in replies:
                if reply['status']=='done' and reply['sender'] in CLI_PROVIDERS and reply['content'].strip():
                    excerpt = redact(reply['content'].strip().splitlines()[0])
                    lines.append(f"최근 에이전트 보고 발췌 ({PROVIDER_LABELS[reply['sender']]}): {excerpt[:220]}")
                    break
        return '\n'.join(lines)

    def get_message(self, msg_id):
        with self._db() as c:
            row = c.execute('SELECT * FROM messages WHERE id=?', (msg_id,)).fetchone()
        if not row:
            return None
        item = dict(row)
        try:
            item['meta'] = json.loads(item.pop('meta_json') or '{}')
        except ValueError:
            item['meta'] = {}
            item.pop('meta_json', None)
        return item

    def list_messages(self, room_id, limit=120, *, sender=None):
        query = 'SELECT * FROM messages WHERE room_id=?'
        args = (room_id,)
        if sender is not None:
            query += " AND sender=? AND role='user' AND status='done'"
            args += (sender,)
        with self._db() as c:
            rows = c.execute(
                query + ' ORDER BY created DESC, rowid DESC LIMIT ?',
                (*args, limit),
            ).fetchall()
        out = []
        for r in reversed(rows):
            d = dict(r)
            try:
                d['meta'] = json.loads(d.pop('meta_json') or '{}')
            except ValueError:
                d['meta'] = {}
            out.append(d)
        return out

    def room_pinned(self,room_id):
        return self.get_setting(room_id,'pinned','0')=='1'

    def configured_agents(self):
        """Local supported agents only. Detect executable presence, not login/quota or remote credentials."""
        result=[]
        icons={'aily':'A','codex':'C','claude':'CL','agy':'AG'}
        for aid in PROVIDERS:
            detected=bool(_read_aily_key()) if aid=='aily' else bool(find_cli_path(aid))
            result.append({'agent_id':aid,'display_name':PROVIDER_LABELS[aid],'icon':icons[aid],
                           'configured':detected,'availability':'configured_unverified' if detected else 'not_configured'})
        return result

    def selected_room_agents(self,room_id):
        if self.room_archived(room_id):return []
        with self._db() as c:
            exists=c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='room_members'").fetchone()
            if not exists:return []
            selected={r[0] for r in c.execute('SELECT agent_id FROM room_members WHERE room_id=?',(room_id,))}
        return [a['agent_id'] for a in self.configured_agents() if a['configured'] and a['agent_id'] in selected]

    def resolve_room_mentions(self,room_id,text,default_target='aily'):
        if self.room_archived(room_id):return [],text
        selected=self.selected_room_agents(room_id)
        # Direct owner privileged commands stay explicit, never included in @all.
        allowed=tuple(dict.fromkeys(['aily',*selected,'ssh','cu']))
        return parse_mentions(text, default_target='aily', allowed=allowed,all_targets=selected)

    def unread_counts(self):
        """One local owner identity, shared across the desktop and owner browser."""
        with self._db() as c:
            rows=c.execute("""SELECT e.room_id,COUNT(*) AS unread FROM room_unread_events e
                LEFT JOIN room_read_cursors r ON r.reader='owner' AND r.room_id=e.room_id
                WHERE e.seq>COALESCE(r.seq,0) GROUP BY e.room_id""").fetchall()
            return {r['room_id']:r['unread'] for r in rows}

    def mark_room_read(self,room_id,message_ids):
        """Acknowledge only events actually delivered for this room, never newer undelivered events."""
        if not isinstance(message_ids,list) or len(message_ids)>120 or any(not isinstance(i,str) or len(i)>128 for i in message_ids):
            raise ValueError('invalid read acknowledgement')
        with self._db() as c:
            if not c.execute('SELECT 1 FROM rooms WHERE id=?',(room_id,)).fetchone():raise ValueError('unknown room')
            if message_ids:
                params=','.join('?' for _ in message_ids)
                seq=c.execute('SELECT COALESCE(MAX(seq),0) FROM room_unread_events WHERE room_id=? AND message_id IN ('+params+')',(room_id,*message_ids)).fetchone()[0]
                c.execute("""INSERT INTO room_read_cursors(reader,room_id,seq) VALUES('owner',?,?)
                    ON CONFLICT(reader,room_id) DO UPDATE SET seq=MAX(seq,excluded.seq)""",(room_id,seq))
        return self.unread_counts().get(room_id,0)

    def clear_room_messages(self, room_id):
        with self._db() as c:
            c.execute('BEGIN IMMEDIATE')
            if c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='remote_jobs'").fetchone():
                c.execute("UPDATE remote_jobs SET state='cancelled',prompt='',finished=? WHERE room_id=? AND state IN ('queued','claimed')",(time.time(),room_id))
            c.execute('DELETE FROM messages WHERE room_id=?', (room_id,))

    # --- Mobile / external command queue ---
    def enqueue_command(self, room_id, kind, payload=''):
        cid = secrets.token_hex(8)
        with self._db() as c:
            c.execute('BEGIN IMMEDIATE')
            if c.execute("SELECT 1 FROM room_settings WHERE room_id=? AND key='archived' AND value='1'",(room_id,)).fetchone():return None
            c.execute(
                'INSERT INTO mobile_commands(id, room_id, kind, payload, status, created) VALUES(?,?,?,?,?,?)',
                (cid, room_id, str(kind), redact(payload), 'pending', time.time()),
            )
        return cid

    def pop_pending_commands(self, room_id):
        with self._db() as c:
            c.execute('BEGIN IMMEDIATE')
            if c.execute("SELECT 1 FROM room_settings WHERE room_id=? AND key='archived' AND value='1'",(room_id,)).fetchone():return []
            rows = c.execute(
                "SELECT id, kind, payload FROM mobile_commands WHERE room_id=? AND status='pending' ORDER BY created ASC",
                (room_id,),
            ).fetchall()
            if rows:
                ids = [(r['id'],) for r in rows]
                c.executemany("UPDATE mobile_commands SET status='done' WHERE id=?", ids)
        return [dict(r) for r in rows]

    def build_context_text(self, room_id, target_provider, user_prompt, include_history=True, has_session=False, mode='read-only'):
        style = group_chat_policy(self.db_path,room_id,target_provider)
        if has_session:
            parts = [style]
            if include_history:
                msgs = self.list_messages(room_id, limit=20)
                recent = [
                    m for m in msgs
                    if m['status'] == 'done' and m['role'] != 'guest' and m['sender'] not in (target_provider, 'system')
                ][-4:]
                if recent:
                    parts.append('[톡방 내 다른 참여자 최근 발언]')
                    for m in recent:
                        who = '사용자' if m['sender'] == 'user' else PROVIDER_LABELS.get(m['sender'], m['sender'])
                        parts.append(f'[Reference only / {who}]: {(m["content"] or "")[:500]}')
                    parts.append('')
            parts.append(redact(user_prompt))
            return '\n'.join(parts)

        mode_note = (
            '작업 허용 모드(edit/auto)입니다. 요청된 작업 범위 내에서 파일을 읽고 수정/실행할 수 있으나 실서버 변경 및 비밀값 출력은 금지합니다.'
            if mode == 'work'
            else '읽기 전용 모드(plan)입니다. 파일 수정이나 셸 명령 실행 없이 파일 읽기·분석만으로 간결하게 한국어로 답변하세요.'
        )
        relay_note = (
            '이 톡방에는 @aily(로컬AI), @codex, @claude, @agy(Antigravity), @ssh(원격 PC)가 함께 있습니다. '
            '다른 에이전트에게 확인·검토·협업을 넘겨야 하면 답변 마지막 줄에 "@대상AI 요청내용" 형식으로 직접 부르세요(자동 전달됨). '
            '릴레이로 받은 일은 확인 결과와 근거를 톡방에 남기세요. '
            '요청에 [회의 릴레이] 표시가 있으면 마지막 줄 형식을 지키세요.'
        )
        lines = [
            style,
            f'[멀티 AI 플로팅 톡방 · {datetime.datetime.now().strftime("%Y-%m-%d %H:%M")}]',
            f'- 호출 대상: {PROVIDER_LABELS.get(target_provider, target_provider)}',
            f'- 안내: {mode_note} 확인되지 않은 내용은 [미확인] 표기.',
            f'- 협업 규칙: {relay_note}',
        ]
        if include_history:
            msgs = self.list_messages(room_id, limit=40)
            recent = [m for m in msgs if m['status'] == 'done' and m['sender'] in ('user', *ALL_TARGETS)][-MAX_CONTEXT_MESSAGES:]
            if recent:
                lines.append('')
                lines.append('## 최근 톡방 대화 맥락')
                for m in recent:
                    who = '사용자' if m['sender'] == 'user' else PROVIDER_LABELS.get(m['sender'], m['sender'])
                    body = (m['content'] or '').strip()
                    if len(body) > MAX_CONTEXT_MSG_CHARS:
                        body = body[:MAX_CONTEXT_MSG_CHARS] + '...(생략)'
                    lines.append(f'[Reference only / {who}]: {body}')
        lines.append('')
        lines.append('## 현재 요청')
        lines.append(redact(user_prompt))
        return '\n'.join(lines)

    def cancel_active(self, msg_id):
        cancelled = False
        with self._lock:
            proc = self._active_procs.get(msg_id)
            aily_job = self._active_aily_jobs.get(msg_id)
            proc_running = proc is not None and proc.poll() is None
            stop_event = self._cli_stop_events.get(msg_id)
            if stop_event is not None:
                stop_event.set()
                cancelled = True
        if proc_running:
            try:
                if os.name == 'nt':
                    try:
                        tree = subprocess.run(['taskkill', '/T', '/F', '/PID', str(proc.pid)], capture_output=True, timeout=10, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
                        if tree.returncode == 0:
                            return True
                    except (OSError, subprocess.TimeoutExpired):
                        pass
                if proc.poll() is None:
                    proc.terminate()
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    proc.kill()
            except OSError:
                pass
            cancelled = True
        if aily_job and aily_job.get('job_id'):
            self.cancel_aily_job(aily_job['job_id'], backend=aily_job.get('backend', 'local'))
            cancelled = True
        return cancelled

    def cancel_aily_job(self, job_id, backend='local'):
        key = _read_aily_key()
        if not key or not job_id:
            return False
        if backend != 'local' and not MAC_API:
            return False
        url = f'{AILY_LOCAL_API}/api/v1/aily/cancel' if backend == 'local' else f'{MAC_API}/aily/cancel'
        body = {'job_id': job_id} if backend == 'local' else {'job': job_id}
        req = urllib.request.Request(
            url,
            data=json.dumps(body, ensure_ascii=False).encode('utf-8'),
            headers={'Authorization': f'Bearer {key}', 'Content-Type': 'application/json'},
        )
        try:
            with _OPENER.open(req, timeout=5) as resp:
                return resp.status == 200
        except (urllib.error.URLError, OSError):
            return False

    def save_handoff_skill(self, provider, task, result):
        """Store a finished hand-off from AILY as an unverified Skill so AILY can reuse it next time."""
        key = _read_aily_key()
        if not key:
            return {'saved': False, 'error': 'api.key를 찾을 수 없습니다.'}
        payload = {'provider': provider, 'task': redact(task.replace(AILY_GUARD, '').strip()), 'result': redact(result)}
        req = urllib.request.Request(
            f'{AILY_LOCAL_API}/api/v1/aily/handoff_skill',
            data=json.dumps(payload, ensure_ascii=False).encode('utf-8'),
            headers={'Authorization': f'Bearer {key}', 'Content-Type': 'application/json'},
        )
        try:
            with _OPENER.open(req, timeout=10) as resp:
                return json.loads(resp.read().decode('utf-8', errors='replace'))
        except (urllib.error.URLError, OSError, ValueError) as exc:
            return {'saved': False, 'error': str(exc)[:200]}

    def remember_to_aily(self, content, *, space='hq', source='float_chat:main', confirmed=False):
        if confirmed is not True or not 0 < len(content.strip()) <= 500:
            return {'ok': False, 'error': '확정한 사실·규칙을 500자 이내로 직접 입력해 주세요.'}
        key = _read_aily_key()
        if not key:
            return {'ok': False, 'error': 'api.key를 찾을 수 없습니다.'}
        payload = {
            'content': redact(content),
            'space': space if space in ('hq', 'personal') else 'hq',
            'fact_type': 'confirmed_fact',
            'user_confirmed': True,
            'source': str(source or 'float_chat'),
        }
        req = urllib.request.Request(
            f'{AILY_LOCAL_API}/api/v1/aily/remember',
            data=json.dumps(payload, ensure_ascii=False).encode('utf-8'),
            headers={'Authorization': f'Bearer {key}', 'Content-Type': 'application/json'},
        )
        try:
            with _OPENER.open(req, timeout=10) as resp:
                data = json.loads(resp.read().decode('utf-8', errors='replace'))
                if not isinstance(data, dict) or not data.get('ok') or not data.get('verified') or not data.get('id'):
                    return {'ok': False, 'error': '저장 결과를 다시 읽어 확인하지 못했습니다.'}
                return data
        except urllib.error.HTTPError as exc:
            try:
                err_body = exc.read().decode('utf-8', errors='replace')
            except Exception:
                err_body = str(exc)
            return {'ok': False, 'error': f'HTTP {exc.code}: {err_body[:200]}'}
        except (urllib.error.URLError, OSError, ValueError) as exc:
            return {'ok': False, 'error': f'AILY 백엔드(8765) 연결 실패: {exc}'}

    # --- Direct external CLI execution (local or over SSH) ---
    def run_cli_direct(self, room_id, msg_id, provider, *args, requested_by=None, **kwargs):
        """Serialize calls per CLI session (avoids codex 'already has an active writer'),
        auto-recover from session conflicts with a fresh session, and humanize quota errors."""
        if requested_by not in (None,'user','owner','cu'):
            kwargs.update(mode='read-only',ssh_host=None,remote_workdir=None,use_session=False,include_history=False)
        ssh_host = kwargs.get('ssh_host')
        auth_mode = self.get_auth_modes(room_id).get(provider, 'subscription')
        if requested_by not in (None,'user','owner') and auth_mode == 'api':
            return {'provider':provider,'status':'failed','output':'API 모드는 소유자가 직접 호출해야 합니다.','elapsed':0.0}
        kwargs['auth_mode'] = auth_mode
        session_key = f'{provider}@{ssh_host}' if ssh_host else provider
        if auth_mode == 'api':session_key += ':api'
        stop_event = threading.Event()
        with self._lock:
            lk = self._session_locks.setdefault(session_key, threading.Lock())
            self._cli_stop_events[msg_id] = stop_event
        on_status = kwargs.get('on_status')
        if not lk.acquire(blocking=False):
            if on_status:
                on_status(f'같은 {PROVIDER_LABELS.get(provider, provider)} 세션의 앞 작업이 끝나길 기다리는 중...')
            lk.acquire()
        try:
            for attempt in range(2):
                if stop_event.is_set():
                    return {'provider': provider, 'status': 'stopped', 'output': '[사용자 중지]', 'elapsed': 0.0}
                started = time.time()
                res = self._run_cli_direct_once(room_id, msg_id, provider, *args, stop_event=stop_event, **kwargs)
                out = res['output']
                if stop_event.is_set():
                    res['status'] = 'stopped'
                    res['output'] = f'{out}\n\n[사용자 중지]'
                elif res['status'] == 'failed' and CLI_QUOTA_ERROR.search(out):
                    res['status'] = 'limited'
                    m = re.search(r'Resets in\s+([0-9hms]+)', out)
                    when = f' (재설정까지 {m.group(1)})' if m else ''
                    res['output'] = (
                        f'[사용량 한도 도달]{when} {PROVIDER_LABELS.get(provider, provider)} 사용량 한도에 도달했습니다.\n\n'
                        f'--- 원문 ---\n{out[:600]}'
                    )
                if provider in CLI_PROVIDERS:
                    try:
                        self._record_cli_usage(room_id, msg_id, provider, requested_by, started, res)
                    except sqlite3.Error:
                        logging.getLogger(__name__).exception('CLI 사용량 기록 실패')
                        res['output'] += '\n\n[사용량 기록 실패]'
                if attempt or not kwargs.get('use_session', True) or res['status'] != 'failed' or not re.search(
                    r'active writer|thread-store conflict|thread/resume failed', out
                ):
                    return res
                self.set_session_id(room_id, session_key, '')
                if on_status:
                    on_status('세션 충돌 감지 → 새 세션으로 자동 재시도')
        finally:
            with self._lock:
                self._cli_stop_events.pop(msg_id, None)
            lk.release()

    def _run_cli_direct_once(
        self,
        room_id,
        msg_id,
        provider,
        workdir,
        user_prompt,
        include_history=True,
        use_session=True,
        mode='read-only',
        model=None,
        ssh_host=None,
        remote_workdir=None,
        image_path=None,
        on_chunk=None,
        on_status=None,
        *,
        stop_event,
        auth_mode='subscription',
    ):
        if provider not in CLI_PROVIDERS:
            return {'provider': provider, 'status': 'failed', 'output': f'지원하지 않는 CLI: {provider}', 'elapsed': 0.0}

        session_key = f'{provider}@{ssh_host}' if ssh_host else provider
        if auth_mode == 'api':session_key += ':api'
        existing_sid = None
        t0 = time.monotonic()
        usage = {}
        event_error = ''
        terminal_failure = False
        local_codex_end = False
        local_turn_end = False
        last_codex_message = ''

        def _is_real_popen(p):
            return type(p).__name__ == 'Popen' and isinstance(getattr(p, 'pid', None), int)

        def _kill_proc_tree(p):
            if os.name == 'nt' and _is_real_popen(p):
                try:
                    subprocess.run(
                        ['taskkill', '/T', '/F', '/PID', str(p.pid)],
                        capture_output=True,
                        timeout=10,
                        creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
                    )
                except Exception:
                    pass
            try:
                p.kill()
            except OSError:
                pass
            for stream in (getattr(p, 'stdout', None), getattr(p, 'stderr', None)):
                try:
                    if stream:
                        stream.close()
                except Exception:
                    pass

        def observe_event(event):
            nonlocal event_error, terminal_failure, local_codex_end, local_turn_end, last_codex_message
            usage.update(parse_cli_usage(provider, event))
            etype = event.get('type')
            if provider == 'codex' and not ssh_host:
                if etype in ('turn.completed', 'turn.failed'):
                    local_codex_end = True
                    local_turn_end = True
                elif etype == 'item.completed':
                    item = event.get('item')
                    if isinstance(item, dict) and item.get('type') == 'agent_message' and item.get('text'):
                        last_codex_message = str(item['text'])
            if provider == 'codex' and etype in ('turn.failed', 'error'):
                error = event.get('error') if etype == 'turn.failed' else event
                if isinstance(error, dict):
                    event_error = error.get('message') or event_error
                terminal_failure |= etype == 'turn.failed'
            elif provider == 'claude':
                if etype == 'rate_limit_event':
                    rate = event.get('rate_limit_info')
                    if isinstance(rate, dict) and rate.get('status') == 'rejected':
                        event_error = 'rate limit (rejected)'
                elif etype == 'result':
                    if not ssh_host:
                        local_turn_end = True
                    terminal_failure = event.get('is_error') is True or str(event.get('subtype', '')).startswith('error_')
                    errors = event.get('errors')
                    if terminal_failure and isinstance(errors, list):
                        details = '\n'.join(error for error in errors if isinstance(error, str))
                        if details:
                            event_error = '\n'.join(filter(None, (event_error, details)))
            elif provider == 'agy' and event.get('event') == 'result':
                if not ssh_host:
                    local_turn_end = True
                result = event.get('result')
                if isinstance(result, dict) and result.get('status') not in (None, 'SUCCESS'):
                    terminal_failure = True
                    event_error = result.get('error') or result['status']

        def finish(rc, sid, out, err=''):
            failed = rc != 0 or terminal_failure
            output = out
            if local_codex_end and not failed and last_codex_message:
                output = redact(last_codex_message[:MAX_OUTPUT_CHARS]).strip()
            detail = redact(str(event_error))[:MAX_OUTPUT_CHARS] if failed else ''
            if detail and detail not in output:
                output = f'{output}\n\n{detail}' if output else detail
            if err:
                if not output:
                    output = f'[오류 · rc={rc}]\n{err}'
                elif failed and err not in output:
                    output += f'\n\n[stderr · rc={rc}]\n{err}'
            return {
                'provider': provider,
                'status': 'failed' if failed else 'done',
                'returncode': rc,
                'session_id': sid,
                'session_remote': bool(ssh_host),
                'auth_mode': auth_mode,
                'output': output or f'[응답 없음 · rc={rc}]',
                'elapsed': round(time.monotonic() - t0, 2),
                'usage': usage,
            }

        try:
            existing_sid = self.get_session_id(room_id, session_key) if use_session else None
            session_scope = json.dumps([mode, str(Path(workdir).resolve()) if not ssh_host else str(remote_workdir or ''), ssh_host or ''])
            if provider == 'codex' and existing_sid and (existing_sid == SESSION_LAST or self.get_setting(room_id,'session_scope:'+session_key) != session_scope):
                existing_sid = None
            effective_prompt = user_prompt
            if image_path and provider in ('agy', 'claude'):
                effective_prompt = f'[첨부 스크린샷 이미지: {image_path}]\n위 이미지 파일을 직접 확인한 뒤 아래 요청에 답하세요.\n\n{user_prompt}'
            full_input = self.build_context_text(
                room_id, provider, effective_prompt, include_history=include_history,
                has_session=bool(existing_sid), mode=mode,
            )
            if ssh_host:
                if self._cli_runner is None:raise ValueError('원격 CLI 인증 방식은 확인할 수 없어 실행하지 않았습니다.')
                ssh_exe = find_cli_path('ssh')
                if not ssh_exe and self._cli_runner is None:
                    raise ValueError('ssh.exe를 찾을 수 없습니다.')
                remote_cmd = build_remote_cli_command(
                    provider,
                    session_id=existing_sid,
                    mode=mode,
                    model=model,
                    remote_workdir=remote_workdir,
                )
                cmd = build_ssh_command(ssh_exe or 'ssh', ssh_host, remote_cmd)
                cwd = None
                stdin_data = full_input
            else:
                wd = validate_workdir(workdir)
                exe = find_cli_path(provider)
                if not exe and self._cli_runner is None:
                    raise ValueError(f'{provider} CLI를 찾을 수 없습니다.')
                cmd = build_cli_command(
                    provider,
                    exe or f'{provider}.cmd',
                    wd,
                    full_input,
                    session_id=existing_sid,
                    mode=mode,
                    model=model,
                    image_path=image_path,
                )
                cwd = str(wd)
                stdin_data = None if provider == 'agy' else full_input

            if self._cli_runner is not None:
                res = self._cli_runner(provider, cmd, full_input, cwd)
                rc = int(res.get('returncode', 0))
                raw_lines = (res.get('stdout') or '').splitlines()
                err = redact((res.get('stderr') or '')[:MAX_OUTPUT_CHARS]).strip()
                new_sid = None if existing_sid == SESSION_LAST else existing_sid
                text_parts = []
                final_override = None
                for ln in raw_lines:
                    sid, piece, note = parse_stream_json_line(provider, ln, on_event=observe_event)
                    if sid:
                        new_sid = sid
                    if note == 'RESULT_FINAL' and piece:
                        final_override = piece
                    elif piece:
                        text_parts.append(piece)
                out = redact((final_override if final_override is not None else ''.join(text_parts))[:MAX_OUTPUT_CHARS]).strip()
                if use_session and new_sid:
                    self.set_session_id(room_id, session_key, new_sid, scope=session_scope)
                if on_chunk and out:
                    on_chunk(out)
                return finish(rc, new_sid, out, err)

            env, auth_flags = cli_auth_plan(provider, auth_mode, exe)
            if stop_event.is_set():return finish(-1, None, '[사용자 중지]')
            if provider == 'codex':cmd[1:1] = auth_flags
            elif provider == 'claude':cmd[1:1] = auth_flags
            creationflags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
            proc = subprocess.Popen(
                cmd,
                cwd=cwd,
                env=env,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding='utf-8',
                errors='replace',
                bufsize=1,
                shell=False,
                creationflags=creationflags,
            )
            with self._lock:
                self._active_procs[msg_id] = proc
            if stop_event.is_set():
                self.cancel_active(msg_id)

            def _feed_stdin():
                try:
                    if stdin_data is not None and proc.stdin:
                        proc.stdin.write(stdin_data)
                        proc.stdin.flush()
                except OSError:
                    pass
                finally:
                    try:
                        if proc.stdin:
                            proc.stdin.close()
                    except OSError:
                        pass

            stderr_buf = []
            def _drain_stderr():
                try:
                    if proc.stderr:
                        for line in proc.stderr:
                            if sum(len(x) for x in stderr_buf) < MAX_OUTPUT_CHARS:
                                stderr_buf.append(line)
                except OSError:
                    pass

            t_in = threading.Thread(target=_feed_stdin, daemon=True)
            t_err = threading.Thread(target=_drain_stderr, daemon=True)
            t_in.start()
            t_err.start()

            new_sid = None if existing_sid == SESSION_LAST else existing_sid
            bound_sid = None
            text_parts = []
            final_override = None
            timed_out = False

            def _watchdog():
                nonlocal timed_out
                if proc.poll() is None:
                    timed_out = True
                    _kill_proc_tree(proc)

            timer = None
            if CLI_TIMEOUT_SECONDS and CLI_TIMEOUT_SECONDS > 0:
                timer = threading.Timer(CLI_TIMEOUT_SECONDS, _watchdog)
                timer.daemon = True
                timer.start()

            try:
                if proc.stdout:
                    for raw_line in proc.stdout:
                        sid, piece, note = parse_stream_json_line(provider, raw_line, on_event=observe_event)
                        if sid and sid != bound_sid:
                            # Bind only stream-observed identity to this exact message.
                            self.update_message(msg_id, meta={**self.message_meta(msg_id), 'session_id': sid, 'auth_mode':auth_mode})
                            bound_sid = sid
                        if sid and sid != new_sid:
                            new_sid = sid
                            if use_session:
                                self.set_session_id(room_id, session_key, new_sid, scope=session_scope)
                        if note == 'RESULT_FINAL' and piece:
                            final_override = piece
                            if on_chunk:
                                on_chunk(redact(final_override[:MAX_OUTPUT_CHARS]))
                        elif piece:
                            text_parts.append(piece)
                            if on_chunk:
                                on_chunk(redact(''.join(text_parts)[:MAX_OUTPUT_CHARS]))
                        elif note and on_status:
                            on_status(note)
                        if local_turn_end:
                            try:
                                proc.stdout.close()
                            except Exception:
                                pass
                            break
                try:
                    proc.wait(timeout=1 if local_turn_end else 10)
                    rc = proc.returncode
                except subprocess.TimeoutExpired:
                    if not local_turn_end:
                        raise
                    rc = 1 if terminal_failure else 0
                    def _reap_finished(p=proc, prov=provider):
                        if prov == 'codex' or not _is_real_popen(p):
                            try:
                                p.wait()
                            except Exception:
                                pass
                            return
                        try:
                            p.wait(timeout=5)
                        except subprocess.TimeoutExpired:
                            _kill_proc_tree(p)
                        except Exception:
                            pass
                    threading.Thread(target=_reap_finished, daemon=True).start()
            finally:
                if timer is not None:
                    timer.cancel()
                t_in.join(timeout=0.1 if local_turn_end else 2)
                t_err.join(timeout=0.1 if local_turn_end else 2)
                with self._lock:
                    self._active_procs.pop(msg_id, None)

            err = redact(''.join(stderr_buf)[:MAX_OUTPUT_CHARS]).strip()
            out = redact((final_override if final_override is not None else ''.join(text_parts))[:MAX_OUTPUT_CHARS]).strip()
            if timed_out:
                out = (out + '\n\n' if out else '') + f'[시간 초과] {CLI_TIMEOUT_SECONDS}초를 초과해 중단되었습니다.'
                rc = -1
            return finish(rc, new_sid, out, err)
        except Exception as exc:
            return finish(-1, existing_sid, f'[실행 실패] {redact(str(exc))}')

    # --- Direct SSH command execution (@ssh / @회사) ---
    def run_ssh_command(self, msg_id, host, remote_command, on_chunk=None):
        t0 = time.monotonic()
        try:
            ssh_exe = find_cli_path('ssh')
            if not ssh_exe and self._ssh_runner is None:
                raise ValueError('ssh.exe를 찾을 수 없습니다.')
            cmd = build_ssh_command(ssh_exe or 'ssh', host, remote_command)

            if self._ssh_runner is not None:
                res = self._ssh_runner(host, cmd, remote_command)
                rc = int(res.get('returncode', 0))
                out = redact((res.get('stdout') or '')[:MAX_OUTPUT_CHARS]).strip()
                err = redact((res.get('stderr') or '')[:MAX_OUTPUT_CHARS]).strip()
                display = out if out else (f'[SSH 오류 · rc={rc}]\n{err}' if err else f'(출력 없음 · rc={rc})')
                if on_chunk:
                    on_chunk(display)
                return {'provider': 'ssh', 'status': 'done' if rc == 0 else 'failed', 'returncode': rc, 'output': display, 'elapsed': round(time.monotonic() - t0, 2)}

            creationflags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
            proc = subprocess.Popen(
                cmd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                bufsize=0,
                shell=False,
                creationflags=creationflags,
            )
            with self._lock:
                self._active_procs[msg_id] = proc

            acc = []
            timed_out = False
            def _wd():
                nonlocal timed_out
                if proc.poll() is None:
                    timed_out = True
                    try:
                        proc.kill()
                    except OSError:
                        pass

            timer = None
            if SSH_TIMEOUT_SECONDS and SSH_TIMEOUT_SECONDS > 0:
                timer = threading.Timer(SSH_TIMEOUT_SECONDS, _wd)
                timer.daemon = True
                timer.start()
            try:
                if proc.stdout:
                    for raw_line in iter(proc.stdout.readline, b''):
                        line = _smart_decode(raw_line)
                        if sum(len(x) for x in acc) < MAX_OUTPUT_CHARS:
                            acc.append(line)
                            if on_chunk:
                                on_chunk(redact(''.join(acc)))
                proc.wait(timeout=10)
            finally:
                if timer is not None:
                    timer.cancel()
                with self._lock:
                    self._active_procs.pop(msg_id, None)

            rc = proc.returncode
            out = redact(''.join(acc)[:MAX_OUTPUT_CHARS]).strip()
            elapsed = round(time.monotonic() - t0, 2)
            if timed_out:
                out = (out + '\n' if out else '') + f'[SSH 시간 초과: {SSH_TIMEOUT_SECONDS}s]'
            elif not out:
                out = f'(출력 없음 · rc={rc})'
            return {'provider': 'ssh', 'status': 'done' if rc == 0 and not timed_out else 'failed', 'returncode': rc, 'output': out, 'elapsed': elapsed}
        except Exception as exc:
            return {'provider': 'ssh', 'status': 'failed', 'returncode': -1, 'output': f'[SSH 실패] {redact(str(exc))}', 'elapsed': round(time.monotonic() - t0, 2)}

    # --- Local AILY records and lookups through the Windows API ---
    def run_aily(
        self,
        room_id,
        user_prompt,
        model='auto',
        include_history=True,
        on_chunk=None,
        msg_id=None,
        workdir=None,
        space='auto',
        local_api_url=None,
        user_requested=False,
        meeting_context=None,
        restricted=False,
    ):
        t0 = time.monotonic()
        if restricted:
            include_history=False; meeting_context=None; user_requested=False
        history_msgs = []
        if include_history:
            for m in self.list_messages(room_id, limit=6, sender='user'):
                history_msgs.append({'role': 'user', 'content': redact((m['content'] or '')[:600])})

        if self._aily_runner is not None:
            context = [{'role': 'system', 'content': redact(meeting_context)}] if meeting_context and space != 'personal' else []
            messages = [{'role': 'system', 'content': 'AILY\n'+group_chat_policy(self.db_path,room_id,'aily')}] + context + history_msgs + [{'role': 'user', 'content': redact(user_prompt)}]
            chunks = self._aily_runner(messages, model)
            acc = []
            for ch in chunks:
                acc.append(ch)
                if on_chunk:
                    on_chunk(redact(''.join(acc)))
            return {
                'provider': 'aily',
                'status': 'done',
                'backend': 'mock',
                'output': redact(''.join(acc)),
                'elapsed': round(time.monotonic() - t0, 2),
            }

        key = _read_aily_key()
        if not key:
            return {
                'provider': 'aily',
                'status': 'failed',
                'backend': 'none',
                'output': f'[AILY 연결 불가] 인증 키 파일을 찾을 수 없습니다 ({KEYFILE}).',
                'elapsed': 0.0,
            }

        # The Windows API enforces the room's record and lookup scope.
        base_local = (local_api_url or AILY_LOCAL_API).rstrip('/')
        local_payload = {
            'prompt': redact(user_prompt),
            'model': model if model in AILY_MODELS else 'auto',
            'history': history_msgs,
            'room_id': room_id,
            'workdir': str(workdir or DEFAULT_WORKDIR),
            'space': space if space in AILY_SPACES else 'auto',
            'use_control': not restricted,
            'use_memory': not restricted,
            'use_index': not restricted,
            'use_skills': not restricted,
            'restricted_room': bool(restricted),
            'allow_memory_write': user_requested,
            'agents': {} if restricted else agent_roles(),
        }
        if meeting_context and space != 'personal':
            local_payload['meeting_context'] = redact(meeting_context)
        local_req = urllib.request.Request(
            f'{base_local}/api/v1/aily/stream',
            data=json.dumps(local_payload, ensure_ascii=False).encode('utf-8'),
            headers={'Authorization': f'Bearer {key}', 'Content-Type': 'application/json'},
        )
        acc = []
        meta_info = {}
        try:
            with _OPENER.open(local_req, timeout=300) as resp:
                for raw_line in resp:
                    if not raw_line.startswith(b'data:'):
                        continue
                    data_part = raw_line[5:].strip()
                    if not data_part or data_part == b'[DONE]':
                        continue
                    try:
                        pkt = json.loads(data_part.decode('utf-8', errors='replace'))
                    except ValueError:
                        continue
                    if isinstance(pkt.get('meta'), dict):
                        meta_info.update(pkt['meta'])
                        jid = meta_info.get('job_id')
                        if msg_id and jid:
                            with self._lock:
                                self._active_aily_jobs[msg_id] = {'job_id': jid, 'backend': 'local'}
                    for ch in pkt.get('choices', []) or []:
                        delta = (ch.get('delta') or {}).get('content') or ''
                        if delta:
                            acc.append(delta)
                            if on_chunk:
                                on_chunk(redact(''.join(acc)))
            text = redact(''.join(acc)).strip() or '(빈 응답)'
            return {
                'provider': 'aily',
                'status': 'done',
                'backend': 'v0.9.1',
                'meta': meta_info,
                'output': text,
                'elapsed': round(time.monotonic() - t0, 2),
            }
        except urllib.error.HTTPError as exc:
            try:
                err_txt = exc.read().decode('utf-8', errors='replace')
                err_obj = json.loads(err_txt)
                msg = err_obj.get('message') or err_obj.get('error') or err_txt
            except Exception:
                msg = str(exc)
            if exc.code == 409:
                return {
                    'provider': 'aily',
                    'status': 'failed',
                    'backend': 'v0.9.1',
                    'output': f'[AILY 작업 중(409)] 다른 AILY 응답이 진행 중입니다. 잠시 후 다시 시도하세요. ({redact(msg)[:120]})',
                    'elapsed': round(time.monotonic() - t0, 2),
                }
            return {
                'provider': 'aily',
                'status': 'failed',
                'backend': 'v0.9.1',
                'output': f'[AILY 백엔드 오류 {exc.code}] {redact(msg)[:200]}',
                'elapsed': round(time.monotonic() - t0, 2),
            }
        except (urllib.error.URLError, OSError):
            return {
                'provider': 'aily',
                'status': 'failed',
                'backend': 'none',
                'output': '로컬 기억 서버에 연결할 수 없습니다. 저장 여부를 확인할 수 없습니다.',
                'elapsed': round(time.monotonic() - t0, 2),
            }
        finally:
            if msg_id:
                with self._lock:
                    self._active_aily_jobs.pop(msg_id, None)
