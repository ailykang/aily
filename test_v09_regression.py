"""Regression tests for 2026-11-30 real-usage issues (A~G requirements) and NL command routing."""
import json
import pathlib
import subprocess
import sys
import tempfile
import threading
import time
import types
import urllib.request
from unittest.mock import patch
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import aily_agent_v09 as agent
import aily_index_v05 as idx
import aily_local_ai_v04 as app
import aily_orch_v08 as orch
import mac_gateway_v04 as g

CAPTURED_MESSAGES = []


class FakeBackend(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send_json(self, obj):
        body = json.dumps(obj, ensure_ascii=False).encode('utf-8')
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self.send_json({'status': 'ok'})

    def do_POST(self):
        j = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        if self.path == '/tokenize':
            self.send_json({'tokens': list(range((len(j['content']) + 2) // 3))})
            return
        CAPTURED_MESSAGES.append(j['messages'])
        self.send_response(200)
        self.send_header('Content-Type', 'text/event-stream')
        self.end_headers()
        reply = '상세페이지 HTML·스킨·싱크 매핑 누락(노출 문제)을 우선 점검하며, 상품 삭제와 구분해 처리해야 합니다.'
        self.wfile.write(('data: ' + json.dumps({'choices': [{'delta': {'content': reply}}]}, ensure_ascii=False) + '\n\n').encode())
        self.wfile.write(('data: ' + json.dumps({'choices': [{'delta': {}, 'finish_reason': 'stop'}]}) + '\n\ndata: [DONE]\n\n').encode())
        self.wfile.flush()


def wait_job(jid, timeout=20):
    if isinstance(jid, dict):
        jid = jid['id']
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        s = app.poll(jid)
        if s['state'] != 'running':
            return s
        time.sleep(0.05)
    raise AssertionError('job timeout: ' + str(app.poll(jid)))


def main():
    # 0. Model distribution checks across real business questions.
    assert app.choose('키워드 추출: 사과, 배', 'auto') == 'fast'
    assert app.choose('안녕하세요 오늘 날씨 어때요?', 'auto') == 'normal'
    # 2026-12-03: questions with matching documents go to 4B, reference first, question and short-answer style last.
    assert app.choose('샘플상점 가격 인하 건 어떻게 됐지?', 'auto', False, True) == 'deep'
    assert app.choose('샘플상점 가격 인하 건 어떻게 됐지?', 'normal', False, True) == 'normal'
    assert app.choose('키워드 추출: 사과, 배', 'auto', False, True) == 'fast'
    msg = agent.compose_user_message('어떻게 됐지?', ['REF'])
    assert msg.index('REF') < msg.index('[질문] 어떻게 됐지?') < msg.index('[답변 방식]')
    assert agent.compose_user_message('안녕', []) == '안녕'
    assert agent.compose_user_message('자세히 알려줘', ['REF']).endswith(agent.DETAIL_STYLE)
    assert agent.compose_user_message('보고 메일 초안 써줘', ['REF']).endswith(agent.DRAFT_STYLE)
    assert agent.compose_user_message('보고 메일 써 주세요', ['REF']).endswith(agent.DRAFT_STYLE)
    # A draft gets its facts without file or code names; unfinished work is quoted under it.
    ref = '[색인 원문 · 기록]\n- 우측 하단에 `건너뛰기 →` 버튼을 추가했다. `css/a.css`\n- 경로: `D:\\작업\\폴더`\n- 예시 상점은 반영했다. 판매 채널는 미등록이다. 전체 배포하지 않았다.'
    msg = agent.compose_user_message('보고 메일 초안 써줘', [ref])
    assert '`건너뛰기 →` 버튼을 추가했다.' in msg and 'a.css' not in msg and '폴더' not in msg
    assert agent.draft_check('보고 메일 초안 써줘', [ref]).endswith('\n- 판매 채널는 미등록이다.\n- 전체 배포하지 않았다.') and not agent.draft_check('뭐 했어?', [ref])
    assert all(ref in agent.compose_user_message(x, [ref]) for x in ('뭐 했어?', '배포 파일 목록 작성해줘', '자세히 써줘'))
    assert agent.compose_user_message('분석', ['REF'], has_doc=True).startswith('분석')
    assert app.choose('회사 PC에 상품 싱크 프로그램이 있는데 sample-shop에 상세들이 실종 상태입니다. 어떤 방향으로 수정해야할까요?', 'auto') == 'deep'
    assert app.choose('https://reference-shop.example에선 뜨는데 https://sample-shop.example에서만 안뜨는데 상점 플랫폼에서 어떻게 수정해야하는걸까요?', 'auto') == 'deep'

    # Web chat hand-off requests that go to the talk room.
    for q in ('1. 경쟁업체보다 상시로 가격을 조정하고 싶습니다. 해결방안과 위임방안을 우선 계획해주세요.',
              '리뉴얼 시안을 짜고 싶은데 누구한테 뭘 맡길지 계획을 알려주세요', '@codex 테스트 돌려 줘', 'README 고치고 알아서 배당해 줘'):
        assert agent.is_talkroom_request(q), q
    for q in ('배당금 세금 계산해 줘', '코덱스에게 맡기지 말고 직접 답해', '위임장 양식 알려줘', 'DNS 점검 절차 알려줘',
              'Gemini로 인계해 줘.', 'GPT에게 분석 요청해 줘.'):
        assert not agent.is_talkroom_request(q), q

    assert agent.room_agents_rule({'codex': '코드 조사', 'ssh': '원격'}).endswith('- @codex: 코드 조사')
    assert '없음' in agent.room_agents_rule({}) and '- @agy:' in agent.room_agents_rule(None)
    plan_q = '리뉴얼 시안을 짜고 싶은데 누구한테 뭘 맡길지 계획을 알려주세요'
    assert all(k in agent.room_plan_hint(plan_q, direct=True) for k in ('@이름', '모름', '사용량은 아껴야', '맡긴 결과·미검증 Skill', '지어내지 말고', '범위는 필요한 파일'))
    assert agent.room_plan_hint(plan_q, direct=False) == '' and agent.room_plan_hint('DNS 점검 절차 알려줘', direct=True) == ''
    price_question='경쟁사 가격 추적 진행 상황을 정리해 줘'
    price_record='표본 의자 표시가 39,000원'
    assert agent.guard_room_price_answer(price_question, f'- **{price_record}**', [price_record]) == f'- **{price_record}**'
    for unsupported in ('표본 매장 4~8% 프리미엄 유지', '시범 모델 25만 원',
                        '3몰 공통 가격 추적 스크립트 실행 완료', '다른 의자 표시가 39,000원'):
        assert agent.guard_room_price_answer(price_question, unsupported, [price_record]).startswith('[미확인]')
    plan='동일 모델부터 확인한 뒤 승인 절차를 설계하겠습니다.'
    assert agent.guard_room_price_answer(price_question, plan, []) == plan

    # Natural language command routing checks.
    assert agent.classify_intent('Codex 통신해 줘.')['kind'] == 'delegate_ai'
    assert agent.classify_intent('Claude에게 넘겨 줘.') == {'kind': 'delegate_ai', 'target': 'claude', 'channel': 'cli'}
    assert agent.classify_intent('GPT에게 분석 요청해 줘.') == {'kind': 'delegate_ai', 'target': 'chatgpt_web', 'channel': 'web'}
    assert agent.classify_intent('Gemini로 인계해 줘.') == {'kind': 'delegate_ai', 'target': 'gemini', 'channel': 'cli'}
    assert agent.classify_intent('관제센터 확인해 줘.')['kind'] == 'hq_status'
    assert agent.classify_intent('전체적으로 제 작업에 대해 파악을하고 있나요')['kind'] == 'hq_status'
    assert agent.classify_intent('이 함수 전체 일 정리해줘') is None
    assert agent.classify_intent('demo-project 프로젝트 이어서 진행해 줘.')['kind'] == 'project_resume'
    assert agent.classify_intent('지금까지의 작업을 기억해 줘.')['kind'] == 'save_memory_cmd'
    # 2026-11-30 float room: a role assignment that only mentions Codex must not delegate to Codex.
    room = '해당부분을 수정하기 위해 가 진행하되 가 교차검장해주고 가 기록하세요 코덱스의 경우 3시 30분쯔음 돌아오니 기다려야합니다.'
    assert agent.classify_intent(room)['kind'] == 'save_memory_cmd'
    assert agent.classify_intent('코덱스는 3시 30분에 돌아오니 기다려야 합니다') is None
    assert agent.classify_intent('클로드가 교차검증 해주세요') is None
    assert agent.classify_intent('코덱스한테 이 수정안 확인 요청해 줘') == {'kind': 'delegate_ai', 'target': 'codex', 'channel': 'cli'}

    # 2026-12-03 review: asking about records saved the previous turn as a confirmed fact.
    for q in ('카드뉴스 성과는 어디에 기록해야 해?', '도메인 증거복구 결과는 어디에 기록해 뒀어?', '이번 작업 결과를 왜 기록하고 있어?',
              '이번 결정 내용 기록해 줘야 해?', '이번 작업 내용 기록하고 관리하는 방법 알려줘', '이거 기억해?'):
        assert agent.classify_intent(q) is None, q
    assert agent.classify_intent('기억에 저장된 내용 알려줘') == {'kind': 'list_memory_cmd'}
    for q in ('지금까지 기록한 내용을 기억에 저장해 줘', '이거 기억해', '기억에 기록: 여백은 20px', '기억에 잘 남겨 주세요', '방금 결론 저장해 줄래?',
              '이번 작업은 기록하고 다음 일 진행해 줘', '기억에 기록해 주세요', '기록해 둬'):
        assert agent.classify_intent(q) == {'kind': 'save_memory_cmd'}, q
    assert agent.classify_intent('코덱스에게 대기 중인 작업 넘겨줘')['kind'] == 'delegate_ai'
    assert agent.classify_intent('코덱스한테 수정 방법 물어봐 줘')['kind'] == 'delegate_ai'
    for q in ('클로드한테 물어보는 방법 알려줘', '코덱스에게 보낼 건은 대기해 줘', '이번 주 일정 알려줘'):
        assert agent.classify_intent(q) is None, q
    assert agent._extract_date_lines('12/3 회의\n12/30 마감\n2/3 정산\n2026-12-03-메모', ('12/3', '2026-12-03')) == ['12/3 회의', '2026-12-03-메모']
    assert agent._extract_date_lines('12/3 회의', ('2/3',)) == []

    # 2026-12-02: everyday words ("방법", "알려줘") must not pull project documents into unrelated questions.
    docs = [('샘플브랜드 카드뉴스 제작 규칙', '글자 크기와 여백 기준'), ('도메인 증거복구', '방법을 알려준다. 확인할 수 있는 항목'), ('가상 카드 앱', '타로 앱 상태')]
    rank = lambda q, **kw: [i for _, i in idx.rank_relevant(q, docs, **kw)]
    assert rank('샘플브랜드 카드 뉴스 규칙은 뭐야?') == [0] and rank('카드뉴스 규칙 알려줘') == [0]
    assert rank('김치찌개 맛있게 끓이는 방법을 알려줘') == [] and rank('안녕하세요') == []
    # A name that starts with an everyday word is still a name.
    for q, stem in (('우리아이앤씨 건은 어떻게 됐어?', '우리아이앤씨'), ('하나투어 건은?', '하나투어'), ('내일배움카드 신청', '내일배움카드'), ('제품 설명서 어디 있어?', '설명서')):
        assert stem in idx.query_stems(q) and '건은' not in idx.query_stems(q), q
    assert idx.query_stems('우리는 오늘까지 왜 이것을 설명해 주는 방법인가요? 그럼 내일은?') <= {'주는'}
    # A draft request is looked up by its topic, not by its recipient or format.
    assert idx.query_stems('샘플상점 가격 인하 진행 상황을 사용자에게 보고하는 메일 초안 써줘') == {'샘플상점', '가격', '인하'}
    assert idx.query_stems('샘플서비스 서버 이전 내용을 거래처에 보낼 이메일로 작성해 주세요.\n샘플브랜드 배포를 팀장님에게 전달할 문자 써줘') == {'샘플서비스', '서버', '이전', '샘플브랜드', '배포'}
    assert idx.query_stems('샘플브랜드 블로그에 올릴 글 써줘') >= {'샘플브랜드', '블로그'} and '초안' in idx.query_stems('답변 초안 기능은?')
    # An earlier topic stays for a follow-up but not for a new topic.
    assert rank('카드뉴스 규칙 알려줘\n그럼 다음은?', must='그럼 다음은?') == [0]
    assert rank('카드뉴스 규칙 알려줘\n김치찌개 끓이는 방법', must='김치찌개 끓이는 방법') == []
    assert [i for _, i in idx.rank_relevant('자동보고 주기가 몇 분이야?', [('자동보고 주기', '자동보고 주기는 30분 유지')])] == [0]

    # 2026-12-02: host Mac spec was hallucinated ("Apple M1/M2", "Big Sur") by the 1.7B model.
    for q in ('현재 당신이 구동되고 있는 맥의 사양을 알려줘', '@aily 맥미니 스펙 뭐야?', 'Mac mini 사양'):
        assert agent.classify_intent(q) == {'kind': 'mac_spec'}, q
    for q in ('이 맥락에서 의자 사양 알려줘', '맥북 사양 알려줘', '제품 사양을 알려줘', '맥 사양에 맞는 모델을 추천해줘'):
        assert agent.classify_intent(q) is None, q
    spec = agent.format_mac_spec({'mac': {'status': 'ok', 'metrics': {'cpu_model': 'Example CPU', 'os_version': '15.0', 'memory_bytes': 8 * 1024**3, 'swap_used_mib': 1325.25}}})
    assert 'Example CPU' in spec and '메모리 8GB' in spec and '스왑 사용 1325MiB' in spec
    assert '조회하지 못했습니다' in agent.format_mac_spec({'mac': {'status': 'offline'}})

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
        root = pathlib.Path(td)
        g.BASE = root / 'mac'
        (g.BASE / 'models').mkdir(parents=True)
        for m in g.MODELS.values():
            (g.BASE / 'models' / m).write_bytes(b'fake')
        backend_srv = ThreadingHTTPServer(('127.0.0.1', 0), FakeBackend)
        backend_port = backend_srv.server_port
        threading.Thread(target=backend_srv.serve_forever, daemon=True).start()
        g.BACKEND = f'http://127.0.0.1:{backend_port}'

        def fake_launch(args, **kwargs):
            return types.SimpleNamespace(pid=99999, poll=lambda: None, terminate=lambda: None, kill=lambda: None, wait=lambda timeout=None: 0)

        g.subprocess = types.SimpleNamespace(
            Popen=fake_launch,
            TimeoutExpired=subprocess.TimeoutExpired,
            check_output=subprocess.check_output,
            SubprocessError=subprocess.SubprocessError,
            DEVNULL=subprocess.DEVNULL,
        )
        (root / 'auth').mkdir()
        g.KEYFILE = root / 'auth' / 'key'
        g.KEY = 'a' * 48
        g.KEYFILE.write_text(g.KEY)
        gw = g.ThreadingHTTPServer(('127.0.0.1', 0), g.Handler)
        threading.Thread(target=gw.serve_forever, daemon=True).start()

        app.API = f'http://127.0.0.1:{gw.server_port}'
        app._PC.update(t=time.monotonic() + 10**9, up=False)  # use the fake gateway, not a live PC model
        app.KEYFILE = g.KEYFILE
        app.DB = app.old.DB = root / 'reg.sqlite3'
        orig_roots = list(app.old.ROOTS)
        app.old.ROOTS = [root]
        app.BASE = root / 'work'
        app.BASE.mkdir()
        control = root / 'control'
        control.mkdir()
        shop = root / 'sample-shop'
        shop.mkdir()
        (shop / 'HANDOFF.md').write_text('# 가상 상점 인계', encoding='utf-8')
        rules = control / 'RULES.md'
        rules.write_text('# 가상 관제 공통 규칙', encoding='utf-8')
        (control / 'RESUME.md').write_text(f'| sample-shop | {shop / "HANDOFF.md"} | 시험 |', encoding='utf-8')
        (control / 'PROJECTS.md').write_text('### sample-shop\n상세 영역 미표시 점검', encoding='utf-8')
        agent.CONTROL_DIR = orch.CONTROL_DIR = None
        assert agent.format_control_status(old_mod=app.old, orch_mod=orch, redact_fn=app.redact) == '관제센터 설정 안 됨'
        agent.CONTROL_DIR = orch.CONTROL_DIR = control
        app.init_db()
        try:
            cid = app.old.new_chat()

            # Case 1 & 2: Product detail missing vs deletion + reference-shop normal / sample-shop abnormal correction + HQ project context.
            q1 = '회사 PC에 상품 싱크 프로그램이 있는데 sample-shop에 상세들이 실종 상태입니다. 어떤 방향으로 수정해야할까요?'
            r1 = wait_job(app.start_job({'cid': cid, 'q': q1, 'mode': 'auto', 'context': 4096, 'threads': 2, 'output': 256}))
            assert r1['state'] == 'done' and r1['model'] == 'deep', r1
            sent1 = '\n'.join(m['content'] for m in CAPTURED_MESSAGES[-1])
            assert '상세 실종' in sent1 and '상품 삭제 요청과 구분' in sent1
            assert 'sample-shop' in sent1 and str(control / 'PROJECTS.md') in sent1

            q2 = '아, 이제보니 원래 상점 플랫폼 기반 사이트였구요, https://reference-shop.example에선 뜨는데 추후 기획이 바뀐 https://sample-shop.example에서만 안뜨는데 상점 플랫폼에서 어떻게 수정해야하는걸까요?'
            r2 = wait_job(app.start_job({'cid': cid, 'q': q2, 'mode': 'auto', 'context': 4096, 'threads': 2, 'output': 256}))
            assert r2['state'] == 'done' and r2['model'] == 'deep', r2
            sent2 = '\n'.join(m['content'] for m in CAPTURED_MESSAGES[-1])
            assert '최신 사용자 정정 사실' in sent2 and 'reference-shop.example' in sent2 and 'sample-shop.example' in sent2

            # Case 3 & 6 & 7: "지피티" -> ChatGPT recognition, unlinked web status honesty, HQ rules included in handoff packet.
            q3 = '그럼 제 지피티에 통신해서 해당 부분을 수정할수 있나요?'
            r3 = wait_job(app.start_job({'cid': cid, 'q': q3, 'mode': 'auto', 'context': 4096, 'threads': 2, 'output': 256}))
            assert r3['state'] == 'done', r3
            assert 'ChatGPT' in r3['answer'] and '미연결' in r3['answer'] and '지능형 프로세서 통신 시스템' not in r3['answer']
            assert str(rules) in r3['answer'] and '가상 관제 공통 규칙' in r3['answer'] and '사전 승인 없이 실행하지 마세요' in r3['answer']

            # CLI hand-offs from the web chat go to the room queue.
            q4 = 'codex 통신해주세요.'
            talk_sent = []
            def send_to_room(q):
                talk_sent.append(q)
                return '톡방으로 넘겼습니다'
            with patch.object(app, 'to_talkroom', send_to_room):
                r4 = wait_job(app.start_job({'cid': cid, 'q': q4, 'mode': 'auto', 'context': 4096, 'threads': 2, 'output': 256}))
            assert r4['state'] == 'done' and r4['answer'] == '톡방으로 넘겼습니다' and talk_sent == [q4], r4

            # Case 5: Self-awareness of learning and actual tools.
            q5 = '제가 당신을 다른 AI처럼 잘 다루려면 학습을 시켜야하죠?'
            r5 = wait_job(app.start_job({'cid': cid, 'q': q5, 'mode': 'auto', 'context': 4096, 'threads': 2, 'output': 256}))
            assert r5['state'] == 'done', r5
            assert '재학습' in r5['answer'] and '장기 기억' in r5['answer'] and 'Skills' in r5['answer'] and '승인 기반 실행' in r5['answer']

            # Case 6 (strict): When external CLIs are missing, never claim connected/executed.
            orig_detect = orch.detect_providers
            try:
                orch.detect_providers = lambda check_auth=False: {
                    k: {'installed': False, 'authenticated': False, 'callable': False, 'available': False, 'usage': 'UNKNOWN', 'path': None}
                    for k in ('codex', 'claude', 'gemini')
                }
                with patch.object(app, 'to_talkroom', send_to_room):
                    r6 = wait_job(app.start_job({'cid': cid, 'q': 'Claude에게 넘겨 줘.', 'mode': 'auto', 'context': 4096, 'threads': 2, 'output': 256}))
                assert r6['state'] == 'done' and talk_sent[-1] == 'Claude에게 넘겨 줘.' and '실행 완료' not in r6['answer'], r6
            finally:
                orch.detect_providers = orig_detect

            # Project isolation tests (P1): demo-project vs sample-shop vs legal_private must never leak across prompts or external delegation.
            with app.old.connect() as c:
                c.execute('INSERT INTO v04_memory(title,content,created) VALUES(?,?,?)', ('demo-project 내부 급여 규칙', 'DEMO-INTERNAL-TEST-991 demo-project 전용', time.time()))
                c.execute('INSERT INTO v04_memory(title,content,created) VALUES(?,?,?)', ('sample-shop 스킨 메모', 'SAMPLE-INTERNAL-TEST-772 sample-shop 전용', time.time()))
            cid_iso = app.old.new_chat()
            wait_job(app.start_job({'cid': cid_iso, 'q': 'sample-shop 상세 스킨 점검해줘', 'mode': 'auto', 'context': 4096, 'threads': 2, 'output': 128}))
            shop_prompt = '\n'.join(m['content'] for m in CAPTURED_MESSAGES[-1])
            assert 'SAMPLE-INTERNAL-TEST-772' in shop_prompt
            assert 'DEMO-INTERNAL-TEST-991' not in shop_prompt

            demo_cid = app.old.new_chat()
            wait_job(app.start_job({'cid': demo_cid, 'q': 'demo-project demo-ticket-186 점검해줘', 'mode': 'auto', 'context': 4096, 'threads': 2, 'output': 128}))
            demo_prompt = '\n'.join(m['content'] for m in CAPTURED_MESSAGES[-1])
            assert 'DEMO-INTERNAL-TEST-991' in demo_prompt
            assert 'SAMPLE-INTERNAL-TEST-772' not in demo_prompt

            r_legal = wait_job(app.start_job({'cid': demo_cid, 'q': '소송 판결문 추심금 정리해서 Codex 통신해 줘.', 'mode': 'auto'}))
            assert r_legal['state'] == 'error' and '차단' in r_legal['detail'], r_legal

            # NL command: "관제센터 확인해 줘." & "지금까지의 작업을 기억해 줘."
            control_result = wait_job(app.start_job({'cid': cid, 'q': '관제센터 확인해 줘.', 'mode': 'auto'}))
            assert str(control) in control_result['answer'] and 'RESUME.md' in control_result['answer'], control_result
            r_mem = wait_job(app.start_job({'cid': cid, 'q': '지금까지의 작업을 기억해 줘.', 'mode': 'auto'}))
            assert '장기 기억' in r_mem['answer'] and len(app.memory_rows()) >= 1, r_mem
        finally:
            app.old.ROOTS = orig_roots
            gw.shutdown()
            gw.server_close()

    print('통과: 2026-11-30 7대 회귀 테스트(상세실종vs삭제, 가상 상점 정정, 지피티=ChatGPT, Codex 위임, 자기인식, 미연결 정직성, 관제규칙 전달) 및 모델분배·NL명령 검증')


if __name__ == '__main__':
    with patch.object(orch, '_find_cli_path', return_value=None):
        main()
