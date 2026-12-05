# -*- coding: utf-8 -*-
"""AILY v0.7+: Approval-gated local execution engine with hard guardrails, auto-backup, and audit logging."""
from contextlib import contextmanager
import datetime
import difflib
import hashlib
import hmac
import json
import os
import secrets
import shutil
import subprocess
import sys
import time
from pathlib import Path

from aily_config import FORBIDDEN_PREFIXES

APPROVAL_TTL_SECONDS = 600
MAX_WRITE_BYTES = 512 * 1024
MAX_OUTPUT_CHARS = 16000
PYTHON_TIMEOUT_SECONDS = 30
# Hard-blocked paths that are never writable/executable even with approval (production webroot, etc.).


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
        CREATE TABLE IF NOT EXISTS v07_approvals(
            id TEXT PRIMARY KEY,
            action TEXT NOT NULL,
            target TEXT NOT NULL,
            payload TEXT NOT NULL,
            preview TEXT NOT NULL,
            token TEXT NOT NULL,
            status TEXT NOT NULL,
            result TEXT,
            created REAL NOT NULL,
            expires_at REAL NOT NULL,
            decided_at REAL
        )''')


def _check_not_forbidden(path_obj, base_dir, keyfile):
    norm = os.path.normcase(str(path_obj))
    for prefix in FORBIDDEN_PREFIXES:
        if norm == prefix or norm.startswith(prefix + os.sep):
            raise ValueError('운영 서버/금지 경로는 승인 기반 실행 대상에서 제외됩니다.')
    if keyfile is not None and (path_obj == keyfile or keyfile.parent in path_obj.parents):
        raise ValueError('인증 파일 경로는 수정·실행할 수 없습니다.')
    if base_dir is not None and (path_obj == base_dir or base_dir in path_obj.parents):
        raise ValueError('AILY 내부 시스템 경로는 이 도구로 수정·실행할 수 없습니다.')


def _validate_write_path(raw_path, *, old_mod, base_dir, keyfile):
    if not isinstance(raw_path, str) or not raw_path.strip():
        raise ValueError('대상 파일 경로를 입력하세요.')
    p = Path(os.path.abspath(os.path.expanduser(raw_path.strip())))
    parent = old_mod.safe_path(str(p.parent))
    if not parent.is_dir():
        raise ValueError('대상 파일의 상위 폴더가 존재하지 않습니다.')
    if old_mod.blocked(p.name):
        raise ValueError('보호 대상 파일명입니다.')
    if p.suffix.lower() not in old_mod.TEXT_EXTS:
        raise ValueError('허용된 텍스트/코드 확장자만 작성할 수 있습니다.')
    if p.exists():
        if old_mod.reparse(str(p)) or not p.is_file():
            raise ValueError('링크이거나 일반 파일이 아닙니다.')
    _check_not_forbidden(p, base_dir, keyfile)
    return p


def _find_git():
    return shutil.which('git')


def _audit(audit_fn, tool, target, status, summary, elapsed_ms):
    if audit_fn is not None:
        audit_fn(tool, target, status, summary, elapsed_ms)


def propose(action, params, *, connect_fn, old_mod, protect_fn, redact_fn, base_dir, keyfile, audit_fn=None):
    """Validate and register an execution proposal without running anything yet."""
    t0 = time.monotonic()
    action = (action or '').strip()
    target = ''
    try:
        if action == 'write_text_file':
            p = _validate_write_path(params.get('path', ''), old_mod=old_mod, base_dir=base_dir, keyfile=keyfile)
            content = params.get('content', '')
            if not isinstance(content, str):
                raise ValueError('파일 내용은 문자열이어야 합니다.')
            if len(content.encode('utf-8')) > MAX_WRITE_BYTES:
                raise ValueError('파일 쓰기 크기 한도(512KiB)를 초과했습니다.')
            target = str(p)
            existed = p.is_file()
            old_text = p.read_text(encoding='utf-8', errors='replace') if existed else ''
            diff_lines = list(difflib.unified_diff(
                redact_fn(old_text).splitlines(),
                redact_fn(content).splitlines(),
                fromfile=p.name + (' (기존)' if existed else ' (신규)'),
                tofile=p.name + ' (변경안)',
                lineterm='',
                n=2,
            ))[:120]
            preview = '\n'.join([
                f'[승인 대기 · 텍스트 파일 쓰기] {p}',
                f"- 모드: {'기존 파일 수정 (실행 직전 자동 백업)' if existed else '신규 파일 생성'}",
                f'- 크기: {len(content.encode("utf-8"))} bytes',
                '```diff',
                *(diff_lines or ['(변경 내용 없음)']),
                '```',
            ])
            payload = {'path': str(p), 'content': content}

        elif action == 'run_python_script':
            raw_path = params.get('path', '')
            if not isinstance(raw_path, str) or not raw_path.strip():
                raise ValueError('실행할 Python(.py) 파일 경로를 입력하세요.')
            p = protect_fn(raw_path.strip())
            if p.suffix.lower() != '.py' or not p.is_file():
                raise ValueError('존재하는 .py 파일만 실행할 수 있습니다.')
            _check_not_forbidden(p, base_dir, keyfile)
            raw_args = params.get('args', [])
            if isinstance(raw_args, str):
                raw_args = [a for a in raw_args.split() if a]
            if not isinstance(raw_args, list) or len(raw_args) > 16 or any(not isinstance(a, str) or len(a) > 300 for a in raw_args):
                raise ValueError('스크립트 인자 형식이 올바르지 않습니다(최대 16개).')
            target = str(p)
            preview = '\n'.join([
                f'[승인 대기 · Python 스크립트 실행] {p}',
                f'- 실행 명령 (shell=False): python -X utf8 "{p}" ' + ' '.join(raw_args),
                f'- 제한: 타임아웃 {PYTHON_TIMEOUT_SECONDS}초 · 출력 마스킹',
            ])
            payload = {'path': str(p), 'args': raw_args}

        elif action == 'git_local_commit':
            raw_repo = params.get('repo') or params.get('path', '')
            if not isinstance(raw_repo, str) or not raw_repo.strip():
                raise ValueError('로컬 Git 저장소 폴더를 입력하세요.')
            repo = old_mod.safe_path(raw_repo.strip())
            if not repo.is_dir() or not (repo / '.git').exists():
                raise ValueError('유효한 로컬 Git 저장소가 아닙니다.')
            _check_not_forbidden(repo, base_dir, keyfile)
            raw_files = params.get('files', [])
            if isinstance(raw_files, str):
                raw_files = [x.strip() for x in raw_files.replace('\n', ',').split(',') if x.strip()]
            if not isinstance(raw_files, list) or not raw_files or len(raw_files) > 50:
                raise ValueError('커밋할 명시적 파일 경로를 1~50개 입력하세요 (git add -A 금지).')
            clean_files = []
            for rf in raw_files:
                if not isinstance(rf, str) or not rf.strip() or rf.strip().startswith('-') or rf.strip() in ('.', '*'):
                    raise ValueError(f'허용되지 않는 파일 지정입니다: {rf}')
                fp = (repo / rf.strip()).resolve()
                try:
                    rel = fp.relative_to(repo.resolve())
                except ValueError:
                    raise ValueError('저장소 외부 파일은 커밋할 수 없습니다.') from None
                if any(old_mod.blocked(part) for part in rel.parts):
                    raise ValueError('보호 대상 파일은 커밋할 수 없습니다.')
                clean_files.append(str(rel).replace('\\', '/'))
            msg = (params.get('message') or '').strip()
            if not msg or len(msg) > 200:
                raise ValueError('커밋 메시지(1~200자)를 입력하세요.')
            target = str(repo)
            preview = '\n'.join([
                f'[승인 대기 · 로컬 Git 커밋 (push 없음)] {repo}',
                f'- 커밋 메시지: {msg}',
                '- 대상 파일: ' + ', '.join(clean_files),
            ])
            payload = {'repo': str(repo), 'files': clean_files, 'message': msg}

        else:
            raise ValueError('지원하지 않는 실행 작업입니다.')

        now = time.time()
        aid = secrets.token_hex(8)
        token = secrets.token_urlsafe(24)
        expires_at = now + APPROVAL_TTL_SECONDS
        with _db(connect_fn) as c:
            c.execute(
                'INSERT INTO v07_approvals(id,action,target,payload,preview,token,status,result,created,expires_at,decided_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                (aid, action, target, json.dumps(payload, ensure_ascii=False), preview, token, 'pending', None, now, expires_at, None),
            )
            c.execute('DELETE FROM v07_approvals WHERE id NOT IN (SELECT id FROM v07_approvals ORDER BY created DESC LIMIT 100)')
        _audit(audit_fn, f'exec_propose:{action}', target, 'pending', f'id={aid}', (time.monotonic() - t0) * 1000)
        return {
            'id': aid,
            'action': action,
            'target': target,
            'preview': preview,
            'approval_token': token,
            'status': 'pending',
            'expires_at': expires_at,
        }
    except Exception as exc:
        _audit(audit_fn, f'exec_propose:{action}', target or str(params.get('path', '')), 'blocked', str(exc), (time.monotonic() - t0) * 1000)
        raise


def list_approvals(*, connect_fn, limit=30):
    now = time.time()
    with _db(connect_fn) as c:
        c.execute("UPDATE v07_approvals SET status='expired', decided_at=? WHERE status='pending' AND expires_at<?", (now, now))
        rows = [dict(r) for r in c.execute(
            'SELECT id,action,target,preview,token,status,result,created,expires_at,decided_at FROM v07_approvals ORDER BY created DESC LIMIT ?',
            (limit,),
        )]
    # Only expose approval_token while status is still pending so UI can explicitly confirm.
    for r in rows:
        if r['status'] == 'pending':
            r['approval_token'] = r.pop('token')
        else:
            r.pop('token', None)
    return rows


def reject(approval_id, *, connect_fn, audit_fn=None):
    t0 = time.monotonic()
    with _db(connect_fn) as c:
        row = c.execute('SELECT id,action,target,status FROM v07_approvals WHERE id=?', (str(approval_id),)).fetchone()
        if not row:
            raise ValueError('승인 대기 항목을 찾을 수 없습니다.')
        if row['status'] != 'pending':
            raise ValueError(f"이미 처리된 항목입니다 ({row['status']}).")
        c.execute("UPDATE v07_approvals SET status='rejected', result='사용자 거부', decided_at=? WHERE id=?", (time.time(), row['id']))
    _audit(audit_fn, f"exec_reject:{row['action']}", row['target'], 'rejected', f"id={row['id']}", (time.monotonic() - t0) * 1000)
    return {'id': row['id'], 'status': 'rejected'}


def approve(approval_id, approval_token, *, connect_fn, old_mod, protect_fn, redact_fn, base_dir, keyfile, audit_fn=None):
    """Execute a pending proposal exactly once after verifying its one-time token and expiry."""
    t0 = time.monotonic()
    now = time.time()
    with _db(connect_fn) as c:
        row = c.execute('SELECT * FROM v07_approvals WHERE id=?', (str(approval_id),)).fetchone()
        if not row:
            raise ValueError('승인 대기 항목을 찾을 수 없습니다.')
        if row['status'] != 'pending':
            raise ValueError(f"실행할 수 없는 상태입니다 ({row['status']}).")
        if now > row['expires_at']:
            c.execute("UPDATE v07_approvals SET status='expired', result='승인 유효시간 만료', decided_at=? WHERE id=?", (now, row['id']))
            _audit(audit_fn, f"exec_approve:{row['action']}", row['target'], 'expired', f"id={row['id']}", (time.monotonic() - t0) * 1000)
            raise ValueError('승인 유효시간(10분)이 만료되었습니다. 다시 제안하세요.')
        if not isinstance(approval_token, str) or not hmac.compare_digest(approval_token.encode(), row['token'].encode()):
            _audit(audit_fn, f"exec_approve:{row['action']}", row['target'], 'blocked', '승인 토큰 불일치', (time.monotonic() - t0) * 1000)
            raise ValueError('승인 토큰이 일치하지 않습니다.')
        # Mark running immediately to prevent duplicate concurrent execution.
        c.execute("UPDATE v07_approvals SET status='running', decided_at=? WHERE id=?", (now, row['id']))

    payload = json.loads(row['payload'])
    action = row['action']
    target = row['target']
    try:
        if action == 'write_text_file':
            p = _validate_write_path(payload['path'], old_mod=old_mod, base_dir=base_dir, keyfile=keyfile)
            backup_path = None
            if p.is_file():
                ts = datetime.datetime.now().strftime('%Y%m%d-%H%M%S')
                bdir = base_dir / 'exec-backups' / f"{ts}-{row['id']}"
                bdir.mkdir(parents=True, exist_ok=True)
                backup_path = bdir / p.name
                shutil.copy2(p, backup_path)
            content = payload['content']
            tmp = p.with_name(p.name + f".aily-tmp-{row['id']}")
            tmp.write_text(content, encoding='utf-8')
            os.replace(tmp, p)
            sha = hashlib.sha256(content.encode('utf-8')).hexdigest()[:16]
            report = f"[실행 완료 · 텍스트 파일 쓰기]\n- 파일: {p}\n- sha256: {sha}" + (f"\n- 자동 백업: {backup_path}" if backup_path else "\n- 신규 파일 생성")
            res = {'status': 'executed', 'path': str(p), 'sha256': sha, 'backup_path': str(backup_path) if backup_path else None, 'report_text': report}

        elif action == 'run_python_script':
            p = protect_fn(payload['path'])
            if p.suffix.lower() != '.py' or not p.is_file():
                raise ValueError('실행 대상 .py 파일이 유효하지 않습니다.')
            _check_not_forbidden(p, base_dir, keyfile)
            cp = subprocess.run(
                [sys.executable, '-X', 'utf8', str(p), *payload.get('args', [])],
                cwd=str(p.parent),
                capture_output=True,
                text=True,
                encoding='utf-8',
                errors='replace',
                timeout=PYTHON_TIMEOUT_SECONDS,
                shell=False,
            )
            out = redact_fn((cp.stdout or '')[:MAX_OUTPUT_CHARS])
            err = redact_fn((cp.stderr or '')[:MAX_OUTPUT_CHARS])
            report = f"[실행 완료 · Python 스크립트]\n- 파일: {p}\n- 종료 코드: {cp.returncode}\n--- STDOUT ---\n{out or '(없음)'}"
            if err:
                report += f"\n--- STDERR ---\n{err}"
            res = {'status': 'executed' if cp.returncode == 0 else 'failed', 'returncode': cp.returncode, 'stdout': out, 'stderr': err, 'report_text': report}

        elif action == 'git_local_commit':
            repo = old_mod.safe_path(payload['repo'])
            _check_not_forbidden(repo, base_dir, keyfile)
            git_exe = _find_git()
            if not git_exe:
                raise ValueError('로컬 git 실행 파일을 찾지 못했습니다.')
            add_cp = subprocess.run(
                [git_exe, '-C', str(repo), 'add', '--', *payload['files']],
                capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=10, shell=False,
            )
            if add_cp.returncode != 0:
                raise ValueError(f"git add 실패: {redact_fn(add_cp.stderr.strip())}")
            cm_cp = subprocess.run(
                [git_exe, '-C', str(repo), 'commit', '-m', payload['message']],
                capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=10, shell=False,
            )
            if cm_cp.returncode != 0:
                raise ValueError(f"git commit 실패: {redact_fn((cm_cp.stderr or cm_cp.stdout).strip())}")
            out = redact_fn(cm_cp.stdout.strip())
            report = f"[실행 완료 · 로컬 Git 커밋]\n- 저장소: {repo}\n- 결과:\n{out}"
            res = {'status': 'executed', 'output': out, 'report_text': report}
        else:
            raise ValueError('지원하지 않는 실행 작업입니다.')

        final_status = res['status']
        with _db(connect_fn) as c:
            c.execute('UPDATE v07_approvals SET status=?, result=?, decided_at=? WHERE id=? ',
                      (final_status, res['report_text'], time.time(), row['id']))
        _audit(audit_fn, f'exec_approve:{action}', target, final_status, f"id={row['id']}", (time.monotonic() - t0) * 1000)
        res['id'] = row['id']
        res['elapsed_ms'] = round((time.monotonic() - t0) * 1000, 1)
        return res
    except Exception as exc:
        err_msg = redact_fn(str(exc))
        with _db(connect_fn) as c:
            c.execute("UPDATE v07_approvals SET status='failed', result=?, decided_at=? WHERE id=?",
                      (err_msg, time.time(), row['id']))
        _audit(audit_fn, f'exec_approve:{action}', target, 'failed', err_msg, (time.monotonic() - t0) * 1000)
        raise
