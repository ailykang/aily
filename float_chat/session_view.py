"""작업 중인 AI 세션의 기록(JSONL)을 읽기 전용으로 따라 보여 준다. 톡방 [세션에서 보기]가 띄운다.

사용: python session_view.py <세션 기록 파일>
세션을 이어 열지 않으므로 톡방 작업과 부딪히지 않는다. 창을 닫으면 끝난다.
"""
import json
import sys
import time
from pathlib import Path


def readable(line):
    """기록 한 줄 → 사람이 읽을 한 줄(들). 읽을 것이 없으면 빈 목록."""
    try:
        event = json.loads(line)
    except ValueError:
        return []
    out = []
    if event.get('type') in ('assistant', 'user'):  # Claude
        content = (event.get('message') or {}).get('content')
        if isinstance(content, str) and event['type'] == 'user':
            out.append(f'[요청] {content.strip()[:300]}')
        for item in content if isinstance(content, list) else []:
            if item.get('type') == 'text' and item.get('text', '').strip():
                out.append(f'[답] {item["text"].strip()}')
            elif item.get('type') == 'tool_use':
                out.append(f'[도구] {item.get("name")} {json.dumps(item.get("input"), ensure_ascii=False)[:200]}')
    elif event.get('type') == 'response_item':  # Codex
        p = event.get('payload') or {}
        if p.get('type') == 'message' and p.get('role') in ('assistant', 'user'):
            text = ' '.join(c.get('text', '') for c in p.get('content') or [] if isinstance(c, dict)).strip()
            if text:
                out.append(f'[{"답" if p["role"] == "assistant" else "요청"}] {text[:2000]}')
        elif p.get('type') in ('function_call', 'custom_tool_call'):
            out.append(f'[도구] {p.get("name")} {str(p.get("arguments") or p.get("input") or "")[:200]}')
    elif event.get('type') == 'USER_INPUT' and event.get('content'):  # AGY (Antigravity CLI)
        txt = str(event.get('content')).replace('<USER_REQUEST>', '').replace('</USER_REQUEST>', '').strip()
        if txt:
            out.append(f'[요청] {txt[:300]}')
    elif event.get('source') == 'MODEL':  # AGY (Antigravity CLI)
        for tc in event.get('tool_calls') or []:
            if isinstance(tc, dict) and tc.get('name'):
                out.append(f'[도구] {tc.get("name")} {json.dumps(tc.get("args"), ensure_ascii=False)[:200]}')
        txt = str(event.get('content') or '').strip()
        if txt and not txt.startswith('Created At:'):
            out.append(f'[답] {txt[:2000]}')
    return out


def follow(path, backlog=40):
    with open(path, encoding='utf-8', errors='replace') as f:
        lines = [x for line in f for x in readable(line)]
        for text in lines[-backlog:]:
            print(text, flush=True)
        print('--- 여기부터 새로 쌓이는 내용 (읽기 전용 · 창을 닫으면 끝) ---', flush=True)
        while True:
            line = f.readline()
            if not line:
                time.sleep(1)
                continue
            for text in readable(line):
                print(text, flush=True)


if __name__ == '__main__':
    if len(sys.argv) != 2 or not Path(sys.argv[1]).is_file():
        raise SystemExit(__doc__)
    try:
        follow(sys.argv[1])
    except KeyboardInterrupt:
        pass
