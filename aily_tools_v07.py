# -*- coding: utf-8 -*-
"""AILY v0.7: Read-only local file, git, and system inspection tools with audit logging (stdlib only)."""
import collections
from contextlib import contextmanager
import ctypes
import datetime
import difflib
import hashlib
import os
import platform
import re
import shutil
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

MAX_DIR_ENTRIES = 20000
MAX_GREP_HITS = 50
MAX_GREP_FILE_BYTES = 2 * 1024 * 1024
MAX_DIFF_LINES = 350
TOOL_TIMEOUT_SECONDS = 8.0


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
        CREATE TABLE IF NOT EXISTS v07_audit_log(
            id INTEGER PRIMARY KEY,
            tool TEXT NOT NULL,
            target TEXT NOT NULL,
            status TEXT NOT NULL,
            summary TEXT NOT NULL,
            elapsed_ms REAL NOT NULL,
            created REAL NOT NULL
        )''')


def audit_rows(*, connect_fn, limit=50):
    with _db(connect_fn) as c:
        return [dict(r) for r in c.execute('SELECT * FROM v07_audit_log ORDER BY id DESC LIMIT ?', (limit,))]


def _record_audit(connect_fn, redact_fn, tool, target, status, summary, elapsed_ms):
    with _db(connect_fn) as c:
        c.execute(
            'INSERT INTO v07_audit_log(tool,target,status,summary,elapsed_ms,created) VALUES(?,?,?,?,?,?)',
            (tool, redact_fn(str(target))[:300], status, redact_fn(str(summary))[:400], round(elapsed_ms, 1), time.time()),
        )
        c.execute('DELETE FROM v07_audit_log WHERE id NOT IN (SELECT id FROM v07_audit_log ORDER BY id DESC LIMIT 500)')


def _is_skip_entry(path_obj, base_dir, keyfile, old_mod):
    if old_mod.blocked(path_obj.name):
        return True
    name_cf = path_obj.name.casefold()
    if name_cf.startswith('backup-'):
        return True
    if keyfile is not None and (path_obj == keyfile or keyfile.parent in path_obj.parents):
        return True
    if base_dir is not None and path_obj.parent == base_dir and path_obj.suffix.lower() in ('.sqlite3', '.db', '.log', '.key'):
        return True
    return False


def _fmt_bytes(n):
    for unit in ('B', 'KiB', 'MiB', 'GiB', 'TiB'):
        if n < 1024 or unit == 'TiB':
            return f'{n:.1f}{unit}' if unit != 'B' else f'{n}B'
        n /= 1024.0


def dir_summary(raw_root, *, old_mod, base_dir=None, keyfile=None):
    if not isinstance(raw_root, str) or not raw_root.strip():
        raise ValueError('조회할 폴더 경로를 입력하세요.')
    root = old_mod.safe_path(raw_root.strip())
    if not root.is_dir():
        raise ValueError('지정한 경로가 폴더가 아닙니다.')

    deadline = time.monotonic() + TOOL_TIMEOUT_SECONDS
    queue = collections.deque([root])
    files = 0
    dirs = 0
    total_bytes = 0
    protected = 0
    skipped = 0
    limited = False
    ext_counts = collections.Counter()
    recent = []

    while queue and not limited:
        if time.monotonic() >= deadline or (files + dirs) >= MAX_DIR_ENTRIES:
            limited = True
            break
        folder = queue.popleft()
        try:
            with os.scandir(folder) as entries:
                for e in entries:
                    if time.monotonic() >= deadline or (files + dirs) >= MAX_DIR_ENTRIES:
                        limited = True
                        break
                    ep = Path(e.path)
                    if _is_skip_entry(ep, base_dir, keyfile, old_mod):
                        protected += 1
                        continue
                    try:
                        if old_mod.reparse(e.path):
                            protected += 1
                            continue
                        if e.is_dir(follow_symlinks=False):
                            if e.name.casefold() in old_mod.SCAN_SKIP:
                                protected += 1
                                continue
                            dirs += 1
                            queue.append(ep)
                        elif e.is_file(follow_symlinks=False):
                            st = e.stat(follow_symlinks=False)
                            files += 1
                            total_bytes += st.st_size
                            ext = ep.suffix.lower() or '(없음)'
                            ext_counts[ext] += 1
                            recent.append((st.st_mtime, st.st_size, str(ep.relative_to(root))))
                    except OSError:
                        skipped += 1
        except OSError:
            skipped += 1

    recent.sort(key=lambda x: -x[0])
    top_recent = [
        {
            'rel_path': rel,
            'size': sz,
            'modified': datetime.datetime.fromtimestamp(mt).strftime('%Y-%m-%d %H:%M'),
        }
        for mt, sz, rel in recent[:15]
    ]
    top_exts = [{'ext': k, 'count': v} for k, v in ext_counts.most_common(12)]
    lines = [
        f'[읽기 전용 폴더 요약] {root}',
        f'- 하위 폴더 {dirs}개 · 파일 {files}개 · 총 크기 {_fmt_bytes(total_bytes)} · 보호 제외 {protected}건' + (' (탐색 한도 도달)' if limited else ''),
        '- 주요 확장자: ' + (', '.join(f"{x['ext']}({x['count']})" for x in top_exts) or '없음'),
        '- 최근 수정 파일 (최대 15개):',
    ]
    for item in top_recent:
        lines.append(f"  · {item['modified']} | {_fmt_bytes(item['size'])} | {item['rel_path']}")
    return {
        'root': str(root),
        'dirs': dirs,
        'files': files,
        'total_bytes': total_bytes,
        'protected': protected,
        'skipped': skipped,
        'limited': limited,
        'top_exts': top_exts,
        'recent': top_recent,
        'report_text': '\n'.join(lines),
    }


def text_grep(raw_root, query, ext_filter='', use_regex=False, *, old_mod, redact_fn, base_dir=None, keyfile=None):
    if not isinstance(raw_root, str) or not raw_root.strip():
        raise ValueError('검색할 폴더 경로를 입력하세요.')
    if not isinstance(query, str) or not query.strip():
        raise ValueError('본문 검색어를 입력하세요.')
    root = old_mod.safe_path(raw_root.strip())
    if not root.is_dir():
        raise ValueError('검색할 경로가 폴더가 아닙니다.')

    q = query.strip()
    if use_regex:
        try:
            pattern = re.compile(q, re.IGNORECASE)
        except re.error as exc:
            raise ValueError(f'정규식 오류: {exc}') from None
    else:
        pattern = re.compile(re.escape(q), re.IGNORECASE)

    exts = set()
    if isinstance(ext_filter, str) and ext_filter.strip():
        for tok in re.split(r'[\s,;]+', ext_filter.strip()):
            if not tok:
                continue
            ext = tok.lower() if tok.startswith('.') else '.' + tok.lower()
            if ext in old_mod.TEXT_EXTS:
                exts.add(ext)
    allowed_exts = exts or old_mod.TEXT_EXTS

    deadline = time.monotonic() + TOOL_TIMEOUT_SECONDS
    queue = collections.deque([root])
    hits = []
    scanned_files = 0
    protected = 0
    limited = False

    while queue and not limited:
        if time.monotonic() >= deadline or len(hits) >= MAX_GREP_HITS:
            limited = True
            break
        folder = queue.popleft()
        try:
            with os.scandir(folder) as entries:
                for e in entries:
                    if time.monotonic() >= deadline or len(hits) >= MAX_GREP_HITS:
                        limited = True
                        break
                    ep = Path(e.path)
                    if _is_skip_entry(ep, base_dir, keyfile, old_mod):
                        protected += 1
                        continue
                    try:
                        if old_mod.reparse(e.path):
                            protected += 1
                            continue
                        if e.is_dir(follow_symlinks=False):
                            if e.name.casefold() in old_mod.SCAN_SKIP:
                                protected += 1
                                continue
                            queue.append(ep)
                        elif e.is_file(follow_symlinks=False):
                            if ep.suffix.lower() not in allowed_exts:
                                continue
                            st = e.stat(follow_symlinks=False)
                            if st.st_size <= 0 or st.st_size > MAX_GREP_FILE_BYTES:
                                continue
                            scanned_files += 1
                            raw = ep.read_bytes()
                            try:
                                text = raw.decode('utf-8')
                            except UnicodeDecodeError:
                                text = raw.decode('cp949', errors='replace')
                            safe_text = redact_fn(text)
                            for lineno, line in enumerate(safe_text.splitlines(), 1):
                                if pattern.search(line):
                                    hits.append({
                                        'path': str(ep),
                                        'rel_path': str(ep.relative_to(root)),
                                        'line': lineno,
                                        'snippet': line.strip()[:220],
                                    })
                                    if len(hits) >= MAX_GREP_HITS:
                                        limited = True
                                        break
                    except OSError:
                        continue
        except OSError:
            continue

    lines = [
        f'[읽기 전용 본문 검색] {root} · 검색어: {q}',
        f'- 매칭 {len(hits)}건 · 검사 파일 {scanned_files}개 · 보호 제외 {protected}건' + (' (한도 도달)' if limited else ''),
    ]
    for h in hits:
        lines.append(f"  · {h['rel_path']}:{h['line']} | {h['snippet']}")
    return {
        'root': str(root),
        'query': q,
        'hits': hits,
        'scanned_files': scanned_files,
        'protected': protected,
        'limited': limited,
        'report_text': '\n'.join(lines),
    }


def file_diff(path_a, path_b, *, protect_fn, safe_read_fn, redact_fn):
    if not isinstance(path_a, str) or not path_a.strip() or not isinstance(path_b, str) or not path_b.strip():
        raise ValueError('비교할 두 파일 경로를 모두 입력하세요.')
    pa = protect_fn(path_a.strip())
    pb = protect_fn(path_b.strip())
    ta = redact_fn(safe_read_fn(str(pa)))
    tb = redact_fn(safe_read_fn(str(pb)))
    ha = hashlib.sha256(ta.encode('utf-8')).hexdigest()[:16]
    hb = hashlib.sha256(tb.encode('utf-8')).hexdigest()[:16]
    la = ta.splitlines()
    lb = tb.splitlines()
    diff_lines = list(difflib.unified_diff(la, lb, fromfile=pa.name, tofile=pb.name, lineterm='', n=2))
    truncated = len(diff_lines) > MAX_DIFF_LINES
    shown = diff_lines[:MAX_DIFF_LINES]
    identical = (ha == hb and len(diff_lines) == 0)
    header = [
        '[읽기 전용 파일 비교]',
        f'- A: {pa} ({len(la)}행, sha256:{ha})',
        f'- B: {pb} ({len(lb)}행, sha256:{hb})',
        f"- 결과: {'동일(마스킹 기준)' if identical else f'차이 {len(diff_lines)}줄' + (' (일부 생략)' if truncated else '')}",
    ]
    if shown:
        header.append('```diff')
        header.extend(shown)
        header.append('```')
    return {
        'path_a': str(pa),
        'path_b': str(pb),
        'identical': identical,
        'diff_line_count': len(diff_lines),
        'truncated': truncated,
        'report_text': '\n'.join(header),
    }


def _find_git():
    return shutil.which('git')


def git_readonly(raw_repo, *, old_mod, redact_fn):
    if not isinstance(raw_repo, str) or not raw_repo.strip():
        raise ValueError('Git 저장소 폴더 경로를 입력하세요.')
    repo = old_mod.safe_path(raw_repo.strip())
    if not repo.is_dir():
        raise ValueError('지정한 경로가 폴더가 아닙니다.')
    if not (repo / '.git').exists():
        raise ValueError('지정한 폴더에 .git 저장소가 없습니다.')
    git_exe = _find_git()
    if not git_exe:
        raise ValueError('로컬에서 git 실행 파일을 찾지 못했습니다.')

    def run_git(args):
        cp = subprocess.run(
            [git_exe, '-C', str(repo), *args],
            capture_output=True,
            text=True,
            encoding='utf-8',
            errors='replace',
            timeout=5,
            shell=False,
        )
        if cp.returncode != 0:
            raise ValueError(f"git {' '.join(args)} 조회 실패")
        return redact_fn(cp.stdout.strip())

    branch = run_git(['branch', '--show-current'])
    status = run_git(['status', '--short'])
    log = run_git(['log', '-n', '10', '--oneline'])
    diff_stat = run_git(['diff', '--stat'])
    lines = [
        f'[읽기 전용 Git 상태] {repo}',
        f'- 브랜치: {branch or "(detached)"}',
        f"- 변경 상태:\n{status or '(작업 트리 깨끗함)'}",
    ]
    if diff_stat:
        lines.append(f'- 미스테이징 변경 요약:\n{diff_stat}')
    lines.append(f'- 최근 커밋 10건:\n{log or "(커밋 없음)"}')
    return {
        'repo': str(repo),
        'branch': branch,
        'status': status,
        'diff_stat': diff_stat,
        'log': log,
        'report_text': '\n'.join(lines),
    }


def system_readonly(*, base_dir, db_path):
    info = {
        'platform': platform.platform(),
        'python': sys.version.split()[0],
        'logical_cpus': os.cpu_count(),
        'disks': [],
    }
    if os.name == 'nt':
        class MemoryStatus(ctypes.Structure):
            _fields_ = [('length', ctypes.c_uint32), ('used_percent', ctypes.c_uint32)] + [
                (name, ctypes.c_uint64)
                for name in ('total', 'available', 'page', 'available_page', 'virtual', 'available_virtual', 'extended')
            ]
        mem = MemoryStatus()
        mem.length = ctypes.sizeof(mem)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(mem)):
            info['memory_used_percent'] = mem.used_percent
            info['memory_total_gib'] = round(mem.total / (1024 ** 3), 2)
            info['memory_available_gib'] = round(mem.available / (1024 ** 3), 2)

    for drive in dict.fromkeys((Path.cwd().anchor, db_path.resolve().anchor)):
        if Path(drive).exists():
            du = shutil.disk_usage(drive)
            info['disks'].append({
                'drive': drive,
                'total_gib': round(du.total / (1024 ** 3), 1),
                'free_gib': round(du.free / (1024 ** 3), 1),
                'used_percent': round((du.used / du.total) * 100, 1) if du.total else 0.0,
            })

    db_info = {'exists': db_path.is_file()}
    if db_path.is_file():
        db_info['size_kib'] = round(db_path.stat().st_size / 1024, 1)
        wal = Path(str(db_path) + '-wal')
        db_info['wal_kib'] = round(wal.stat().st_size / 1024, 1) if wal.is_file() else 0.0
        conn = sqlite3.connect(f'file:{db_path}?mode=ro', uri=True, timeout=5)
        try:
            db_info['quick_check'] = conn.execute('PRAGMA quick_check').fetchone()[0]
        finally:
            conn.close()
    info['db'] = db_info

    lines = [
        '[읽기 전용 시스템 현황]',
        f"- OS: {info['platform']} · Python {info['python']} · 논리 CPU {info['logical_cpus']}개",
    ]
    if 'memory_used_percent' in info:
        lines.append(f"- Windows 메모리: 사용 {info['memory_used_percent']}% (가용 {info['memory_available_gib']} / 전체 {info['memory_total_gib']} GiB)")
    for d in info['disks']:
        lines.append(f"- 디스크 {d['drive']}: 여유 {d['free_gib']} GiB / 전체 {d['total_gib']} GiB (사용 {d['used_percent']}%)")
    if db_info['exists']:
        lines.append(f"- AILY DB({db_path.name}): {db_info['size_kib']} KiB · WAL {db_info['wal_kib']} KiB · quick_check={db_info['quick_check']}")
    info['report_text'] = '\n'.join(lines)
    return info


def run_readonly_tool(tool, params, *, connect_fn, old_mod, protect_fn, safe_read_fn, redact_fn, base_dir, keyfile, db_path):
    t0 = time.monotonic()
    target = params.get('root') or params.get('path_a') or params.get('repo') or 'local-system'
    try:
        if tool == 'dir_summary':
            res = dir_summary(params.get('root', ''), old_mod=old_mod, base_dir=base_dir, keyfile=keyfile)
            summary = f"폴더 {res['dirs']} · 파일 {res['files']} · 보호제외 {res['protected']}"
        elif tool == 'text_grep':
            res = text_grep(
                params.get('root', ''),
                params.get('q', ''),
                params.get('ext', ''),
                bool(params.get('regex', False)),
                old_mod=old_mod,
                redact_fn=redact_fn,
                base_dir=base_dir,
                keyfile=keyfile,
            )
            summary = f"매칭 {len(res['hits'])}건 / 검사 {res['scanned_files']}파일"
        elif tool == 'file_diff':
            target = f"{params.get('path_a', '')} vs {params.get('path_b', '')}"
            res = file_diff(
                params.get('path_a', ''),
                params.get('path_b', ''),
                protect_fn=protect_fn,
                safe_read_fn=safe_read_fn,
                redact_fn=redact_fn,
            )
            summary = '동일' if res['identical'] else f"차이 {res['diff_line_count']}줄"
        elif tool == 'git_readonly':
            res = git_readonly(params.get('repo') or params.get('root', ''), old_mod=old_mod, redact_fn=redact_fn)
            summary = f"브랜치 {res['branch'] or 'detached'}"
        elif tool == 'system_readonly':
            res = system_readonly(base_dir=base_dir, db_path=db_path)
            summary = f"CPU {res['logical_cpus']} · DB {res['db'].get('quick_check', 'none')}"
        else:
            raise ValueError('지원하지 않는 읽기 전용 도구입니다.')
        elapsed_ms = (time.monotonic() - t0) * 1000
        _record_audit(connect_fn, redact_fn, tool, target, 'ok', summary, elapsed_ms)
        res['elapsed_ms'] = round(elapsed_ms, 1)
        res['tool'] = tool
        return res
    except Exception as exc:
        elapsed_ms = (time.monotonic() - t0) * 1000
        _record_audit(connect_fn, redact_fn, tool, target, 'blocked', str(exc), elapsed_ms)
        raise
