# -*- coding: utf-8 -*-
"""AILY v0.5/v0.6: Python incremental handoff/document indexer, retrieval cache, and reusable Skills."""
import collections
from contextlib import contextmanager
import hashlib
import json
import math
import os
import re
import time
from pathlib import Path

INDEX_EXTS = {'.md', '.txt', '.rst'}
SKIP_DIRS = {'workbench', 'archive', 'worktrees', 'backups', '.git', '.tmp', '.secrets', '__pycache__', 'node_modules', 'venv'}
RULE_NAMES = {'rules.md', 'agents.md', 'claude.md', 'gemini.md', 'projects.md', 'decisions.md', 'resume.md', 'handoff_template.md'}
MAX_FILE_BYTES = 2 * 1024 * 1024
MAX_SCAN_FILES = 6000
MAX_SCAN_SECONDS = 90.0  # HDD cold scan of that folder took 46 s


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
        c.executescript('''
        CREATE TABLE IF NOT EXISTS v05_index_roots(
            root TEXT PRIMARY KEY,
            added REAL NOT NULL,
            last_scan REAL,
            file_count INTEGER NOT NULL DEFAULT 0,
            chunk_count INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS v05_index_files(
            path TEXT PRIMARY KEY,
            root TEXT NOT NULL,
            size INTEGER NOT NULL,
            mtime REAL NOT NULL,
            sha256 TEXT NOT NULL,
            doc_type TEXT NOT NULL,
            title TEXT NOT NULL,
            line_count INTEGER NOT NULL,
            indexed_at REAL NOT NULL
        );
        CREATE TABLE IF NOT EXISTS v05_index_chunks(
            id INTEGER PRIMARY KEY,
            path TEXT NOT NULL,
            root TEXT NOT NULL,
            doc_type TEXT NOT NULL,
            heading TEXT NOT NULL,
            line_start INTEGER NOT NULL,
            line_end INTEGER NOT NULL,
            content TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_v05_chunks_path ON v05_index_chunks(path);
        CREATE INDEX IF NOT EXISTS idx_v05_chunks_root ON v05_index_chunks(root);
        CREATE TABLE IF NOT EXISTS v05_retrieval_cache(
            cache_key TEXT PRIMARY KEY,
            kind TEXT NOT NULL,
            payload TEXT NOT NULL,
            created REAL NOT NULL
        );
        CREATE TABLE IF NOT EXISTS v06_skills(
            id INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            trigger_keywords TEXT NOT NULL,
            steps TEXT NOT NULL,
            source_note TEXT NOT NULL,
            verified_at REAL NOT NULL
        );
        ''')


def classify_doc(path_obj, handoff_words):
    name = path_obj.name.casefold()
    if name in RULE_NAMES:
        return 'rules'
    if any(w in name for w in handoff_words) or any(any(w in p.casefold() for w in handoff_words) for p in path_obj.parts[:-1]):
        return 'handoff'
    if name in ('inbox.md', 'backlog.md', 'mailbox.md', 'readme.md', 'readme.txt'):
        return 'handoff'
    return 'doc'


def split_markdown_sections(text, max_chunk_chars=1200):
    """Split text into heading-aware sections preserving 1-based line ranges."""
    lines = text.splitlines(keepends=True)
    if not lines:
        return []
    headings = []
    fence = None
    for i, line in enumerate(lines):
        m = re.match(r'^ {0,3}(`{3,}|~{3,})(.*)$', line)
        if m:
            tok = m[1]
            if fence is None:
                fence = tok
            elif tok[0] == fence[0] and len(tok) >= len(fence) and not m[2].strip():
                fence = None
            continue
        if fence:
            continue
        atx = re.match(r'^ {0,3}(#{1,6})[ \t]+(.+)', line)
        if atx:
            headings.append((i, atx[2].strip().rstrip('#').strip()))
        elif i and lines[i - 1].strip() and not re.match(r'^\s*[#`~>]', lines[i - 1]):
            if re.fullmatch(r' {0,3}(=+|-{2,})\s*', line):
                headings.append((i - 1, lines[i - 1].strip()))

    spans = []
    if not headings:
        spans.append(('본문', 0, len(lines)))
    else:
        if headings[0][0] > 0:
            spans.append(('도입부', 0, headings[0][0]))
        for idx, (start_i, title) in enumerate(headings):
            end_i = headings[idx + 1][0] if idx + 1 < len(headings) else len(lines)
            spans.append((title[:140], start_i, end_i))

    out = []
    for title, s_idx, e_idx in spans:
        chunk_text = ''.join(lines[s_idx:e_idx])
        if not chunk_text.strip():
            continue
        if len(chunk_text) <= max_chunk_chars:
            out.append((title, s_idx + 1, max(s_idx + 1, e_idx), chunk_text.strip()))
            continue
        # Sub-split long sections along line boundaries while keeping exact line offsets.
        buf = []
        buf_len = 0
        sub_start = s_idx
        for cur_i in range(s_idx, e_idx):
            ln = lines[cur_i]
            if buf and buf_len + len(ln) > max_chunk_chars:
                part = ''.join(buf).strip()
                if part:
                    out.append((title, sub_start + 1, cur_i, part))
                buf = [ln]
                buf_len = len(ln)
                sub_start = cur_i
            else:
                buf.append(ln)
                buf_len += len(ln)
        if buf:
            part = ''.join(buf).strip()
            if part:
                out.append((title, sub_start + 1, e_idx, part))
    return out


def _is_protected_index_target(path_obj, base_dir, keyfile, old_mod):
    if old_mod.blocked(path_obj.name):
        return True
    name_cf = path_obj.name.casefold()
    if name_cf.startswith('backup-') or name_cf.startswith('aily-') and name_cf.endswith('.md'):
        return True
    if path_obj == keyfile or keyfile.parent in path_obj.parents:
        return True
    if base_dir is not None and path_obj.parent == base_dir and path_obj.suffix.lower() in ('.sqlite3', '.db', '.log', '.key'):
        return True
    return False


def sync_root(raw_root, *, connect_fn, old_mod, redact_fn, base_dir=None, keyfile=None):
    """Incrementally index text/markdown documents under a user-specified folder using Python only."""
    if not isinstance(raw_root, str) or not raw_root.strip():
        raise ValueError('색인할 폴더 경로를 입력하세요.')
    root_path = old_mod.safe_path(raw_root.strip())
    if not root_path.is_dir():
        raise ValueError('색인할 경로가 폴더가 아닙니다.')
    root_str = str(root_path)
    if keyfile is None:
        keyfile = Path('__none__')

    deadline = time.monotonic() + MAX_SCAN_SECONDS
    queue = collections.deque([root_path])
    discovered = {}
    skipped = 0
    protected = 0
    limited = False

    while queue and not limited:
        if time.monotonic() >= deadline or len(discovered) >= MAX_SCAN_FILES:
            limited = True
            break
        folder = queue.popleft()
        try:
            with os.scandir(folder) as entries:
                for e in entries:
                    if time.monotonic() >= deadline or len(discovered) >= MAX_SCAN_FILES:
                        limited = True
                        break
                    ep = Path(e.path)
                    if _is_protected_index_target(ep, base_dir, keyfile, old_mod):
                        protected += 1
                        continue
                    try:
                        if old_mod.reparse(e.path):
                            protected += 1
                            continue
                        if e.is_dir(follow_symlinks=False):
                            nm = e.name.casefold()
                            if nm in SKIP_DIRS or nm in old_mod.SCAN_SKIP:
                                protected += 1
                                continue
                            queue.append(ep)
                        elif e.is_file(follow_symlinks=False):
                            if ep.suffix.lower() not in INDEX_EXTS:
                                continue
                            st = e.stat(follow_symlinks=False)
                            if st.st_size <= 0 or st.st_size > MAX_FILE_BYTES:
                                skipped += 1
                                continue
                            discovered[str(ep)] = (ep, st.st_size, st.st_mtime)
                    except OSError:
                        skipped += 1
        except OSError:
            skipped += 1

    now = time.time()
    added = updated = unchanged = removed = 0
    with _db(connect_fn) as c:
        existing = {
            r['path']: dict(r)
            for r in c.execute('SELECT path, size, mtime, sha256 FROM v05_index_files WHERE root=?', (root_str,))
        }
        # Remove entries for files that no longer exist under this root (never touches disk).
        if not limited:
            for old_path in set(existing) - set(discovered):
                c.execute('DELETE FROM v05_index_chunks WHERE path=?', (old_path,))
                c.execute('DELETE FROM v05_index_files WHERE path=?', (old_path,))
                removed += 1

        for fpath, (ep, fsize, fmtime) in discovered.items():
            prev = existing.get(fpath)
            if prev and prev['size'] == fsize and abs(prev['mtime'] - fmtime) < 1e-6:
                unchanged += 1
                continue
            try:
                raw_bytes = ep.read_bytes()
            except OSError:
                skipped += 1
                continue
            sha = hashlib.sha256(raw_bytes).hexdigest()
            if prev and prev['sha256'] == sha:
                c.execute('UPDATE v05_index_files SET size=?, mtime=?, indexed_at=? WHERE path=?',
                          (fsize, fmtime, now, fpath))
                unchanged += 1
                continue
            try:
                text = raw_bytes.decode('utf-8')
            except UnicodeDecodeError:
                text = raw_bytes.decode('cp949', errors='replace')
            safe_text = redact_fn(text)
            doc_type = classify_doc(ep, old_mod.HANDOFF_WORDS)
            sections = split_markdown_sections(safe_text)
            title = sections[0][0] if sections else ep.name
            line_count = safe_text.count('\n') + 1
            c.execute('DELETE FROM v05_index_chunks WHERE path=?', (fpath,))
            c.execute(
                'INSERT OR REPLACE INTO v05_index_files(path,root,size,mtime,sha256,doc_type,title,line_count,indexed_at) VALUES(?,?,?,?,?,?,?,?,?)',
                (fpath, root_str, fsize, fmtime, sha, doc_type, title[:160], line_count, now),
            )
            for heading, l0, l1, content in sections:
                c.execute(
                    'INSERT INTO v05_index_chunks(path,root,doc_type,heading,line_start,line_end,content) VALUES(?,?,?,?,?,?,?)',
                    (fpath, root_str, doc_type, heading, l0, l1, content),
                )
            if prev:
                updated += 1
            else:
                added += 1

        file_cnt = c.execute('SELECT COUNT(*) FROM v05_index_files WHERE root=?', (root_str,)).fetchone()[0]
        chunk_cnt = c.execute('SELECT COUNT(*) FROM v05_index_chunks WHERE root=?', (root_str,)).fetchone()[0]
        c.execute(
            'INSERT INTO v05_index_roots(root,added,last_scan,file_count,chunk_count) VALUES(?,?,?,?,?) '
            'ON CONFLICT(root) DO UPDATE SET last_scan=excluded.last_scan, file_count=excluded.file_count, chunk_count=excluded.chunk_count',
            (root_str, now, now, file_cnt, chunk_cnt),
        )
        if added or updated or removed:
            c.execute("DELETE FROM v05_retrieval_cache WHERE kind='index_search'")

    return {
        'root': root_str,
        'added': added,
        'updated': updated,
        'unchanged': unchanged,
        'removed': removed,
        'skipped': skipped,
        'protected': protected,
        'limited': limited,
        'file_count': file_cnt,
        'chunk_count': chunk_cnt,
        'elapsed_ms': round((time.time() - now) * 1000, 1),
    }


def remove_root(raw_root, *, connect_fn):
    root_str = raw_root.strip()
    if not root_str:
        raise ValueError('제거할 색인 폴더를 지정하세요.')
    with _db(connect_fn) as c:
        c.execute('DELETE FROM v05_index_chunks WHERE root=?', (root_str,))
        c.execute('DELETE FROM v05_index_files WHERE root=?', (root_str,))
        deleted = c.execute('DELETE FROM v05_index_roots WHERE root=?', (root_str,)).rowcount
        c.execute("DELETE FROM v05_retrieval_cache WHERE kind='index_search'")
    return {'removed': bool(deleted), 'root': root_str}


def index_status(*, connect_fn):
    with _db(connect_fn) as c:
        roots = [dict(r) for r in c.execute('SELECT * FROM v05_index_roots ORDER BY added DESC')]
        total_files = c.execute('SELECT COUNT(*) FROM v05_index_files').fetchone()[0]
        total_chunks = c.execute('SELECT COUNT(*) FROM v05_index_chunks').fetchone()[0]
        cache_entries = c.execute('SELECT COUNT(*) FROM v05_retrieval_cache').fetchone()[0]
    return {
        'roots': roots,
        'total_files': total_files,
        'total_chunks': total_chunks,
        'cache_entries': cache_entries,
    }


def _index_revision(c):
    row = c.execute('SELECT COUNT(*), COALESCE(MAX(indexed_at), 0) FROM v05_index_files').fetchone()
    return f'{row[0]}:{row[1]}'


# Conversational words carry no topic; Korean particles/endings are stripped so "규칙은" matches "규칙".
_STOP_RE = re.compile(
    r'(?:그럼|그러면|그리고|그래서|그거|그것|이거|이것|저거|해당|혹시|이제|왜냐|관련|대해|위해|통해|'
    r'제가|내가|저는|나는|당신|너는|무엇|뭐|뭘|무슨|어떤|어떻|어디|언제|누구|얼마|어때|'
    r'알려|말해|보여|설명해|부탁|해줘|해주|주세요|있는|있나|있을|있어|있죠|없는|없나|없어|하는|하면|해야|할까|할수|합니|했어|했나|'
    r'되는|되나|되어|됐|됩니|좋을|좋아|싶|때문|안녕|aily)[가-힣]*'
    # These also start real names ("우리아이앤씨", "하나투어", "내일배움카드"), so only a particle may follow.
    r'|(?:지금|현재|진행|상황|내용|자세히|오늘|내일|어제|다음|정도|대한|우리|하나|왜|설명|방법|[것거])'
    r'(?:까지|부터|에서|에는|에도|으로|로|이랑|하고|처럼|보다|들|만|은|는|이|가|을|를|의|에|도|와|과|요|야|이야|인가요?|인지|이에요|예요|이죠|좀){0,2}'
    r'|건(?:은|이|도|을|만|에)')
_TAIL_RE = re.compile(
    r'(?:에서는|에서도|에서|으로는|으로|까지|부터|에게|한테|이라고|라고|이랑|하고|들을|들은|들이|들의|들|'
    r'해주세요|해줘|해|됐어|됐나요|됐나|되었나요|했나요|했어|해야|하는|하기|해서|하면|된|은|는|이|가|을|를|의|에|도|로|와|과|만|야|요)$')

# "… 사용자에게 보고하는 메일 초안 써줘": who gets it and in what form is not the topic to look up.
_DELIVERY_RE = re.compile(
    r'(?:\S+(?:께|에게|한테)\s+)?(?:(?:\S+에\s+)?(?:보고|알리|알릴|설명|전달|전할|보내|보낼|공유)\S*\s+)?'
    r'(?:(?:이?메일|문자|보고서|안내문|초안|메시지)(?:로|으로|을|를)?\s+)+(?:써|작성|만들)\S*(?:\s*(?:줘|주세요))?[\s.!?]*$', re.M)


def query_stems(text):
    """Topic stems of a question: no conversational words, no Korean particles."""
    out = set()
    for tok in re.findall(r'[a-z0-9_]{2,}|[가-힣]{2,}', _DELIVERY_RE.sub(' ', (text or '').casefold())):
        if _STOP_RE.fullmatch(tok) or re.fullmatch(r'\d{1,3}', tok):
            continue
        if '가' <= tok[0] <= '힣':
            cut = _TAIL_RE.sub('', tok)
            tok = cut if len(cut) >= 2 else tok
        out.add(tok)
    return out


def rank_relevant(query, docs, *, must=''):
    """Rank (title, body) docs by rare shared topic stems; return [(score, i)] for relevant docs only.

    must: the current question when query also carries earlier turns, so an old topic
    cannot pull its documents into a new, unrelated question.
    """
    stems = query_stems(query)
    if not stems or not docs:
        return []

    def finder(stem):
        if re.fullmatch(r'[가-힣]{2}', stem):
            rx = re.compile(r'(?<![가-힣])' + stem)  # "수도" must not match inside another word
            return lambda raw, flat: bool(rx.search(raw))
        if re.fullmatch(r'[a-z0-9_]+', stem):
            rx = re.compile(r'(?<![a-z0-9])' + re.escape(stem) + r'(?![a-z0-9])')
            return lambda raw, flat: bool(rx.search(raw))
        return lambda raw, flat: stem in flat  # "카드뉴스" also matches "카드 뉴스"

    texts = []
    for title, body in docs:
        t, b = title.casefold(), (title + '\n' + body).casefold()
        texts.append((t, re.sub(r'\s+', '', t), b, re.sub(r'\s+', '', b)))
    found, in_title, weight = {}, {}, {}
    for s in stems:
        hit = finder(s)
        found[s] = {i for i, x in enumerate(texts) if hit(x[2], x[3])}
        in_title[s] = {i for i, x in enumerate(texts) if hit(x[0], x[1])}
        weight[s] = math.log(1 + len(docs) / (1 + len(found[s])))

    def coverage(i, part):
        total = sum(weight[s] for s in part)
        return sum(weight[s] for s in part if i in found[s]) / total if total else 0

    now = query_stems(must) if must else set()
    # A long, rare word is a name ("알파카게이트웨이"): one mention is enough.
    names = {s for s in stems if len(s) >= 5 and len(found[s]) <= max(2, len(docs) * 0.03)}
    ranked = []
    for i in range(len(docs)):
        if now and not any(i in found[s] for s in now):
            continue
        named = any(i in found[s] for s in names)
        if not named and coverage(i, stems) < 0.34:
            continue
        # One word somewhere in a body is coincidence unless the question has only that one topic word.
        if not named and len(stems) > 1 and sum(i in found[s] for s in stems) < 2 and not any(i in in_title[s] for s in stems):
            continue
        ranked.append((sum(weight[s] * (3 if i in in_title[s] else 1) for s in stems if i in found[s]), i))
    ranked.sort(key=lambda x: (-x[0], x[1]))
    return [x for x in ranked if x[0] >= ranked[0][0] * 0.4]


def search_index(query, *, connect_fn, words_fn, limit=6, root_filter='', must=''):
    """Search indexed document chunks using Python keyword scoring with persistent result caching."""
    q = (query or '').strip()
    terms = words_fn(q)
    if not terms:
        return {'hits': [], 'cached': False, 'total_chunks': 0}

    with _db(connect_fn) as c:
        rev = _index_revision(c)
        cache_key = hashlib.sha256(json.dumps(['rank4', rev, q.casefold(), limit, root_filter, must.casefold()], ensure_ascii=False).encode()).hexdigest()
        cached = c.execute('SELECT payload FROM v05_retrieval_cache WHERE cache_key=? AND kind=?',
                           (cache_key, 'index_search')).fetchone()
        if cached:
            data = json.loads(cached['payload'])
            data['cached'] = True
            return data

        if root_filter:
            rows = c.execute('SELECT id, path, root, doc_type, heading, line_start, line_end, content FROM v05_index_chunks WHERE root=?', (root_filter,)).fetchall()
        else:
            rows = c.execute('SELECT id, path, root, doc_type, heading, line_start, line_end, content FROM v05_index_chunks').fetchall()

    scored = []
    for sc, i in rank_relevant(q, [(Path(r['path']).name + ' ' + r['heading'], r['content']) for r in rows], must=must):
        scored.append((round(sc, 2), rows[i]))
    scored.sort(key=lambda x: (-x[0], x[1]['doc_type'] != 'rules', x[1]['path'], x[1]['line_start']))
    hits, seen = [], set()
    for sc, r in scored:
        if len(hits) >= limit:
            break
        # Backup copies (.bak-*, .before-*) repeat the same paragraph; keep one so they don't crowd out other sources.
        body = ' '.join(r['content'].split())
        if body in seen:
            continue
        seen.add(body)
        hits.append({
            'id': r['id'],
            'path': r['path'],
            'name': Path(r['path']).name,
            'doc_type': r['doc_type'],
            'heading': r['heading'],
            'line_start': r['line_start'],
            'line_end': r['line_end'],
            'score': sc,
            'content': r['content'],
        })
    result = {'hits': hits, 'cached': False, 'total_chunks': len(rows)}
    with _db(connect_fn) as c:
        c.execute('INSERT OR REPLACE INTO v05_retrieval_cache(cache_key,kind,payload,created) VALUES(?,?,?,?)',
                  (cache_key, 'index_search', json.dumps(result, ensure_ascii=False), time.time()))
        c.execute('DELETE FROM v05_retrieval_cache WHERE cache_key NOT IN (SELECT cache_key FROM v05_retrieval_cache ORDER BY created DESC LIMIT 200)')
    return result


def cached_section_excerpt(doc_hash, mark, query, doc_text, start_line, *, connect_fn, ranked_fn):
    """Cache ranked paragraph retrieval for a specific document hash and query."""
    cache_key = hashlib.sha256(json.dumps([doc_hash, mark, query.casefold(), start_line], ensure_ascii=False).encode()).hexdigest()
    with _db(connect_fn) as c:
        row = c.execute('SELECT payload FROM v05_retrieval_cache WHERE cache_key=? AND kind=?',
                        (cache_key, 'doc_ranked')).fetchone()
        if row:
            data = json.loads(row['payload'])
            return [(item[0], tuple(item[1])) for item in data['parts']], data['total'], True
    parts, total = ranked_fn(doc_text, query, start_line)
    top_parts = parts[:12]
    payload = {'parts': [[idx, list(span)] for idx, span in top_parts], 'total': total}
    with _db(connect_fn) as c:
        c.execute('INSERT OR REPLACE INTO v05_retrieval_cache(cache_key,kind,payload,created) VALUES(?,?,?,?)',
                  (cache_key, 'doc_ranked', json.dumps(payload, ensure_ascii=False), time.time()))
    return top_parts, total, False


# --- v0.6 Reusable Verified Skills ---
def list_skills(*, connect_fn):
    with _db(connect_fn) as c:
        return [dict(r) for r in c.execute('SELECT * FROM v06_skills ORDER BY verified_at DESC LIMIT 200')]


def save_skill(name, trigger_keywords, steps, source_note='', *, connect_fn, redact_fn):
    name = (name or '').strip()
    trigger_keywords = (trigger_keywords or '').strip()
    steps = (steps or '').strip()
    source_note = (source_note or '').strip()
    if not name or not steps or len(name) > 200 or len(steps) > 32000:
        raise ValueError('Skill 이름(200자 이내)과 검증된 절차(32,000자 이내)를 입력하세요.')
    with _db(connect_fn) as c:
        sid = c.execute(
            'INSERT INTO v06_skills(name,trigger_keywords,steps,source_note,verified_at) VALUES(?,?,?,?,?)',
            (redact_fn(name), redact_fn(trigger_keywords), redact_fn(steps), redact_fn(source_note)[:500], time.time()),
        ).lastrowid
    return {'saved': True, 'id': sid}


def delete_skill(skill_id, *, connect_fn):
    with _db(connect_fn) as c:
        c.execute('DELETE FROM v06_skills WHERE id=?', (int(skill_id),))
    return {'deleted': True}


def match_skills(query, *, connect_fn, words_fn, limit=2):
    terms = words_fn(query or '')
    if not terms:
        return []
    rows = list_skills(connect_fn=connect_fn)
    scored = []
    for sc, i in rank_relevant(query, [(s['name'] + ' ' + s['trigger_keywords'], s['steps']) for s in rows]):
        scored.append((sc, rows[i]))
    scored.sort(key=lambda x: (-x[0], -x[1]['verified_at']))
    return [s for _, s in scored[:limit]]
