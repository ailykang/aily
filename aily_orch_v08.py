# -*- coding: utf-8 -*-
"""AILY v0.8/v0.9.1: Approval-gated multi-AI orchestrator with subscription isolation, rules-hash checks, cancel/resume, failure fallback, project isolation, and experience accumulation."""
from contextlib import contextmanager
import datetime
import hashlib
import hmac
import json
import os
import re
import secrets
import shutil
import subprocess
import threading
import time
from pathlib import Path

from aily_config import CONTROL_DIR, FORBIDDEN_PREFIXES

APPROVAL_TTL_SECONDS = 600
CLI_TIMEOUT_SECONDS = 180
MAX_OUTPUT_CHARS = 32000
MAX_SNAPSHOT_FILES = 5000
API_KEY_ENVS = ('OPENAI_API_KEY', 'ANTHROPIC_API_KEY', 'GEMINI_API_KEY', 'GOOGLE_API_KEY', 'CODEX_API_KEY')
PROVIDERS = ('codex', 'claude', 'gemini')
_TEST_RUNNER = None

ORCH_LOCK = threading.RLock()
ACTIVE_PROCS = {}      # run_id -> {'proc': Popen, 'started': float, 'provider': str, 'stage': str}
CANCEL_FLAGS = set()   # run_id set


@contextmanager
def _db(connect_fn):
    c = connect_fn()
    try:
        with c:
            yield c
    finally:
        c.close()


def init_tables(connect_fn):
    with _db(connect_fn) as c:
        c.execute('''
        CREATE TABLE IF NOT EXISTS v08_orch_runs(
            id TEXT PRIMARY KEY,
            task_key TEXT NOT NULL,
            project TEXT NOT NULL,
            workdir TEXT NOT NULL,
            provider TEXT NOT NULL,
            mode TEXT NOT NULL,
            role TEXT NOT NULL,
            prompt TEXT NOT NULL,
            packet TEXT NOT NULL,
            command_preview TEXT NOT NULL,
            token TEXT NOT NULL,
            status TEXT NOT NULL,
            output TEXT,
            stderr TEXT,
            returncode INTEGER,
            fail_count INTEGER NOT NULL DEFAULT 0,
            parent_run_id TEXT,
            created REAL NOT NULL,
            expires_at REAL NOT NULL,
            finished_at REAL
        )''')
        existing_cols = {r['name'] for r in c.execute('PRAGMA table_info(v08_orch_runs)').fetchall()}
        extra_cols = {
            'rules_hash': 'TEXT',
            'project_rules_hash': 'TEXT',
            'decisions_hash': 'TEXT',
            'chat_id': 'TEXT',
            'scope': 'TEXT',
            'checkpoint': 'TEXT',
            'experience_id': 'INTEGER',
        }
        for col, ctype in extra_cols.items():
            if col not in existing_cols:
                c.execute(f'ALTER TABLE v08_orch_runs ADD COLUMN {col} {ctype}')
        c.execute('CREATE INDEX IF NOT EXISTS idx_v08_task_key ON v08_orch_runs(task_key, created)')
        c.execute('''
        CREATE TABLE IF NOT EXISTS v091_experiences(
            id INTEGER PRIMARY KEY,
            run_id TEXT NOT NULL,
            project TEXT NOT NULL,
            scope TEXT NOT NULL,
            provider TEXT NOT NULL,
            status TEXT NOT NULL,
            verified_facts TEXT NOT NULL,
            ai_hypotheses TEXT NOT NULL,
            changed_files TEXT NOT NULL,
            executed_actions TEXT NOT NULL,
            verification_result TEXT NOT NULL,
            errors_and_fixes TEXT NOT NULL,
            reusable_skills TEXT NOT NULL,
            next_resume_point TEXT NOT NULL,
            promoted_memory_id INTEGER,
            promoted_skill_id INTEGER,
            created REAL NOT NULL
        )''')


def _subscription_safe_env():
    """Strip pay-per-token API key env vars so CLIs only use existing subscription logins."""
    env = os.environ.copy()
    stripped = []
    for k in API_KEY_ENVS:
        if k in env:
            env.pop(k, None)
            stripped.append(k)
    return env, stripped


def _find_cli_path(name):
    appdata = os.environ.get('APPDATA', '')
    npm_dir = Path(appdata) / 'npm' if appdata else None
    if npm_dir and (npm_dir / f'{name}.cmd').is_file():
        return str(npm_dir / f'{name}.cmd')
    w_cmd = shutil.which(f'{name}.cmd') or shutil.which(name)
    if w_cmd and Path(w_cmd).is_file():
        return str(w_cmd)
    return None


def detect_providers(check_auth=False):
    home = Path.home()
    env, stripped_keys = _subscription_safe_env()
    out = {}
    for name in PROVIDERS:
        found = _find_cli_path(name)
        installed = bool(found)
        version = None
        authenticated = False
        auth_method = 'unauthenticated'
        auth_note = ''

        if installed:
            if name == 'codex':
                authenticated = (home / '.codex' / 'auth.json').is_file()
                auth_method = 'chatgpt_subscription' if authenticated else 'missing_auth_json'
            elif name == 'claude':
                authenticated = (home / '.claude' / '.credentials.json').is_file()
                auth_method = 'claude_subscription' if authenticated else 'missing_credentials'
            elif name == 'gemini':
                authenticated = (home / '.gemini' / 'oauth_creds.json').is_file()
                auth_method = 'oauth_personal' if authenticated else 'missing_oauth_creds'

            if check_auth:
                try:
                    if name == 'codex':
                        vcp = subprocess.run([found, '--version'], env=env, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=6, shell=False)
                        if vcp.returncode == 0:
                            version = vcp.stdout.strip()[:80]
                        scp = subprocess.run([found, 'login', 'status'], env=env, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=8, shell=False)
                        txt = (scp.stdout + ' ' + scp.stderr).strip()
                        authenticated = (scp.returncode == 0 and 'logged in' in txt.casefold())
                        auth_note = txt[:160]
                    elif name == 'claude':
                        vcp = subprocess.run([found, '--version'], env=env, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=6, shell=False)
                        if vcp.returncode == 0:
                            version = vcp.stdout.strip()[:80]
                        scp = subprocess.run([found, 'auth', 'status'], env=env, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=8, shell=False)
                        info = json.loads(scp.stdout)
                        authenticated = bool(info.get('loggedIn')) and info.get('authMethod') != 'api_key'
                        auth_method = str(info.get('authMethod') or 'unknown')
                        auth_note = f"authMethod={auth_method}"
                    elif name == 'gemini':
                        vcp = subprocess.run([found, '--version'], env=env, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=6, shell=False)
                        if vcp.returncode == 0:
                            version = vcp.stdout.strip()[:80]
                        gs = home / '.gemini' / 'settings.json'
                        if gs.is_file():
                            d = json.loads(gs.read_text(encoding='utf-8', errors='replace'))
                            sel = d.get('selectedAuthType') or d.get('security', {}).get('auth', {}).get('selectedAuthType')
                            authenticated = authenticated and (sel == 'oauth-personal')
                            auth_method = str(sel or auth_method)
                            auth_note = f"selectedAuthType={auth_method}"
                except Exception as exc:
                    authenticated = False
                    auth_note = str(exc)[:120]

        callable_ok = installed and authenticated
        out[name] = {
            'installed': installed,
            'available': callable_ok,  # backward compatibility
            'authenticated': authenticated,
            'callable': callable_ok,
            'usage': 'UNKNOWN',
            'version': version,
            'path': found,
            'auth_method': auth_method,
            'auth_note': auth_note,
            'api_key_envs_stripped': stripped_keys,
        }
    return out


def load_control_projects(*, old_mod):
    projects = []
    if not CONTROL_DIR:
        return projects
    resume_path = CONTROL_DIR / 'RESUME.md'
    if resume_path.is_file():
        try:
            text = resume_path.read_text(encoding='utf-8', errors='replace')
            for line in text.splitlines():
                if not line.startswith('|'):
                    continue
                parts = [p.strip() for p in line.strip('|').split('|')]
                if len(parts) < 3 or parts[0] in ('프로젝트', '---') or parts[0].startswith('---'):
                    continue
                name = parts[0]
                raw_path = parts[1].strip('` ').strip()
                note = parts[2]
                if not raw_path:
                    continue
                try:
                    hp = old_mod.safe_path(raw_path)
                except ValueError:
                    continue
                workdir = str(hp.parent if hp.suffix else hp)
                projects.append({
                    'name': name,
                    'handoff_path': str(hp),
                    'workdir': workdir,
                    'note': note[:200],
                })
        except OSError:
            pass

    return projects


def recommend_provider(prompt, role='task'):
    q = (prompt or '').casefold()
    if role == 'audit' or re.search(r'감사|리뷰|반박|설계|qa|테스트|검증', q):
        return 'codex'
    if re.search(r'최적화|성능|분석|대량|아카이브|리팩터|복합', q):
        return 'gemini'
    if re.search(r'기획|고난도|교차|아키텍처|협의', q):
        return 'claude'
    return 'codex'


def _sha16_file(path_obj):
    if not path_obj or not path_obj.is_file():
        return 'missing'
    try:
        return hashlib.sha256(path_obj.read_bytes()).hexdigest()[:16]
    except OSError:
        return 'unreadable'


def _compute_rules_hashes(workdir):
    wd = Path(workdir)
    hq_rules = CONTROL_DIR / 'RULES.md' if CONTROL_DIR else None
    rules_hash = _sha16_file(hq_rules)
    proj_hash = 'none'
    proj_rule_file = ''
    for rname in ('AGENTS.md', 'CLAUDE.md'):
        rf = wd / rname
        if rf.is_file():
            proj_hash = _sha16_file(rf)
            proj_rule_file = rname
            break
    dec_file = wd / 'DECISIONS.md'
    if not dec_file.is_file():
        dec_file = CONTROL_DIR / 'mailbox' / 'DECISIONS.md' if CONTROL_DIR else None
    decisions_hash = _sha16_file(dec_file)
    return {
        'rules_hash': rules_hash,
        'project_rules_hash': proj_hash,
        'project_rule_file': proj_rule_file,
        'decisions_hash': decisions_hash,
    }


def _extract_latest_decisions(workdir, scope, agent_mod, redact_fn):
    """Ensure latest decisions take precedence over older historical items."""
    out = []
    wd_dec = Path(workdir) / 'DECISIONS.md'
    if wd_dec.is_file():
        try:
            txt = wd_dec.read_text(encoding='utf-8', errors='replace')
            lines = txt.splitlines()
            out.append(f"[프로젝트 최신 결정 · {wd_dec.name}]\n" + redact_fn('\n'.join(lines[-25:])[:1000]))
        except OSError:
            pass
    hq_dec = CONTROL_DIR / 'mailbox' / 'DECISIONS.md' if CONTROL_DIR else None
    if hq_dec and hq_dec.is_file():
        try:
            raw = hq_dec.read_text(encoding='utf-8', errors='replace')
            blocks = [b.strip() for b in re.split(r'(?m)^(?=## D-)', raw) if b.startswith('## D-')]
            allowed = []
            for b in reversed(blocks):
                if agent_mod is None or agent_mod.is_cross_scope_allowed(b, scope):
                    allowed.append(redact_fn(b[:380]))
                if len(allowed) >= 2:
                    break
            if allowed:
                out.append('[HQ 최신 확정 결정 우선]\n' + '\n---\n'.join(allowed))
        except OSError:
            pass
    return '\n\n'.join(out)


def _check_workdir(raw_dir, mode, *, old_mod, base_dir, keyfile):
    if not isinstance(raw_dir, str) or not raw_dir.strip():
        raise ValueError('작업 폴더 경로를 입력하세요.')
    wd = old_mod.safe_path(raw_dir.strip())
    if not wd.is_dir():
        raise ValueError('작업 경로가 존재하는 폴더가 아닙니다.')
    norm = os.path.normcase(str(wd))
    for prefix in FORBIDDEN_PREFIXES:
        if norm == prefix or norm.startswith(prefix + os.sep):
            raise ValueError('실서버/금지 경로는 오케스트레이터 대상에서 제외됩니다.')
    if keyfile is not None and (wd == keyfile or keyfile.parent in wd.parents):
        raise ValueError('인증 파일 경로는 작업 폴더로 지정할 수 없습니다.')
    if mode == 'workspace-write' and base_dir is not None and (wd == base_dir or base_dir in wd.parents):
        raise ValueError('AILY 프로그램 폴더는 workspace-write 모드로 실행할 수 없습니다 (read-only만 허용).')
    return wd


def _build_command(provider, exe_path, mode, workdir):
    if provider == 'codex':
        sb = 'workspace-write' if mode == 'workspace-write' else 'read-only'
        return [exe_path, 'exec', '--sandbox', sb, '--ephemeral', '--skip-git-repo-check', '-C', str(workdir), '-']
    if provider == 'claude':
        if mode == 'workspace-write':
            return [exe_path, '-p', '--output-format', 'text', '--permission-mode', 'acceptEdits', '--no-session-persistence']
        # Physically restrict tools in read-only mode to prevent write/shell bypass.
        return [exe_path, '-p', '--output-format', 'text', '--permission-mode', 'plan', '--tools', 'Read,Glob,Grep', '--disallowedTools', 'Edit,Write,Bash', '--no-session-persistence']
    if provider == 'gemini':
        am = 'auto_edit' if mode == 'workspace-write' else 'plan'
        return [exe_path, '--approval-mode', am, '-o', 'text', '-p', '위 관제 패킷 지시에 따라 답변하세요.']
    raise ValueError('지원하지 않는 AI CLI입니다.')


def _safe_slice(path_obj, max_chars, from_end=False):
    if not path_obj.is_file():
        return ''
    try:
        txt = path_obj.read_text(encoding='utf-8', errors='replace')
    except OSError:
        return ''
    if len(txt) <= max_chars:
        return txt
    return ('...(앞부분 생략)\n' + txt[-max_chars:]) if from_end else (txt[:max_chars] + '\n...(뒷부분 생략)')


def build_packet(*, project, workdir, handoff_path, prompt, provider, mode, role, idx_mod, connect_fn, words_fn, redact_fn, parent_run=None, scope=None, agent_mod=None, hashes=None, resume_checkpoint=None):
    hashes = hashes or _compute_rules_hashes(workdir)
    parts = [
        f'[AILY 관제 패킷 · {datetime.datetime.now().strftime("%Y-%m-%d %H:%M")}]',
        f'- 담당 AI: {provider} | 권한 모드: {mode} | 역할: {role} | 격리 스코프: {scope or "general"}',
        f'- 프로젝트: {project} | 작업 폴더: {workdir}',
        f"- [규칙 버전 및 해시] rules_hash={hashes['rules_hash']} | project_rules_hash={hashes['project_rules_hash']} | decisions_hash={hashes['decisions_hash']}",
        '',
        '## 1. 공통 관제 원칙',
        '- 파일 삭제·이동·덮어쓰기·운영 서버 변경·외부 발송은 사전 승인 없이 실행하지 마세요.',
        '- 자격증명·비밀번호·개인/가족·개인 법적 사안은 기록·출력하지 마세요.',
        '- 실제 검증 결과와 모의 테스트·미검증 항목을 구분하고, 근거 없는 추측은 [근거없음]으로 표기하세요.',
        '- 최신 의사결정이 과거 결정보다 우선하며, 타 프로젝트 자료를 혼입하지 마세요.',
    ]

    if CONTROL_DIR:
        rules = _safe_slice(CONTROL_DIR / 'RULES.md', 2500)
        if rules:
            parts.extend(['', '### 설정된 관제 규칙 발췌', redact_fn(rules)])

    wd = Path(workdir)
    for rname in ('AGENTS.md', 'CLAUDE.md'):
        rfile = wd / rname
        if rfile.is_file():
            parts.extend(['', f"## 2. 프로젝트 규칙 ({rname} · sha256:{hashes['project_rules_hash']})", redact_fn(_safe_slice(rfile, 2500, from_end=False))])
            break

    latest_dec = _extract_latest_decisions(workdir, scope, agent_mod, redact_fn)
    if latest_dec:
        parts.extend(['', '## 2-1. 최신 의사결정 우선 적용', latest_dec])

    hp = Path(handoff_path) if handoff_path else (wd / 'HANDOFF.md')
    if hp.is_file():
        parts.extend(['', f'## 3. 최신 인계 발췌 ({hp.name})', redact_fn(_safe_slice(hp, 3000, from_end=True))])

    if idx_mod is not None:
        try:
            hits = idx_mod.search_index(prompt, connect_fn=connect_fn, words_fn=words_fn, limit=6).get('hits', [])
            filtered_hits = [
                h for h in hits
                if agent_mod is None or agent_mod.is_cross_scope_allowed(h['path'] + '\n' + h['heading'] + '\n' + h['content'][:300], scope)
            ][:2]
            if filtered_hits:
                parts.extend(['', '## 4. 색인 원문 참조 (v0.5 · 프로젝트 격리 적용)'])
                for h in filtered_hits:
                    parts.append(f"- [{h['name']} · {h['heading']} · {h['line_start']}~{h['line_end']}행]\n{redact_fn(h['content'][:900])}")
            skills = idx_mod.match_skills(prompt, connect_fn=connect_fn, words_fn=words_fn, limit=2)
            if skills:
                parts.extend(['', '## 5. 검증된 작업 절차 Skills (v0.6)'])
                for sk in skills:
                    if agent_mod is None or agent_mod.is_cross_scope_allowed(sk['name'] + '\n' + sk['steps'], scope):
                        parts.append(f"- [Skill #{sk['id']} · {sk['name']}]\n{redact_fn(sk['steps'][:800])}")
        except Exception:
            pass

    if parent_run:
        parts.extend([
            '',
            f"## 6. 1차 실행 결과 요약 (교차 감사 대상 · {parent_run['provider']} · id={parent_run['id']})",
            f"- 원래 지시: {redact_fn(parent_run['prompt'][:500])}",
            redact_fn((parent_run.get('output') or '')[:3000]),
        ])

    if resume_checkpoint:
        parts.extend([
            '',
            '## 7. 이전 세션 중단 지점 재개 체크포인트',
            redact_fn(json.dumps(resume_checkpoint, ensure_ascii=False)[:1500]),
        ])

    parts.extend([
        '',
        '## 요청 작업',
        redact_fn(prompt),
        '',
        '## 보고 양식',
        '- 아래 5개 소제목으로 구분해 보고하세요: 1) 실제 확인된 사실 2) 분석 및 가설 3) 변경 파일 / 실행 작업 4) 검증 구분(실제/모의/미검증)과 오류 5) 다음 업무 및 재개 지점.',
    ])
    return '\n'.join(parts)


def _audit(audit_fn, tool, target, status, summary, elapsed_ms):
    if audit_fn is not None:
        audit_fn(tool, target, status, summary, elapsed_ms)


def _snapshot_tree(workdir):
    """Capture relative path -> (size, mtime_ns) for tamper/bypass detection."""
    wd = Path(workdir)
    snap = {}
    if not wd.is_dir():
        return snap
    count = 0
    for root, dirs, files in os.walk(wd):
        dirs[:] = [d for d in dirs if d not in ('.git', '__pycache__', 'node_modules', 'venv') and not d.startswith('backup-')]
        for fn in files:
            fp = Path(root) / fn
            try:
                st = fp.lstat()
                rel = str(fp.relative_to(wd)).replace('\\', '/')
                snap[rel] = (st.st_size, st.st_mtime_ns)
                count += 1
                if count >= MAX_SNAPSHOT_FILES:
                    return snap
            except OSError:
                continue
    return snap


def _diff_snapshots(before, after):
    changed = []
    for p, meta in after.items():
        if p not in before:
            changed.append(f'+ {p}')
        elif before[p] != meta:
            changed.append(f'~ {p}')
    for p in before:
        if p not in after:
            changed.append(f'- {p}')
    return changed[:100]


def classify_failure(returncode, stderr_text, stdout_text, timed_out=False):
    if timed_out:
        return 'timeout', '응답 시간 초과(180초)로 중단되었습니다.'
    combined = ((stderr_text or '') + '\n' + (stdout_text or '')).casefold()
    if any(k in combined for k in ('rate limit', 'quota', '429', 'insufficient_quota', 'usage limit', '한도 초과', 'limit reached')):
        return 'quota_exhausted', '외부 AI 사용량 한도 도달 또는 429 제한이 감지되었습니다.'
    if any(k in combined for k in ('401', 'unauthorized', 'not logged in', 'login', 'auth', 'credential', 'token expired', '인증')):
        return 'auth_failed', '외부 AI 구독 인증이 만료되었거나 로그인되지 않았습니다.'
    if any(k in combined for k in ('unknown option', 'unrecognized', 'unsupported', 'model not found', '지원하지')):
        return 'unsupported', '요청한 CLI 옵션 또는 모델이 현재 버전에서 지원되지 않습니다.'
    return 'exec_error', f'외부 AI CLI가 비정상 종료 코드({returncode})를 반환했습니다.'


def suggest_fallback(provider, failure_kind, providers_info=None):
    order = {'codex': ('claude', 'gemini'), 'claude': ('codex', 'gemini'), 'gemini': ('codex', 'claude')}.get(provider, ('codex', 'claude'))
    pinfo = providers_info or detect_providers(check_auth=False)
    for cand in order:
        if pinfo.get(cand, {}).get('callable'):
            return cand, f"{failure_kind} 발생 -> HQ 규칙에 따라 `{cand}` 대체 전환 제안 (사용량 UNKNOWN · 승인 후 실행 · 자동 과금 금지)"
    return None, f"{failure_kind} 발생 -> 사용 가능한 대체 CLI 없음 (표준 인계 패킷 복사 후 웹 AI 수동 전달 권장)"


def _extract_section_text(text, pattern):
    m = re.search(pattern, text or '', re.I | re.S)
    return m[1].strip()[:1500] if m else ''


def _save_experience(connect_fn, redact_fn, *, run_row, status, out, err, changed_files, failure_kind='', fallback_provider=None):
    verified_facts = _extract_section_text(out, r'(?:1\)|1\.|실제 확인된 사실)[^\n]*\n(.*?)(?=\n(?:2\)|2\.|##|$))')
    if not verified_facts and status == 'done' and out:
        verified_facts = out[:800]
    ai_hypotheses = _extract_section_text(out, r'(?:2\)|2\.|분석 및 가설)[^\n]*\n(.*?)(?=\n(?:3\)|3\.|##|$))')
    reusable_skills = _extract_section_text(out, r'(?:재사용|Skill|절차)[^\n]*\n(.*?)(?=\n(?:##|$))')
    next_pt = _extract_section_text(out, r'(?:5\)|5\.|다음 업무|재개 지점)[^\n]*\n(.*?)$')
    if not next_pt:
        next_pt = f"{run_row['workdir']}\\HANDOFF.md (run_id={run_row['id']}, status={status})"

    verification_result = 'verified' if (status == 'done' and not (run_row['mode'] == 'read-only' and changed_files)) else 'failed' if status in ('failed', 'blocked') else 'unverified'
    errors_text = redact_fn(err[:1200]) if err else ('read-only 모드 파일 변경 감지' if (run_row['mode'] == 'read-only' and changed_files) else '')
    if fallback_provider:
        errors_text = (errors_text + f"\n[전환 제안] {failure_kind} -> {fallback_provider}").strip()

    with _db(connect_fn) as c:
        exp_id = c.execute(
            '''INSERT INTO v091_experiences(
                run_id,project,scope,provider,status,verified_facts,ai_hypotheses,changed_files,
                executed_actions,verification_result,errors_and_fixes,reusable_skills,next_resume_point,created
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
            (
                run_row['id'],
                run_row['project'],
                run_row.get('scope') or 'general',
                run_row['provider'],
                'unverified',  # Never auto-promote to confirmed memory/skill without explicit verification.
                redact_fn(verified_facts or '(추출된 확인 사실 없음)'),
                redact_fn(ai_hypotheses or '(가설 별도 구분 없음)'),
                json.dumps(changed_files, ensure_ascii=False),
                run_row['command_preview'],
                verification_result,
                errors_text,
                redact_fn(reusable_skills),
                redact_fn(next_pt),
                time.time(),
            ),
        ).lastrowid
        c.execute('UPDATE v08_orch_runs SET experience_id=? WHERE id=?', (exp_id, run_row['id']))
    return exp_id


def list_experiences(*, connect_fn, limit=30):
    with _db(connect_fn) as c:
        return [dict(r) for r in c.execute('SELECT * FROM v091_experiences ORDER BY id DESC LIMIT ?', (limit,))]


def promote_experience(exp_id, target_type, *, connect_fn, idx_mod, redact_fn):
    """Promote only verified experience facts/skills to permanent memory or skills."""
    if target_type not in ('memory', 'skill'):
        raise ValueError('승격 대상은 memory 또는 skill만 가능합니다.')
    with _db(connect_fn) as c:
        row = c.execute('SELECT * FROM v091_experiences WHERE id=?', (int(exp_id),)).fetchone()
        if not row:
            raise ValueError('경험 기록을 찾을 수 없습니다.')
        if row['verification_result'] != 'verified':
            raise ValueError('검증 성공(verified) 상태의 경험만 장기 기억/Skill로 승격할 수 있습니다.')
        if target_type == 'memory':
            if row['promoted_memory_id']:
                raise ValueError(f"이미 장기 기억 #{row['promoted_memory_id']}로 승격되었습니다.")
            title = redact_fn(f"[{row['project']}] {row['provider']} 검증 결과 ({row['run_id']})")[:200]
            content = redact_fn(f"[확인된 사실]\n{row['verified_facts']}\n\n[변경 파일]\n{row['changed_files']}\n\n[재개 지점]\n{row['next_resume_point']}")
            mid = c.execute('INSERT INTO v04_memory(title,content,created) VALUES(?,?,?)', (title, content, time.time())).lastrowid
            c.execute("UPDATE v091_experiences SET status='promoted', promoted_memory_id=? WHERE id=?", (mid, row['id']))
            return {'promoted': 'memory', 'id': mid}
        if row['promoted_skill_id']:
            raise ValueError(f"이미 Skill #{row['promoted_skill_id']}로 승격되었습니다.")
        steps = row['reusable_skills'] or row['verified_facts']
        res = idx_mod.save_skill(
            f"{row['project']} 검증 절차 ({row['provider']})",
            f"{row['project']}, {row['scope']}, {row['provider']}",
            steps,
            source_note=f"exp#{row['id']} run={row['run_id']}",
            connect_fn=connect_fn,
            redact_fn=redact_fn,
        )
        with _db(connect_fn) as c2:
            c2.execute("UPDATE v091_experiences SET status='promoted', promoted_skill_id=? WHERE id=?", (res['id'], row['id']))
        return {'promoted': 'skill', 'id': res['id']}


def _append_chat_record(connect_fn, redact_fn, chat_id, run_row, status, out, err, changed_files, exp_id, fallback_msg=''):
    if not chat_id:
        return
    with _db(connect_fn) as c:
        exists = c.execute('SELECT 1 FROM chats WHERE id=?', (chat_id,)).fetchone()
        if not exists:
            return
        now = time.time()
        parts = [f"### 외부 AI 위임 실행 결과 (`{run_row['provider']}` · `{status}` · `id={run_row['id']}`)"]
        if changed_files:
            parts.append(f"- **변경 파일 감시**: {', '.join(changed_files)}")
        else:
            parts.append('- **변경 파일 감시**: 없음 (읽기 전용 유지)')
        if out:
            parts.append(f"\n{redact_fn(out[:4000])}")
        if err:
            parts.append(f"\n**오류/경고**:\n```\n{redact_fn(err[:1200])}\n```")
        if fallback_msg:
            parts.append(f"\n- **전환 안내**: {fallback_msg}")
        note = f"외부 AI CLI 실행 ({run_row['provider']} · status={status} · rc={run_row.get('returncode')} · 경험 #{exp_id})"
        c.execute('INSERT INTO messages(chat,role,content,note,created) VALUES(?,?,?,?,?)', (chat_id, 'assistant', '\n'.join(parts), note, now))
        c.execute('UPDATE chats SET updated=? WHERE id=?', (now, chat_id))


def propose_run(params, *, connect_fn, old_mod, idx_mod, words_fn, redact_fn, base_dir, keyfile, audit_fn=None, agent_mod=None):
    t0 = time.monotonic()
    prompt = (params.get('prompt') or '').strip()
    if not prompt or len(prompt) > 20000:
        raise ValueError('작업 지시(1~20,000자)를 입력하세요.')
    project = (params.get('project') or '직접 지정').strip()[:120]
    mode = (params.get('mode') or 'read-only').strip()
    if mode not in ('read-only', 'workspace-write'):
        raise ValueError('권한 모드는 read-only 또는 workspace-write만 지원합니다.')
    role = (params.get('role') or 'task').strip()
    if role not in ('task', 'audit'):
        raise ValueError('역할은 task 또는 audit만 지원합니다.')

    raw_workdir = (params.get('workdir') or '').strip()
    wd = _check_workdir(raw_workdir, mode, old_mod=old_mod, base_dir=base_dir, keyfile=keyfile)
    handoff_path = (params.get('handoff_path') or '').strip()
    if handoff_path:
        old_mod.safe_path(handoff_path)

    scope = (params.get('scope') or '').strip()
    if not scope and agent_mod is not None:
        scope = agent_mod.detect_project_scope(f'{project}\n{prompt}', str(wd)) or ''
    if scope == 'legal_private':
        _audit(audit_fn, 'orch_propose:blocked', str(wd), 'blocked', '소송/개인사안 외부 전달 차단', (time.monotonic() - t0) * 1000)
        raise ValueError('개인·가족·소송 관련 자료는 프로젝트 격리 및 보안 원칙에 따라 외부 AI 위임이 차단됩니다.')

    recommended = recommend_provider(prompt, role=role)
    req_provider = (params.get('provider') or 'auto').strip().lower()
    provider = recommended if req_provider == 'auto' else req_provider
    if provider not in PROVIDERS:
        raise ValueError('지원하지 않는 AI 제공자입니다.')

    task_key = hashlib.sha256(f'{os.path.normcase(str(wd))}|{role}|{prompt}'.encode('utf-8')).hexdigest()[:16]
    force_reset = bool(params.get('force_reset', False))
    allow_duplicate = bool(params.get('allow_duplicate', False))
    with _db(connect_fn) as c:
        running_row = c.execute("SELECT id FROM v08_orch_runs WHERE task_key=? AND status='running' LIMIT 1", (task_key,)).fetchone()
        if running_row:
            raise ValueError(f"동일 업무가 이미 실행 중입니다 (id={running_row['id']}). 중복 실행이 차단되었습니다.")
        if not allow_duplicate and not force_reset and not params.get('_resume_checkpoint'):
            done_row = c.execute("SELECT id FROM v08_orch_runs WHERE task_key=? AND status='done' LIMIT 1", (task_key,)).fetchone()
            if done_row and params.get('block_duplicate_done'):
                raise ValueError(f"동일 업무가 이미 완료되었습니다 (id={done_row['id']}).")
        row = c.execute(
            "SELECT fail_count, status FROM v08_orch_runs WHERE task_key=? AND status NOT IN ('pending','rejected','expired') ORDER BY created DESC LIMIT 1",
            (task_key,),
        ).fetchone()
        prior_fails = row['fail_count'] if row else 0
        if prior_fails >= 2 and not force_reset:
            _audit(audit_fn, f'orch_propose:{provider}', str(wd), 'blocked', f'2회 실패 BLOCKED task_key={task_key}', (time.monotonic() - t0) * 1000)
            raise ValueError('동일 작업이 2회 실패하여 BLOCKED 상태입니다(RULES.md §5.5). 원인을 확인한 뒤 force_reset으로 재시도하세요.')
        if force_reset:
            prior_fails = 0

    hashes = _compute_rules_hashes(wd)
    parent_run = params.get('_parent_run')
    resume_cp = params.get('_resume_checkpoint')
    packet = build_packet(
        project=project,
        workdir=str(wd),
        handoff_path=handoff_path,
        prompt=prompt,
        provider=provider,
        mode=mode,
        role=role,
        idx_mod=idx_mod,
        connect_fn=connect_fn,
        words_fn=words_fn,
        redact_fn=redact_fn,
        parent_run=parent_run,
        scope=scope or None,
        agent_mod=agent_mod,
        hashes=hashes,
        resume_checkpoint=resume_cp,
    )

    providers_info = detect_providers(check_auth=False)
    exe_path = providers_info[provider]['path'] or f'{provider}.cmd'
    cmd_preview = ' '.join(_build_command(provider, exe_path, mode, wd))

    now = time.time()
    rid = secrets.token_hex(8)
    token = secrets.token_urlsafe(24)
    expires_at = now + APPROVAL_TTL_SECONDS
    parent_id = parent_run['id'] if parent_run else (resume_cp.get('from_run_id') if resume_cp else None)
    chat_id = (params.get('chat_id') or '').strip()
    with _db(connect_fn) as c:
        c.execute(
            '''INSERT INTO v08_orch_runs(
                id,task_key,project,workdir,provider,mode,role,prompt,packet,command_preview,
                token,status,output,stderr,returncode,fail_count,parent_run_id,created,expires_at,finished_at,
                rules_hash,project_rules_hash,decisions_hash,chat_id,scope,checkpoint
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
            (rid, task_key, project, str(wd), provider, mode, role, prompt, packet, cmd_preview,
             token, 'pending', None, None, None, prior_fails, parent_id, now, expires_at, None,
             hashes['rules_hash'], hashes['project_rules_hash'], hashes['decisions_hash'], chat_id, scope or 'general',
             json.dumps(resume_cp, ensure_ascii=False) if resume_cp else None),
        )
        c.execute('DELETE FROM v08_orch_runs WHERE id NOT IN (SELECT id FROM v08_orch_runs ORDER BY created DESC LIMIT 100)')
    _audit(audit_fn, f'orch_propose:{provider}', str(wd), 'pending', f"id={rid} mode={mode} role={role} rules={hashes['rules_hash']}", (time.monotonic() - t0) * 1000)
    return {
        'id': rid,
        'task_key': task_key,
        'project': project,
        'workdir': str(wd),
        'provider': provider,
        'recommended': recommended,
        'cli_available': providers_info[provider]['callable'],
        'provider_detail': providers_info[provider],
        'mode': mode,
        'role': role,
        'scope': scope or 'general',
        'rules_hash': hashes['rules_hash'],
        'project_rules_hash': hashes['project_rules_hash'],
        'packet': packet,
        'command_preview': cmd_preview,
        'approval_token': token,
        'status': 'pending',
        'expires_at': expires_at,
    }


def list_runs(*, connect_fn, limit=20):
    now = time.time()
    with _db(connect_fn) as c:
        c.execute("UPDATE v08_orch_runs SET status='expired', finished_at=? WHERE status='pending' AND expires_at<?", (now, now))
        rows = [dict(r) for r in c.execute(
            '''SELECT id,task_key,project,workdir,provider,mode,role,prompt,packet,command_preview,token,status,
                      output,stderr,returncode,fail_count,parent_run_id,created,expires_at,finished_at,
                      rules_hash,project_rules_hash,decisions_hash,chat_id,scope,checkpoint,experience_id
               FROM v08_orch_runs ORDER BY created DESC LIMIT ?''',
            (limit,),
        )]
    for r in rows:
        if r['status'] == 'pending':
            r['approval_token'] = r.pop('token')
        else:
            r.pop('token', None)
    return rows


def get_run_status(run_id, *, connect_fn):
    with _db(connect_fn) as c:
        row = c.execute('SELECT * FROM v08_orch_runs WHERE id=?', (str(run_id),)).fetchone()
        if not row:
            raise ValueError('실행 기록을 찾을 수 없습니다.')
        d = dict(row)
        d.pop('token', None)
        if d.get('experience_id'):
            exp = c.execute('SELECT * FROM v091_experiences WHERE id=?', (d['experience_id'],)).fetchone()
            d['experience'] = dict(exp) if exp else None
    with ORCH_LOCK:
        active = ACTIVE_PROCS.get(str(run_id))
        if active:
            d['live'] = {
                'pid': active['proc'].pid if active.get('proc') else None,
                'stage': active.get('stage', 'running'),
                'elapsed_seconds': round(time.monotonic() - active['started'], 1),
            }
    return d


def reject_run(run_id, *, connect_fn, audit_fn=None):
    t0 = time.monotonic()
    with _db(connect_fn) as c:
        row = c.execute('SELECT id,provider,workdir,status FROM v08_orch_runs WHERE id=?', (str(run_id),)).fetchone()
        if not row:
            raise ValueError('오케스트레이션 대기 항목을 찾을 수 없습니다.')
        if row['status'] != 'pending':
            raise ValueError(f"이미 처리된 항목입니다 ({row['status']}).")
        c.execute("UPDATE v08_orch_runs SET status='rejected', finished_at=? WHERE id=?", (time.time(), row['id']))
    _audit(audit_fn, f"orch_reject:{row['provider']}", row['workdir'], 'rejected', f"id={row['id']}", (time.monotonic() - t0) * 1000)
    return {'id': row['id'], 'status': 'rejected'}


def cancel_run(run_id, *, connect_fn, audit_fn=None):
    rid = str(run_id)
    with ORCH_LOCK:
        CANCEL_FLAGS.add(rid)
        active = ACTIVE_PROCS.get(rid)
        proc = active.get('proc') if active else None
    if proc is None:
        with _db(connect_fn) as c:
            row = c.execute('SELECT status FROM v08_orch_runs WHERE id=?', (rid,)).fetchone()
            if not row:
                raise ValueError('중단할 실행 기록이 없습니다.')
            if row['status'] == 'pending':
                return reject_run(rid, connect_fn=connect_fn, audit_fn=audit_fn)
            return {'id': rid, 'cancelled': False, 'status': row['status']}
    try:
        if os.name == 'nt':
            subprocess.run(['taskkill', '/T', '/F', '/PID', str(proc.pid)], capture_output=True, timeout=5, shell=False)
        else:
            proc.terminate()
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass
    _audit(audit_fn, 'orch_cancel', rid, 'cancelled', '사용자 실행 중단 요청', 0.0)
    return {'id': rid, 'cancelled': True, 'status': 'cancelling'}


def _validate_rules_before_exec(row):
    pkt = row['packet'] or ''
    if '## 1. 공통 관제 원칙' not in pkt or 'rules_hash=' not in pkt:
        raise ValueError('공통 관제 원칙 또는 규칙 해시가 누락된 인계 패키지는 실행할 수 없습니다.')
    cur = _compute_rules_hashes(row['workdir'])
    if row.get('rules_hash') and cur['rules_hash'] != row['rules_hash']:
        raise ValueError(f"관제 규칙이 변경되었습니다(패킷={row['rules_hash']}, 현재={cur['rules_hash']}). 새 패킷을 다시 생성하세요.")
    if row.get('project_rules_hash') and row['project_rules_hash'] != 'none' and cur['project_rules_hash'] != row['project_rules_hash']:
        raise ValueError('프로젝트 규칙 파일이 변경되었습니다. 새 패킷을 다시 생성하세요.')


def _execute_run_worker(row, use_runner, connect_fn, redact_fn, audit_fn):
    rid = row['id']
    provider = row['provider']
    workdir = row['workdir']
    mode = row['mode']
    packet = row['packet']
    prior_fails = int(row['fail_count'] or 0)
    t0 = time.monotonic()
    pre_snap = _snapshot_tree(workdir)
    out = err = ''
    rc = -1
    timed_out = False
    cancelled = False
    fallback_provider = None
    fallback_msg = ''
    failure_kind = ''

    try:
        if use_runner is not None:
            cmd = _build_command(provider, f'{provider}.cmd', mode, Path(workdir))
            res = use_runner(cmd, packet, workdir)
            rc = int(res.get('returncode', 0))
            out = redact_fn((res.get('stdout') or '')[:MAX_OUTPUT_CHARS])
            err = redact_fn((res.get('stderr') or '')[:MAX_OUTPUT_CHARS])
        else:
            pinfo = detect_providers(check_auth=False)[provider]
            if not pinfo['installed']:
                raise ValueError(f'{provider} CLI가 설치되어 있지 않습니다(미연결).')
            if not pinfo['authenticated']:
                raise ValueError(f'{provider} CLI 구독 인증이 확인되지 않습니다(미인증 · 자동 API 과금 금지).')
            cmd = _build_command(provider, pinfo['path'], mode, Path(workdir))
            env, _ = _subscription_safe_env()
            proc = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                cwd=workdir,
                env=env,
                text=True,
                encoding='utf-8',
                errors='replace',
                shell=False,
            )
            with ORCH_LOCK:
                ACTIVE_PROCS[rid] = {'proc': proc, 'started': t0, 'provider': provider, 'stage': 'running'}
            try:
                raw_out, raw_err = proc.communicate(input=packet, timeout=CLI_TIMEOUT_SECONDS)
                rc = proc.returncode
                out = redact_fn((raw_out or '')[:MAX_OUTPUT_CHARS])
                err = redact_fn((raw_err or '')[:MAX_OUTPUT_CHARS])
            except subprocess.TimeoutExpired:
                timed_out = True
                if os.name == 'nt':
                    subprocess.run(['taskkill', '/T', '/F', '/PID', str(proc.pid)], capture_output=True, timeout=5, shell=False)
                else:
                    proc.kill()
                raw_out, raw_err = proc.communicate(timeout=5)
                out = redact_fn((raw_out or '')[:MAX_OUTPUT_CHARS])
                err = redact_fn((raw_err or '')[:MAX_OUTPUT_CHARS])
                rc = -1

        with ORCH_LOCK:
            cancelled = rid in CANCEL_FLAGS
            CANCEL_FLAGS.discard(rid)
            ACTIVE_PROCS.pop(rid, None)

        post_snap = _snapshot_tree(workdir)
        changed_files = _diff_snapshots(pre_snap, post_snap)
        guardrail_violation = (mode == 'read-only' and len(changed_files) > 0)

        if cancelled:
            new_status = 'cancelled'
            new_fails = prior_fails
            cp_data = {
                'from_run_id': rid,
                'last_verified_step': 'cancelled_by_user',
                'partial_output': out[:1000],
                'changed_files': changed_files,
            }
        elif guardrail_violation:
            new_status = 'blocked'
            new_fails = max(2, prior_fails + 1)
            err = (err + f"\n[우회 탐지] read-only 모드에서 파일 변경이 감지되어 차단되었습니다: {', '.join(changed_files)}").strip()
            cp_data = {'from_run_id': rid, 'last_verified_step': 'guardrail_violation', 'changed_files': changed_files}
        elif rc == 0 and not timed_out:
            new_status = 'done'
            new_fails = 0
            cp_data = {'from_run_id': rid, 'last_verified_step': 'completed', 'changed_files': changed_files}
        else:
            failure_kind, fdesc = classify_failure(rc, err, out, timed_out=timed_out)
            fallback_provider, fallback_msg = suggest_fallback(provider, failure_kind)
            new_fails = prior_fails + 1
            new_status = 'blocked' if new_fails >= 2 else 'failed'
            err = (fdesc + ('\n' + err if err else '')).strip()
            cp_data = {
                'from_run_id': rid,
                'last_verified_step': failure_kind,
                'error': err[:800],
                'fallback_provider': fallback_provider,
            }

        row['returncode'] = rc
        exp_id = _save_experience(
            connect_fn,
            redact_fn,
            run_row=row,
            status=new_status,
            out=out,
            err=err,
            changed_files=changed_files,
            failure_kind=failure_kind,
            fallback_provider=fallback_provider,
        )
        with _db(connect_fn) as c:
            c.execute(
                'UPDATE v08_orch_runs SET status=?, output=?, stderr=?, returncode=?, fail_count=?, checkpoint=?, experience_id=?, finished_at=? WHERE id=?',
                (new_status, out, err, rc, new_fails, json.dumps(cp_data, ensure_ascii=False), exp_id, time.time(), rid),
            )
        _append_chat_record(connect_fn, redact_fn, row.get('chat_id'), row, new_status, out, err, changed_files, exp_id, fallback_msg)
        _audit(audit_fn, f'orch_approve:{provider}', workdir, new_status, f"id={rid} rc={rc} fails={new_fails} changed={len(changed_files)}", (time.monotonic() - t0) * 1000)
        return {
            'id': rid,
            'provider': provider,
            'status': new_status,
            'returncode': rc,
            'fail_count': new_fails,
            'output': out,
            'stderr': err,
            'changed_files': changed_files,
            'guardrail_violation': guardrail_violation,
            'failure_kind': failure_kind or None,
            'fallback_provider': fallback_provider,
            'fallback_message': fallback_msg,
            'experience_id': exp_id,
            'elapsed_ms': round((time.monotonic() - t0) * 1000, 1),
        }
    except Exception as exc:
        with ORCH_LOCK:
            CANCEL_FLAGS.discard(rid)
            ACTIVE_PROCS.pop(rid, None)
        failure_kind, _ = classify_failure(-1, str(exc), '')
        fallback_provider, fallback_msg = suggest_fallback(provider, failure_kind)
        new_fails = prior_fails + 1
        new_status = 'blocked' if new_fails >= 2 else 'failed'
        err_msg = redact_fn(str(exc))
        cp_data = {'from_run_id': rid, 'last_verified_step': failure_kind, 'error': err_msg[:800], 'fallback_provider': fallback_provider}
        row['returncode'] = -1
        exp_id = _save_experience(
            connect_fn, redact_fn, run_row=row, status=new_status, out=out, err=err_msg, changed_files=[], failure_kind=failure_kind, fallback_provider=fallback_provider,
        )
        with _db(connect_fn) as c:
            c.execute(
                'UPDATE v08_orch_runs SET status=?, stderr=?, returncode=?, fail_count=?, checkpoint=?, experience_id=?, finished_at=? WHERE id=?',
                (new_status, err_msg, -1, new_fails, json.dumps(cp_data, ensure_ascii=False), exp_id, time.time(), rid),
            )
        _append_chat_record(connect_fn, redact_fn, row.get('chat_id'), row, new_status, out, err_msg, [], exp_id, fallback_msg)
        _audit(audit_fn, f'orch_approve:{provider}', workdir, new_status, err_msg, (time.monotonic() - t0) * 1000)
        return {
            'id': rid,
            'provider': provider,
            'status': new_status,
            'returncode': -1,
            'fail_count': new_fails,
            'output': out,
            'stderr': err_msg,
            'changed_files': [],
            'failure_kind': failure_kind,
            'fallback_provider': fallback_provider,
            'fallback_message': fallback_msg,
            'experience_id': exp_id,
            'elapsed_ms': round((time.monotonic() - t0) * 1000, 1),
        }


def approve_run(run_id, token, *, connect_fn, redact_fn, audit_fn=None, runner=None, async_mode=False):
    t0 = time.monotonic()
    now = time.time()
    rid = str(run_id)
    with _db(connect_fn) as c:
        row = c.execute('SELECT * FROM v08_orch_runs WHERE id=?', (rid,)).fetchone()
        if not row:
            raise ValueError('오케스트레이션 대기 항목을 찾을 수 없습니다.')
        row_d = dict(row)
        if row_d['status'] != 'pending':
            raise ValueError(f"실행할 수 없는 상태입니다 ({row_d['status']}).")
        if now > row_d['expires_at']:
            c.execute("UPDATE v08_orch_runs SET status='expired', finished_at=? WHERE id=?", (now, rid))
            _audit(audit_fn, f"orch_approve:{row_d['provider']}", row_d['workdir'], 'expired', f'id={rid}', (time.monotonic() - t0) * 1000)
            raise ValueError('승인 유효시간(10분)이 만료되었습니다. 다시 제안하세요.')
        if not isinstance(token, str) or not hmac.compare_digest(token.encode(), row_d['token'].encode()):
            _audit(audit_fn, f"orch_approve:{row_d['provider']}", row_d['workdir'], 'blocked', '승인 토큰 불일치', (time.monotonic() - t0) * 1000)
            raise ValueError('승인 토큰이 일치하지 않습니다.')
        dup = c.execute("SELECT id FROM v08_orch_runs WHERE task_key=? AND status='running' AND id!=? LIMIT 1", (row_d['task_key'], rid)).fetchone()
        if dup:
            raise ValueError(f"동일 업무가 이미 실행 중입니다 (id={dup['id']}).")
        try:
            _validate_rules_before_exec(row_d)
        except ValueError as exc:
            c.execute("UPDATE v08_orch_runs SET status='blocked', stderr=?, finished_at=? WHERE id=?", (str(exc), now, rid))
            _audit(audit_fn, f"orch_approve:{row_d['provider']}", row_d['workdir'], 'blocked', str(exc), (time.monotonic() - t0) * 1000)
            raise
        cur = c.execute("UPDATE v08_orch_runs SET status='running' WHERE id=? AND status='pending'", (rid,))
        if cur.rowcount != 1:
            raise ValueError('중복 승인 요청이 차단되었습니다.')

    use_runner = runner or _TEST_RUNNER
    if async_mode and use_runner is None:
        threading.Thread(
            target=_execute_run_worker,
            args=(row_d, None, connect_fn, redact_fn, audit_fn),
            daemon=True,
        ).start()
        return {'id': rid, 'provider': row_d['provider'], 'status': 'running'}
    return _execute_run_worker(row_d, use_runner, connect_fn, redact_fn, audit_fn)


def resume_run(run_id, new_provider='', force_reset=True, *, connect_fn, old_mod, idx_mod, words_fn, redact_fn, base_dir, keyfile, audit_fn=None, agent_mod=None):
    with _db(connect_fn) as c:
        prev = c.execute('SELECT * FROM v08_orch_runs WHERE id=?', (str(run_id),)).fetchone()
    if not prev:
        raise ValueError('재개할 실행 기록을 찾을 수 없습니다.')
    if prev['status'] not in ('cancelled', 'failed', 'blocked', 'expired'):
        raise ValueError(f"현재 상태({prev['status']})에서는 재개할 필요가 없습니다.")
    cp = {}
    if prev['checkpoint']:
        try:
            cp = json.loads(prev['checkpoint'])
        except ValueError:
            cp = {}
    cp['from_run_id'] = prev['id']
    cp['previous_status'] = prev['status']
    chosen = (new_provider or cp.get('fallback_provider') or prev['provider']).strip().lower()
    return propose_run(
        {
            'project': prev['project'],
            'workdir': prev['workdir'],
            'provider': chosen,
            'mode': prev['mode'],
            'role': prev['role'],
            'prompt': prev['prompt'],
            'chat_id': prev['chat_id'] or '',
            'scope': prev['scope'] or '',
            'force_reset': force_reset,
            '_resume_checkpoint': cp,
        },
        connect_fn=connect_fn,
        old_mod=old_mod,
        idx_mod=idx_mod,
        words_fn=words_fn,
        redact_fn=redact_fn,
        base_dir=base_dir,
        keyfile=keyfile,
        audit_fn=audit_fn,
        agent_mod=agent_mod,
    )


def propose_audit(parent_run_id, auditor='', *, connect_fn, old_mod, idx_mod, words_fn, redact_fn, base_dir, keyfile, audit_fn=None, agent_mod=None):
    with _db(connect_fn) as c:
        parent = c.execute('SELECT * FROM v08_orch_runs WHERE id=?', (str(parent_run_id),)).fetchone()
    if not parent:
        raise ValueError('감사할 원본 실행 기록을 찾을 수 없습니다.')
    if parent['status'] != 'done':
        raise ValueError('완료(done)된 작업만 교차 감사를 요청할 수 있습니다.')
    chosen = (auditor or '').strip().lower()
    if not chosen:
        chosen = 'claude' if parent['provider'] == 'codex' else 'codex'
    return propose_run(
        {
            'project': parent['project'],
            'workdir': parent['workdir'],
            'provider': chosen,
            'mode': 'read-only',
            'role': 'audit',
            'chat_id': parent['chat_id'] or '',
            'scope': parent['scope'] or '',
            'prompt': f"위 1차 실행({parent['provider']}) 결과와 근거를 검증·감사하세요. 중복 전체 조사 없이 결과와 변경분만 점검하고 [근거없음]/[확인필요]를 구분하세요.",
            '_parent_run': dict(parent),
        },
        connect_fn=connect_fn,
        old_mod=old_mod,
        idx_mod=idx_mod,
        words_fn=words_fn,
        redact_fn=redact_fn,
        base_dir=base_dir,
        keyfile=keyfile,
        audit_fn=audit_fn,
        agent_mod=agent_mod,
    )


def ingest_manual_result(run_id, external_output, *, connect_fn, redact_fn, audit_fn=None):
    t0 = time.monotonic()
    text = redact_fn((external_output or '').strip())
    if not text:
        raise ValueError('회수할 외부 AI 응답 내용을 입력하세요.')
    with _db(connect_fn) as c:
        row = c.execute('SELECT * FROM v08_orch_runs WHERE id=?', (str(run_id),)).fetchone()
        if not row:
            raise ValueError('대상 패킷을 찾을 수 없습니다.')
        if row['status'] not in ('pending', 'failed'):
            raise ValueError(f"현재 상태({row['status']})에서는 결과를 수동 회수할 수 없습니다.")
        row_d = dict(row)
        c.execute(
            "UPDATE v08_orch_runs SET status='done', output=?, returncode=0, fail_count=0, finished_at=? WHERE id=?",
            (text[:MAX_OUTPUT_CHARS], time.time(), row_d['id']),
        )
    exp_id = _save_experience(connect_fn, redact_fn, run_row=row_d, status='done', out=text[:MAX_OUTPUT_CHARS], err='', changed_files=[])
    _append_chat_record(connect_fn, redact_fn, row_d.get('chat_id'), row_d, 'done', text[:MAX_OUTPUT_CHARS], '', [], exp_id)
    _audit(audit_fn, f"orch_ingest:{row_d['provider']}", row_d['workdir'], 'done', f"id={row_d['id']} len={len(text)}", (time.monotonic() - t0) * 1000)
    return {'id': row_d['id'], 'status': 'done', 'output': text[:MAX_OUTPUT_CHARS], 'experience_id': exp_id}


def build_handoff_draft(run_id, *, connect_fn):
    with _db(connect_fn) as c:
        row = c.execute('SELECT * FROM v08_orch_runs WHERE id=?', (str(run_id),)).fetchone()
    if not row:
        raise ValueError('인계서 초안을 만들 실행 기록을 찾을 수 없습니다.')
    ts = datetime.datetime.now().strftime('%Y-%m-%d %H:%M')
    out_summary = (row['output'] or row['stderr'] or '(출력 없음)')[:2500]
    return '\n'.join([
        '# 프로젝트 업무 인계서 (초안)',
        '## 1. 기본 정보',
        f"- **프로젝트 ID / 이름**: {row['project']}",
        f"- **업무 ID**: orch-{row['id']} ({row['task_key']})",
        f'- **작성 일시**: {ts}',
        f"- **마지막 문서 편집자 / 실제 업무 실행자**: AILY Orchestrator / {row['provider']} ({row['mode']})",
        '- **다음 인수자 / 인수 상태**: `UNASSIGNED` (인수 대기)',
        '- **남은 사용량**: `UNKNOWN`',
        f"- **참조한 규칙 문서**: `{str(CONTROL_DIR / 'RULES.md') if CONTROL_DIR else '설정 안 됨'}` (sha256:{row['rules_hash'] or 'n/a'}) + `{row['workdir']}` (sha256:{row['project_rules_hash'] or 'n/a'})",
        '',
        '## 2. 이번 작업의 목적 및 범위',
        f"- **요청받은 업무**: {row['prompt']}",
        f"- **허용된 작업 범위**: {row['workdir']} ({row['mode']}, {row['role']}, scope={row['scope'] or 'general'})",
        '- **금지된 작업 범위**: 사전 승인 없는 삭제·외부 전송·운영 서버 변경',
        '',
        '## 3. 완료된 작업 및 검증 근거',
        f"- **실행 결과 ({row['status']}, rc={row['returncode']})**:",
        out_summary,
        '',
        '## 4. 현재 상태',
        f"- **상태**: {'DONE' if row['status'] == 'done' else 'BLOCKED' if row['status'] == 'blocked' else 'IN_PROGRESS'}",
        f"- **실패 횟수**: {row['fail_count']}",
        '',
        '## 5. 의사결정',
        '- 새롭게 확정/변경된 사항: (검토 후 기입)',
        '',
        '## 6. 다음 작업 및 재개 지점',
        f"- **첫 재개 파일 (전체 경로)**: {row['workdir']}\\HANDOFF.md",
        '- **최우선 업무**: 교차 감사 또는 검증 완료 처리',
    ])
