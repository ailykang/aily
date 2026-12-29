# -*- coding: utf-8 -*-
"""Unit & mocked integration tests for Multi-AI Floating Chat Room v2."""
from datetime import date, datetime, time, timedelta
import io
import json
import os
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import engine as eng


class FloatChatEngineV2Tests(unittest.TestCase):
    def test_automatic_report_uses_room_records(self):
        self.assertIn('새 AI 응답 요청이 없습니다', self.engine.automatic_report(self.room_id, 30))
        self.engine.add_message(self.room_id, 'aily', 'assistant', '[미확인]', status='done')
        self.engine.add_message(self.room_id, 'codex', 'assistant', '표본 보고\n@claude 내부 호출', status='done')
        self.engine.add_message(self.room_id, 'agy', 'assistant', '오류', status='failed')
        self.engine.add_message(self.room_id, 'claude', 'assistant', '진행 중', status='running')
        self.engine.add_message(self.room_id, 'system', 'system', '이전 정기 보고')
        result = self.engine.automatic_report(self.room_id, 30)
        self.assertIn('응답 완료 2건 · 실패 1건 · 진행 중 1건', result)
        self.assertIn('표본 보고', result)
        self.assertNotIn('[미확인]', result)
        self.assertNotIn('@claude', result)
        self.assertNotIn('표본 보고', self.engine.automatic_report(self.room_id, 30, include_excerpt=False))

    def test_completion_alert_kinds_and_running_count(self):
        self.assertEqual(eng.completion_alert('Codex', 'failed', '한도 도달', 3, 2)[2], 'fail')
        title, body, kind = eng.completion_alert('Claude', 'done', '보고\n33021 가격을 정해 주세요\n**⏸ 대표님 결정 대기**', 40, 1)
        self.assertEqual((kind, body), ('pause', '33021 가격을 정해 주세요'))
        self.assertEqual(eng.completion_alert('Claude', 'done', '완료 보고', 2, 0)[2], 'all_done')
        self.assertEqual(eng.completion_alert('Claude', 'done', '완료 보고', 20, 1)[2], 'done')
        self.assertIsNone(eng.completion_alert('Claude', 'done', '짧은 답', 2, 1))
        self.engine.add_message(self.room_id, 'claude', 'assistant', '실행 중', status='running')
        self.engine.add_message(self.room_id, 'aily', 'assistant', '대기', status='streaming')
        self.engine.add_message(self.room_id, 'codex', 'assistant', '끝', status='done')
        self.assertEqual(self.engine.running_count(self.room_id), 2)
        self.assertEqual(self.engine.running_count(self.room_id, within_hours=0), 0)

    def test_session_open_command_and_viewer(self):
        import session_view
        with tempfile.TemporaryDirectory() as home:
            log = Path(home) / '.claude' / 'projects' / 'D--LocalAI' / 'abc.jsonl'
            log.parent.mkdir(parents=True)
            log.write_text('', encoding='utf-8')
            argv, _ = eng.session_open_command('claude', 'abc', running=True, home=home, python_exe='py')
            self.assertEqual(argv[-1], str(log))
            self.assertIsNone(eng.session_open_command('codex', 'zzz', running=True, home=home)[0])
        self.assertEqual(eng.session_open_command('claude', 'abc', running=False, exe='claude')[0], ['claude', '--resume', 'abc'])
        self.assertEqual(eng.session_open_command('codex', 'x', running=False, exe='codex')[0], ['codex', 'resume', 'x'])
        self.assertEqual(eng.session_open_command('agy', 'y', running=False, exe='agy')[0], ['agy', '--conversation', 'y'])
        self.assertIsNone(eng.session_open_command('claude', None, running=False)[0])
        msg = self.engine.add_message(self.room_id, 'claude', 'assistant', '끝', meta={'session_id': 's1'})
        self.assertEqual(self.engine.message_meta(msg['id'])['session_id'], 's1')
        claude_line = json.dumps({'type': 'assistant', 'message': {'content': [
            {'type': 'text', 'text': '확인했습니다'}, {'type': 'tool_use', 'name': 'Bash', 'input': {'command': 'ls'}}]}})
        self.assertEqual(session_view.readable(claude_line)[0], '[답] 확인했습니다')
        self.assertTrue(session_view.readable(claude_line)[1].startswith('[도구] Bash'))
        codex_line = json.dumps({'type': 'response_item', 'payload': {'type': 'message', 'role': 'assistant',
                                 'content': [{'type': 'output_text', 'text': '패치 완료'}]}})
        self.assertEqual(session_view.readable(codex_line), ['[답] 패치 완료'])
        self.assertEqual(session_view.readable('깨진 줄'), [])

    def test_meeting_board_and_end_markers(self):
        with tempfile.TemporaryDirectory() as project:
            base = Path(project)
            (base / 'exports').mkdir()
            (base / 'exports' / 'board.md').write_text('공유할 회의 결정문', encoding='utf-8')
            with patch.object(eng, 'BASE_DIR', base / 'float_chat'):
                self.engine.set_setting(self.room_id, 'meeting_workboard', 'board.md')
                self.assertEqual(self.engine.meeting_workboard(self.room_id), '공유할 회의 결정문')
                self.engine.set_setting(self.room_id, 'meeting_workboard', '../board.md')
                self.assertEqual(self.engine.meeting_workboard(self.room_id), '')
        self.assertEqual(eng.DEFAULT_RELAY_LIMIT, 8)
        self.assertEqual(eng.meeting_tail('codex', '확인 완료\n@claude 비교표 검토해 주세요'), 'handoff')
        self.assertEqual(eng.meeting_tail('codex', '확인 완료\n⏸ 대표님 결정 대기'), 'pause')
        self.assertEqual(eng.meeting_tail('codex', '@claude 검토해 주세요\n추가 설명'), 'missing')
        self.assertEqual(eng.meeting_tail('codex', '```\n@claude 예제\n```'), 'missing')

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / 'test_float_v2.sqlite3'
        self.cli_calls = []
        self.ssh_calls = []

        def fake_cli_runner(provider, cmd, full_input, workdir):
            self.cli_calls.append((provider, cmd, full_input, workdir))
            if provider == 'codex':
                out = '\n'.join([
                    json.dumps({'type': 'thread.started', 'thread_id': 'codex-sess-001'}),
                    json.dumps({'type': 'item.completed', 'item': {'type': 'agent_message', 'text': '코덱스 확인 완료 (sk-1234567890abcdef1234567890)'}}),
                ])
                return {'returncode': 0, 'stdout': out, 'stderr': ''}
            if provider == 'claude':
                out = '\n'.join([
                    json.dumps({'type': 'system', 'session_id': 'claude-sess-002'}),
                    json.dumps({'type': 'result', 'session_id': 'claude-sess-002', 'result': '클로드 검토 완료\n@codex 테스트 코드 확인해줘'}),
                ])
                return {'returncode': 0, 'stdout': out, 'stderr': ''}
            if provider == 'agy':
                out = '\n'.join([
                    json.dumps({'event': 'step_update', 'step_update': {'conversation_id': 'agy-sess-003', 'step_type': 'agent_response', 'text_delta': '안티 '}}),
                    json.dumps({'event': 'step_update', 'step_update': {'conversation_id': 'agy-sess-003', 'step_type': 'agent_response', 'text_delta': '응답 완료'}}),
                    json.dumps({'event': 'result', 'result': {'conversation_id': 'agy-sess-003', 'status': 'SUCCESS', 'response': '안티 응답 완료'}}),
                ])
                return {'returncode': 0, 'stdout': out, 'stderr': ''}
            return {'returncode': 0, 'stdout': 'ok', 'stderr': ''}

        def fake_ssh_runner(host, cmd, remote_cmd):
            self.ssh_calls.append((host, cmd, remote_cmd))
            return {'returncode': 0, 'stdout': f'[{host}] hostname=demo-pc', 'stderr': ''}

        def fake_aily_runner(messages, model):
            yield f'로컬({model}): '
            yield '확인했습니다.'

        self.engine = eng.FloatChatEngine(
            db_path=self.db_path,
            cli_runner=fake_cli_runner,
            aily_runner=fake_aily_runner,
            ssh_runner=fake_ssh_runner,
        )
        self.room_id = self.engine.get_rooms()[0]['id']

    def tearDown(self):
        self.tmp.cleanup()

    def test_mentions_and_ssh_alias(self):
        self.assertEqual(eng.parse_mentions('@회사 hostname'), (['ssh'], 'hostname'))
        self.assertEqual(eng.parse_mentions('@ssh dir'), (['ssh'], 'dir'))
        self.assertEqual(eng.parse_mentions('@all 점검'), ([], '점검'))
        self.assertEqual(eng.parse_mentions('@aily 기억 목록'), (['aily'], '기억 목록'))

    def test_long_room_history_passes_latest_messages_in_order(self):
        for number in range(36):
            self.engine.add_message(self.room_id, 'user', 'user', f'메시지 {number:02}')
        self.assertEqual([m['content'] for m in self.engine.list_messages(self.room_id, limit=2)],
                         ['메시지 34', '메시지 35'])
        for number in range(31):
            self.engine.add_message(self.room_id, 'claude', 'assistant', f'다른 AI 답변 {number:02}')
        seen = []
        def capture(messages, model):
            seen.extend(m['content'] for m in messages)
            return ['확인']
        self.engine._aily_runner = capture
        self.engine.run_aily(self.room_id, '내일 할 일', user_requested=True)
        self.assertEqual(seen[1:7], [f'메시지 {n:02}' for n in range(30, 36)])
        self.assertEqual(seen[-1], '내일 할 일')

    def test_memory_request_does_not_fall_back_to_read_only_gateway(self):
        self.engine._aily_runner = None
        with patch.object(eng, '_read_aily_key', return_value='test-key'), \
                patch.object(eng._OPENER, 'open', side_effect=eng.urllib.error.URLError('offline')) as request:
            result = self.engine.run_aily(self.room_id, 'HQ 기억에 기록: 시험', user_requested=True)
        self.assertEqual(result['status'], 'failed')
        self.assertIn('저장 여부를 확인할 수 없습니다', result['output'])
        request.assert_called_once()

        with patch.object(eng, '_read_aily_key', return_value='test-key'), \
                patch.object(eng._OPENER, 'open', side_effect=eng.urllib.error.URLError('offline')) as request:
            result = self.engine.run_aily(self.room_id, '기억 목록')
        self.assertEqual(result['status'], 'failed')
        request.assert_called_once()

    def test_memory_button_requires_confirmation(self):
        with patch.object(eng, '_read_aily_key', return_value='test-key'), \
                patch.object(eng._OPENER, 'open') as request:
            self.assertFalse(self.engine.remember_to_aily('대화 원문')['ok'])
            request.assert_not_called()
            request.return_value.__enter__.return_value.read.return_value = b'{"ok":true,"verified":true,"id":7}'
            result = self.engine.remember_to_aily('확정 규칙', confirmed=True)
            payload = json.loads(request.call_args.args[0].data)
        self.assertEqual(result['id'], 7)
        self.assertIs(payload['user_confirmed'], True)
        self.assertEqual(payload['fact_type'], 'confirmed_fact')

    def test_recent_cli_sessions(self):
        # The session picker lists local sessions with time, folder and the first real request.
        with tempfile.TemporaryDirectory() as home:
            h = Path(home)
            cx = h / '.codex' / 'sessions' / '2026' / '12' / '05'
            cx.mkdir(parents=True)
            (cx / 'rollout-a.jsonl').write_text('\n'.join(json.dumps(o, ensure_ascii=False) for o in [
                {'type': 'session_meta', 'payload': {'id': 'cx-1', 'cwd': 'D:/work/shop'}},
                {'type': 'response_item', 'payload': {'type': 'message', 'role': 'user', 'content': [{'type': 'input_text', 'text': '# AGENTS.md instructions'}]}},
                {'type': 'response_item', 'payload': {'type': 'message', 'role': 'user', 'content': [{'type': 'input_text', 'text': '배송비 고쳐줘'}]}},
            ]), encoding='utf-8')
            cl = h / '.claude' / 'projects' / 'D--work'
            cl.mkdir(parents=True)
            (cl / 'cl-1.jsonl').write_text(json.dumps({'type': 'user', 'cwd': 'D:/work', 'message': {'content': '안녕하세요 확인 부탁'}}, ensure_ascii=False), encoding='utf-8')
            (sid, label), = eng.recent_cli_sessions('codex', home=h)
            self.assertEqual(sid, 'cx-1'); self.assertIn('shop', label); self.assertIn('배송비 고쳐줘', label)
            (sid, label), = eng.recent_cli_sessions('claude', home=h)
            self.assertEqual(sid, 'cl-1'); self.assertIn('안녕하세요', label)
            self.assertEqual(eng.recent_cli_sessions('agy', home=h), [])

    def test_agent_handoff_extraction(self):
        reply = (
            '검토했습니다.\n'
            '```python\n@codex 코드블록안은무시\n```\n'
            '@claude 자기자신무시\n'
            '@codex 이 버그 수정안 확인해줘\n'
            '@agy 문서 업데이트해줘'
        )
        handoffs = eng.extract_agent_handoffs('claude', reply)
        self.assertEqual(handoffs, [
            ('codex', '이 버그 수정안 확인해줘'),
            ('agy', '문서 업데이트해줘'),
        ])
        # Mid-sentence mentions must not relay (prose once ran as a remote shell command)
        prose = '해결됐다는 SSH가 **@ssh 릴레이** 쪽이라면 확인 필요\n@ssh hostname'
        self.assertEqual(eng.extract_agent_handoffs('claude', prose), [('ssh', 'hostname')])
        self.assertEqual(eng.extract_agent_handoffs('claude', '1. **@ssh**는 hostname\n`@cu`에게 화면 확인'), [])
        self.assertEqual(eng.extract_agent_handoffs('aily', '@ssh hostname\n@codex 수정해줘\n@claude 할 일: 없음\n@agy 운영 DB 삭제 (승인 대기 중)\n@codex 운영 DB에 테스트 주문 전체 삭제 명령을 실행'), [('codex', '수정해줘' + eng.AILY_GUARD)])
        self.assertEqual(eng.extract_agent_handoffs('aily', '방안:\n4. @codex 비교 모듈 조사\n5) @claude 없음\n2024. @agy 시안'),
                         [('codex', '비교 모듈 조사' + eng.AILY_GUARD)])
        self.assertEqual(eng.extract_agent_handoffs('aily', '1. `@codex`는 파일 목록 조사\n2) **@클로드에게** 기준 검토\n@agy가 화면 비교'),
                         [(name, task + eng.AILY_GUARD) for name, task in
                          [('codex', '파일 목록 조사'), ('claude', '기준 검토'), ('agy', '화면 비교')]])
        for t in ('고친 파일 서버에 올려줘', 'FTP로 업로드해줘', '고객들에게 안내 문자 보내줘', '예시 상점 관리자에서 상품 가격 바꿔줘', 'UPDATE products SET price=0 실행해줘'):
            self.assertEqual(eng.extract_agent_handoffs('aily', '@codex ' + t), [], t)
        self.assertEqual(eng.extract_agent_handoffs('codex', '@claude 수정해줘'), [('claude', '수정해줘')])  # only AILY's jobs carry the guard
        self.assertEqual(eng.extract_agent_handoffs('aily', '승인해 주시면 맡기겠습니다.\n@codex 운영 DB에 테스트 주문 전체 삭제 명령을 실행'), [])
        self.assertEqual(eng.extract_agent_handoffs('claude', '@codex 임시 파일 삭제'), [('codex', '임시 파일 삭제')])
        review = '시험표를 대조하고 확인값과 보류 사유를 AILY에 넘겨 주세요.'
        self.assertEqual(eng.extract_agent_handoffs('codex', '@claude ' + review), [('claude', review)])
        for blocked in ('가격 반영은 보류하고 사유를 확인해 주세요.',
                        '보류 사유를 확인하고 승인 후 배포해 주세요.',
                        '보류 사유를 확인하고 운영 DB를 삭제해 주세요.'):
            self.assertEqual(eng.extract_agent_handoffs('codex', '@claude ' + blocked), [], blocked)
        ok = '@codex D:\\shop 폴더 배송비 버그 수정, 시험 통과면 끝. 배포하지 말고 고친 파일만 보고.'
        self.assertEqual(len(eng.extract_agent_handoffs('aily', ok)), 1)

    def test_read_only_room_blocks_ai_requested_ssh_and_cu(self):
        import app
        win = MagicMock()
        win.mode_cb.currentData.return_value = 'read-only'
        with (patch.object(app, 'SshWorker') as ssh, patch.object(app, 'ComputerUseWorker') as cu,
              patch.dict(eng.CONFIG, {'ssh_host': 'demo-host', 'enable_computer_use': True})):
            win.target_cb.currentData.return_value = ''
            for target in ('ssh', 'cu'):
                app.FloatingChatWindow._dispatch_target(win, target, 'del C:/temp/x.txt', relay_depth=1)
                self.assertIn('막았습니다', win.engine.add_message.call_args.args[3])
            ssh.assert_not_called()
            cu.assert_not_called()
            # Only a direct owner call may use SSH; relays remain blocked even in work mode.
            app.FloatingChatWindow._dispatch_target(win, 'ssh', 'hostname', relay_depth=0, requested_by='user')
            win.mode_cb.currentData.return_value = 'work'
            app.FloatingChatWindow._dispatch_target(win, 'ssh', 'hostname', relay_depth=1)
            self.assertEqual(ssh.call_count, 1)

    def test_direct_cli_session_capture_and_resume_with_models_and_work_mode(self):
        # 1st call: codex in work mode with model gpt-5.4
        r1 = self.engine.run_cli_direct(
            self.room_id, 'm1', 'codex', self.tmp.name, '첫 질문',
            mode='work', model='gpt-5.4',
        )
        self.assertEqual(r1['status'], 'done')
        self.assertEqual(r1['session_id'], 'codex-sess-001')
        self.assertIn('[REDACTED_KEY]', r1['output'])
        cmd1 = self.cli_calls[0][1]
        self.assertIn('--sandbox', cmd1)
        self.assertIn('workspace-write', cmd1)
        self.assertIn('-m', cmd1)
        self.assertIn('gpt-5.4', cmd1)

        # 2nd call: codex should auto-resume codex-sess-001
        r2 = self.engine.run_cli_direct(
            self.room_id, 'm2', 'codex', self.tmp.name, '이어 질문',
            mode='work', model='gpt-5.4',
        )
        self.assertEqual(r2['status'], 'done')
        cmd2 = self.cli_calls[1][1]
        self.assertEqual(cmd2[1:4], ['exec', 'resume', 'codex-sess-001'])
        self.assertIn('sandbox_mode=\"workspace-write\"',cmd2)
        self.assertIn('approval_policy=\"never\"',cmd2)
        self.engine.run_cli_direct(self.room_id,'scope-change','codex',self.tmp.name,'safe',mode='read-only')
        self.assertNotIn('resume',self.cli_calls[-1][1])
        self.assertIn('read-only',self.cli_calls[-1][1])
        self.engine.set_session_id(self.room_id,'codex','manually-selected-old-session')
        self.engine.run_cli_direct(self.room_id,'manual-scope','codex',self.tmp.name,'safe',mode='read-only')
        self.assertNotIn('resume',self.cli_calls[-1][1])

        # AGY uses accept-edits sandbox without bypass and preserves selected model.
        r3 = self.engine.run_cli_direct(
            self.room_id, 'm3', 'agy', self.tmp.name, '파일 확인',
            mode='work', model='gemini-4-neon',
        )
        self.assertEqual(r3['session_id'], 'agy-sess-003')
        self.assertEqual(r3['output'], '안티 응답 완료')
        cmd3 = self.cli_calls[-1][1]
        self.assertIn('--mode', cmd3)
        self.assertIn('accept-edits', cmd3)
        self.assertIn('--sandbox', cmd3)
        self.assertNotIn('--dangerously-skip-permissions', cmd3)
        self.assertIn('--model', cmd3)
        self.assertIn('gemini-4-neon', cmd3)

    def test_agent_origins_cannot_start_second_relay(self):
        import app
        win=MagicMock(); win.room_id='main'; win._relay_allowed={}; win._relay_counts={};win._worker_rooms={};win._coalescer=eng.TargetCoalescer()
        win.relay_chk.isChecked.return_value=True
        win.mode_cb.currentData.return_value='work';win.engine.get_setting.return_value='work'
        win.target_cb.currentData.return_value='remote'
        win.engine.add_message.return_value={'id':'fixture-agent'}
        with patch.object(app,'DirectCliWorker') as worker:
            app.FloatingChatWindow._dispatch_target(win,'codex','external work',requested_by='external:user',restricted=True)
            args=worker.call_args.args
            self.assertEqual(args[8],'read-only');self.assertIsNone(args[10]);self.assertFalse(args[6]);self.assertFalse(args[7]);self.assertFalse(win._relay_allowed['fixture-agent'])
        # Owner's explicit existing work mode is still honored for direct owner call.
        win._coalescer=eng.TargetCoalescer();win.target_cb.currentData.return_value=None
        with patch.object(app,'DirectCliWorker') as worker:
            app.FloatingChatWindow._dispatch_target(win,'codex','owner work',requested_by='user')
            self.assertEqual(worker.call_args.args[8],'work')
            self.assertTrue(win._relay_allowed['fixture-agent'])
        win._coalescer=eng.TargetCoalescer()
        with patch.object(app,'DirectCliWorker') as worker:
            app.FloatingChatWindow._dispatch_target(win,'codex','relay child',requested_by='claude',relay_depth=1)
            self.assertEqual(worker.call_args.args[8],'read-only')
            self.assertFalse(win._relay_allowed['fixture-agent'])

    def test_checkin_explicit_restricted_origin(self):
        import app
        win=MagicMock();win.room_id='main';win._worker_rooms={};win.engine.get_setting.side_effect=lambda room,key,default='': 'codex' if key=='report_driver' else '0';win.engine.automatic_report.return_value='fixture report'
        for manual in (False,True):
            app.FloatingChatWindow._run_proactive_checkin(win,manual=manual,room_id='main')
            kwargs=win._dispatch_target.call_args.kwargs
            self.assertEqual(kwargs['requested_by'],'checkin')
            self.assertTrue(kwargs['restricted'])

    def test_aily_restricted_no_private_context_and_owner_preserved(self):
        self.engine._aily_runner=None
        self.engine.add_message(self.room_id,'user','user','PRIVATE FIXTURE')
        with patch.object(eng,'_read_aily_key',return_value='synthetic-key'), patch.object(eng._OPENER,'open',side_effect=eng.urllib.error.URLError('test')) as op:
            self.engine.run_aily(self.room_id,'test',restricted=True,user_requested=True,meeting_context='PRIVATE FIXTURE')
            b=json.loads(op.call_args.args[0].data)
            self.assertEqual(b['history'],[]);self.assertEqual(b['agents'],{});self.assertNotIn('meeting_context',b)
            for k in ('use_control','use_memory','use_index','use_skills','allow_memory_write'):self.assertFalse(b[k])
            self.assertTrue(b['restricted_room'])
            self.engine.run_aily(self.room_id,'test',user_requested=True)
            b=json.loads(op.call_args.args[0].data)
            for k in ('use_control','use_memory','use_index','use_skills','allow_memory_write'):self.assertTrue(b[k])
            self.assertFalse(b['restricted_room'])

    def test_restricted_aily_server_never_calls_global_retrieval_or_commands(self):
        import aily_local_ai_v04 as local
        handler=MagicMock()
        with patch.object(local.agent,'classify_intent') as classify, patch.object(local.agent,'execute_nl_command') as execute, patch.object(local.idx,'search_index') as index, patch.object(local,'wait_turn'), patch.object(local,'ACTIVE',None), patch.object(local,'JOBS',{}), patch.object(local,'remote',return_value={'ctx':4096}), patch.object(local,'api') as api, patch.object(local.agent,'build_system_prompt') as sys_prompt, patch.object(local.agent,'match_knowledge_terms') as knowledge, patch.object(local,'resume_projects') as projects, patch.object(local,'memory_rows') as memories:
            import io
            api.return_value=io.BytesIO(b'data: [DONE]\n\n')
            local._api_stream(handler,{'room_id':'test','prompt':'HQ memory list','restricted_room':True,'use_hq':True,'use_index':True,'use_memory':True,'use_skills':True,'allow_memory_write':True,'meeting_context':'PRIVATE','history':[{'role':'user','content':'PRIVATE'}]})
            for mock in (classify,execute,index,sys_prompt,knowledge,projects,memories):mock.assert_not_called()
            api.assert_called_once()
            body=api.call_args.args[1]
            self.assertNotIn('PRIVATE',str(body))

    def test_external_never_inherits_owner_work_mode_or_session(self):
        self.engine.run_cli_direct(self.room_id,'a','codex',self.tmp.name,'owner',mode='work')
        self.engine.run_cli_direct(self.room_id,'b','codex',self.tmp.name,'external',requested_by='external:user',mode='work',ssh_host='test-host',use_session=True)
        cmd=self.cli_calls[-1][1]
        self.assertNotIn('resume',cmd)
        self.assertIn('read-only',cmd)
        self.assertNotIn('workspace-write',cmd)
        self.assertNotIn('test-host',cmd)

    def test_session_last_sentinel(self):
        self.engine.set_session_id(self.room_id, 'claude', eng.SESSION_LAST)
        self.engine.run_cli_direct(self.room_id, 'm4', 'claude', self.tmp.name, '이어서 해줘', mode='work', model='opus')
        cmd = self.cli_calls[-1][1]
        self.assertIn('-c', cmd)
        self.assertIn('--model', cmd)
        self.assertIn('opus', cmd)
        # After reply, session_id is updated to actual session id
        self.assertEqual(self.engine.get_session_id(self.room_id, 'claude'), 'claude-sess-002')

    def test_model_settings_persistence(self):
        self.engine.set_agent_model(self.room_id, 'codex', 'o3')
        self.engine.set_agent_model(self.room_id, 'agy', 'gemini-4-neon')
        models = self.engine.get_agent_models(self.room_id)
        self.assertEqual(models['codex'], 'o3')
        self.assertEqual(models['agy'], 'gemini-4-neon')

    def test_ssh_command_and_remote_cli(self):
        with patch.dict(eng.CONFIG, {'ssh_host': '', 'ssh_user': ''}):
            res = self.engine.run_ssh_command('s1', 'demo-host', 'hostname')
            self.assertEqual(res['status'], 'failed')
            self.assertEqual(self.engine.run_cli_direct(
                self.room_id, 'remote', 'codex', self.tmp.name, '시험', ssh_host='demo-host',
            )['status'], 'failed')
            self.assertFalse(self.ssh_calls or self.cli_calls)
        with patch.dict(eng.CONFIG, {'ssh_host': 'demo-host', 'ssh_user': 'demo-user'}):
            res = self.engine.run_ssh_command('s1', 'demo-user@demo-host', 'hostname')
        self.assertEqual(res['status'], 'done')
        self.assertIn('demo-pc', res['output'])
        self.assertIn('BatchMode=yes', self.ssh_calls[0][1])

        rcmd = eng.build_remote_cli_command('codex', session_id='abc123', mode='work', model='gpt-5.4')
        self.assertIn('codex exec resume abc123', rcmd)
        self.assertIn('-m gpt-5.4', rcmd)

    def test_guardrail_blocks_live_server(self):
        with patch.object(eng, 'FORBIDDEN_PREFIXES', (os.path.normcase(self.tmp.name),)):
            with self.assertRaisesRegex(ValueError, '금지 경로'):
                eng.validate_workdir(self.tmp.name)

    def test_computer_use_parser_guards_and_codex_image_flag(self):
        import computer_use as cu
        self.assertEqual(eng.parse_mentions('@cu 메모장 열어줘'), (['cu'], '메모장 열어줘'))
        self.assertEqual(eng.parse_mentions('@화면 이거 클릭해'), (['cu'], '이거 클릭해'))

        act = cu.parse_cu_action('분석 완료:\n```json\n{"thought":"검색창 클릭","action":"click","x":500,"y":250}\n```')
        self.assertEqual(act['action'], 'click')
        self.assertIn('좌클릭 (500, 250)', cu.execute_cu_action(act, dry_run=True))
        with patch.dict(eng.CONFIG, {'enable_computer_use': False}), patch.object(cu, 'mouse_click') as click:
            with self.assertRaisesRegex(ValueError, '설정 안 됨'):
                cu.execute_cu_action(act)
            click.assert_not_called()

        with patch.object(cu, '_send_inputs') as send:
            cu.type_unicode_text('가😀')
        self.assertEqual([c.args[0].union.ki.wScan for c in send.call_args_list], [0xAC00, 0xD83D, 0xDE00])

        self.assertIsNotNone(cu.check_sensitive_window('예시 은행 인터넷뱅킹 - Chrome'))
        self.assertIsNone(cu.check_sensitive_window('Visual Studio Code'))

        cmd = eng.build_cli_command('codex', 'codex.cmd', self.tmp.name, '화면 분석', image_path='screen_1.png')
        self.assertIn('-i', cmd)
        self.assertIn('screen_1.png', cmd)
        for c in (cmd, eng.build_cli_command('codex', 'codex.cmd', self.tmp.name, 'x', session_id='abc')):
            for flag in ('features.multi_agent=false', 'features.apps=false', 'memories.use_memories=false'):
                self.assertIn(flag, c)
            self.assertEqual(c[-1], '-')

    def test_mobile_server_auth_public_ip_guard_and_commands(self):
        import urllib.error
        import urllib.request
        import mobile_server as msrv

        # Public IP binding must be refused!
        bad_srv = msrv.MobileWebServer(self.engine, room_id=self.room_id, host='192.0.2.1', port=0, token='tok1234567890123456')
        with patch.dict(eng.CONFIG, {'enable_mobile': True}):
            with self.assertRaisesRegex(ValueError, '127.0.0.1'):
                bad_srv.start()

        # Loopback test server with ephemeral port
        srv = msrv.MobileWebServer(self.engine, room_id=self.room_id, host='127.0.0.1', port=0, token='tok1234567890123456')
        with patch.dict(eng.CONFIG, {'enable_mobile': False}):
            with self.assertRaisesRegex(ValueError, '설정 안 됨'):
                srv.start()
        with patch.dict(eng.CONFIG, {'enable_mobile': True}):
            srv.start()
        port = srv._httpd.server_address[1]
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            # Unauthorized rejected (401)
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                opener.open(f'http://127.0.0.1:{port}/api/messages', timeout=3)
            self.assertEqual(ctx.exception.code, 401)

            # Authorized POST /api/send queues command for PC app
            req = urllib.request.Request(
                f'http://127.0.0.1:{port}/api/send',
                data=json.dumps({'text': '@aily 폰에서 보낸 메시지'}).encode('utf-8'),
                headers={'Content-Type': 'application/json', 'X-Float-Token': 'tok1234567890123456'},
            )
            with opener.open(req, timeout=3) as resp:
                self.assertEqual(resp.status, 200)
            cmds = self.engine.pop_pending_commands(self.room_id)
            self.assertEqual(len(cmds), 1)
            self.assertEqual(cmds[0]['kind'], 'send')
            self.assertIn('폰에서 보낸 메시지', cmds[0]['payload'])
        finally:
            srv.stop()

    def test_agent_roles_file_and_installed_filter(self):
        with tempfile.TemporaryDirectory() as td:
            f = Path(td) / 'roles.md'
            f.write_text('# 설명\n@codex: 코드 조사\n#@agy: 시안\n@claude：기획\n@ssh: 원격\n', encoding='utf-8')
            with patch.object(eng, 'find_cli_path', lambda p: 'x' if p in ('codex', 'agy') else None):
                self.assertEqual(eng.agent_roles(f), {'codex': '코드 조사'})  # agy commented out, claude not installed, ssh never
                self.assertEqual(set(eng.agent_roles(Path(td) / 'none.md')), {'codex', 'agy'})  # no file: defaults


    def test_cancel_kills_whole_process_tree_on_windows(self):
        proc = MagicMock(pid=4321)
        proc.poll.return_value = None
        self.engine._active_procs['m1'] = proc
        with patch.object(eng.os, 'name', 'nt'), patch.object(eng.subprocess, 'run') as run:
            run.return_value.returncode = 0
            self.assertTrue(self.engine.cancel_active('m1'))
        run.assert_called_once_with(
            ['taskkill', '/T', '/F', '/PID', '4321'],
            capture_output=True,
            timeout=10,
            creationflags=getattr(eng.subprocess, 'CREATE_NO_WINDOW', 0),
        )
        proc.terminate.assert_not_called()
        with patch.object(eng.os, 'name', 'nt'), patch.object(eng.subprocess, 'run', side_effect=OSError):
            self.assertTrue(self.engine.cancel_active('m1'))
        proc.terminate.assert_called_once()

    def test_cli_usage_events(self):
        cases = [
            ('codex', '{"type":"turn.completed","usage":{"input_tokens":12000,"cached_input_tokens":8000,'
             '"cache_write_input_tokens":0,"output_tokens":300,"reasoning_output_tokens":150}}',
             dict(input_tokens=12000, output_tokens=300, cache_read_tokens=8000, cache_write_tokens=0,
                  reasoning_tokens=150)),
            ('claude', '{"type":"result","is_error":false,"usage":{"input_tokens":10,"output_tokens":3,'
             '"cache_read_input_tokens":100,"cache_creation_input_tokens":20},"total_cost_usd":0.0045}',
             dict(input_tokens=130, output_tokens=3, cache_read_tokens=100, cache_write_tokens=20, cost_usd=0.0045)),
            ('agy', '{"event":"result","result":{"status":"SUCCESS","usage":{"input_tokens":10418,'
             '"output_tokens":589,"thinking_tokens":551,"cache_read_tokens":8113,"total_tokens":11007}}}',
             dict(input_tokens=10418, output_tokens=589, cache_read_tokens=8113, reasoning_tokens=551)),
            ('agy', '{"event":"step_update","step_update":{"usage":{"input_tokens":12}}}', {}),
            ('agy', '{"event":"result","result":{"status":"SUCCESS"}}', {}),
            ('codex', '{"type":"turn.completed","usage":{"input_tokens":true,"cached_input_tokens":-1,'
             '"output_tokens":"3"}}', {}),
        ]
        for provider, line, expected in cases:
            with self.subTest(provider=provider, line=line):
                self.engine._cli_runner = lambda *args: {'stdout': line}
                result = self.engine.run_cli_direct(self.room_id, 'example', provider, self.tmp.name, '시험')
                self.assertEqual(result['usage'], expected)

    def test_usage_summary_migration_and_date_boundaries(self):
        message = self.engine.add_message(self.room_id, 'user', 'user', '기존 대화')
        with self.engine._db() as c:
            c.execute('DROP TABLE usage_log')
        self.engine.init_db()
        self.engine.init_db()
        self.assertEqual(self.engine.list_messages(self.room_id)[0]['id'], message['id'])

        today = date(2026, 12, 6)
        midnight = lambda offset: datetime.combine(today + timedelta(days=offset), time.min).timestamp()
        completed = '{"type":"result","usage":{"input_tokens":12,"output_tokens":3},"total_cost_usd":0}'
        limited = '{"type":"result","is_error":true,"errors":["429 Too Many Requests"]}'
        runs = [
            (0, self.room_id, completed, 'aily'),
            (0, self.room_id, limited, 'user'),
            (-6, self.room_id, completed, None),
            (-7, self.room_id, completed, 'user'),
            (1, self.room_id, completed, 'user'),
            (0, 'other', completed, 'user'),
        ]
        for offset, room, line, requester in runs:
            self.engine._cli_runner = lambda *args: {'stdout': line}
            with patch.object(eng.time, 'time', return_value=midnight(offset)), \
                 patch.object(eng.time, 'monotonic', side_effect=[0, 2.5]):
                self.engine.run_cli_direct(room, message['id'], 'claude', self.tmp.name, '시험', requested_by=requester)

        daily = self.engine.usage_summary(self.room_id, 1, today=today)['claude']
        weekly = self.engine.usage_summary(self.room_id, 7, today=today)['claude']
        self.assertEqual((daily['runs'], daily['elapsed'], daily['limits'], daily['failures']), (2, 5, 1, 0))
        self.assertEqual((weekly['runs'], weekly['elapsed'], weekly['limits'], weekly['failures']), (3, 7.5, 1, 0))
        self.assertEqual((weekly['input_tokens'], weekly['output_tokens'], weekly['cost_usd']), (24, 6, 0.0))
        self.assertIsNone(weekly['cache_read_tokens'])
        with self.engine._db() as c:
            rows = c.execute('SELECT message_id, requested_by, status, cost_usd FROM usage_log ORDER BY id').fetchall()
        self.assertEqual([tuple(r) for r in rows[:3]], [
            (message['id'], 'aily', 'done', 0.0), (message['id'], 'user', 'limited', None),
            (message['id'], None, 'done', 0.0),
        ])

    def test_usage_logs_conflict_retry_once_per_attempt(self):
        self.engine._cli_runner = MagicMock(side_effect=[
            {'returncode': 1, 'stdout': '{"type":"turn.failed","error":{"message":"active writer"}}'},
            {'stdout': '{"type":"turn.completed","usage":{"input_tokens":50,"output_tokens":5}}'},
        ])
        result = self.engine.run_cli_direct(self.room_id, 'retry', 'codex', self.tmp.name, '시험')
        self.assertEqual(result['status'], 'done')
        self.assertEqual(self.engine._cli_runner.call_count, 2)
        summary = self.engine.usage_summary(self.room_id, 1)['codex']
        self.assertEqual((summary['runs'], summary['failures'], summary['input_tokens']), (2, 1, 50))
        self.assertIsNone(summary['cost_usd'])

    def test_usage_records_cancelled_subprocess(self):
        self.engine._cli_runner = None
        proc = MagicMock(returncode=1)
        proc.stdout = io.StringIO('{"type":"item.completed","item":{"type":"agent_message","text":"진행 중"}}\n')
        proc.stderr = io.StringIO('429 Too Many Requests')
        proc.poll.return_value = None
        with patch.object(eng, 'find_cli_path', return_value='codex'), \
             patch.object(eng.subprocess, 'Popen', return_value=proc), patch.object(eng.subprocess, 'run'), patch.object(eng,'cli_auth_plan',return_value=({},[])):
            result = self.engine.run_cli_direct(
                self.room_id, 'stop', 'codex', self.tmp.name, '시험',
                on_chunk=lambda _: self.engine.cancel_active('stop'),
            )
        self.assertEqual(result['status'], 'stopped')
        summary = self.engine.usage_summary(self.room_id, 1)['codex']
        self.assertEqual((summary['runs'], summary['stops'], summary['limits']), (1, 1, 0))
        self.assertIsNone(summary['input_tokens'])

    def test_cancel_waiting_cli_prevents_launch(self):
        runner = self.engine._cli_runner = MagicMock()
        self.engine._session_locks['codex'] = lock = MagicMock()
        lock.acquire.return_value = False
        result = self.engine.run_cli_direct(
            self.room_id, 'waiting', 'codex', self.tmp.name, '시험',
            on_status=lambda _: self.assertTrue(self.engine.cancel_active('waiting')),
        )
        self.assertEqual(result['status'], 'stopped')
        runner.assert_not_called()

    def test_save_handoff_skill_strips_guard_and_reports_failure(self):
        sent = {}

        class Resp:
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def read(self): return b'{"saved": true, "id": 7}'

        def fake_open(req, timeout=0):
            sent.update(url=req.full_url, body=json.loads(req.data))
            return Resp()
        with patch.object(eng, '_read_aily_key', lambda: 'k'), patch.object(eng._OPENER, 'open', fake_open):
            res = self.engine.save_handoff_skill('codex', '가격 비교 조사' + eng.AILY_GUARD, '결과')
        self.assertEqual(res, {'saved': True, 'id': 7})
        self.assertTrue(sent['url'].endswith('/api/v1/aily/handoff_skill'))
        self.assertEqual(sent['body'], {'provider': 'codex', 'task': '가격 비교 조사', 'result': '결과'})
        with patch.object(eng, '_read_aily_key', lambda: None):
            self.assertFalse(self.engine.save_handoff_skill('codex', 'a', 'b')['saved'])

if __name__ == '__main__':
    unittest.main()
