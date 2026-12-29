"""로컬 CLI(Codex/AGY/Claude) 응답이 끝난 뒤에도 파이프나 자손 프로세스가 남는 경우와 큐·멘션·세션 보기를 검증한다."""
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import engine as eng
import session_view


def message(text):
    return {'type': 'item.completed', 'item': {'type': 'agent_message', 'text': text}}


class CliCompletionAndQueueTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.engine = eng.FloatChatEngine(db_path=self.folder / 'test.sqlite3')

    def invoke(self, proc, msg_id='first', provider='codex', **kwargs):
        with patch.object(eng, 'find_cli_path', return_value=provider), patch.object(eng,'cli_auth_plan',return_value=({},[])), \
             patch.object(eng.subprocess, 'Popen', return_value=proc):
            return self.engine.run_cli_direct('main', msg_id, provider, str(self.folder), '시험', **kwargs)

    def process(self, *events, rc=0):
        proc = MagicMock(returncode=rc)
        proc.stdin = io.StringIO()
        proc.stderr = io.StringIO()
        proc.stdout = io.StringIO(''.join(json.dumps(e) + '\n' for e in events))
        proc.wait.return_value = rc
        return proc

    def test_complete_without_eof_releases_session_for_all_local_cli_providers(self):
        cases = [
            (
                'codex',
                [
                    {'type': 'thread.started', 'thread_id': 'codex-s1'},
                    message('진행 안내'),
                    message('Codex 최종 답변'),
                    {'type': 'turn.completed', 'usage': {'output_tokens': 15}},
                ],
                'Codex 최종 답변',
                'codex-s1',
            ),
            (
                'agy',
                [
                    {'event': 'step_update', 'step_update': {'conversation_id': 'agy-s1', 'step_type': 'agent_response', 'text_delta': '진행'}},
                    {'event': 'result', 'result': {'conversation_id': 'agy-s1', 'status': 'SUCCESS', 'response': 'AGY 최종 답변'}},
                ],
                'AGY 최종 답변',
                'agy-s1',
            ),
            (
                'claude',
                [
                    {'type': 'result', 'session_id': 'claude-s1', 'result': 'Claude 최종 답변', 'is_error': False},
                ],
                'Claude 최종 답변',
                'claude-s1',
            ),
        ]
        for prov, events, expected_out, expected_sid in cases:
            with self.subTest(provider=prov):
                proc = self.process(*events, rc=None)
                released = threading.Event()
                self.addCleanup(released.set)

                def wait(timeout=None, _rel=released):
                    if timeout is not None:
                        raise subprocess.TimeoutExpired(prov, timeout)
                    _rel.wait(5)
                    return 0

                proc.wait.side_effect = wait
                stream = proc.stdout

                def still_open(_s=stream, _rel=released):
                    yield from _s
                    if not _rel.wait(0.5):
                        raise AssertionError(f'{prov} 완료 신호 이후에도 출력 종료 대기')

                proc.stdout = still_open()
                res = self.invoke(proc, msg_id=f'msg-{prov}', provider=prov)
                self.assertEqual((res['status'], res['output']), ('done', expected_out))
                self.assertEqual(self.engine.get_session_id('main', prov), expected_sid)
                self.assertFalse(self.engine._session_locks[prov].locked())
                self.assertNotIn(f'msg-{prov}', self.engine._active_procs)

    def test_agy_session_log_path_and_view_parser(self):
        sid = '40874568-test-agy'
        log_file = self.folder / '.gemini' / 'antigravity-cli' / 'brain' / sid / '.system_generated' / 'logs' / 'transcript.jsonl'
        log_file.parent.mkdir(parents=True, exist_ok=True)
        log_file.write_text('', encoding='utf-8')
        found = eng.session_log_path('agy', sid, home=self.folder)
        self.assertEqual(found, log_file)
        argv, note = eng.session_open_command('agy', sid, running=True, home=self.folder, python_exe='python')
        self.assertIsNotNone(argv)
        self.assertIn('session_view.py', argv[1])
        self.assertIn('읽기 전용', note)
        u_lines = session_view.readable(json.dumps({'type': 'USER_INPUT', 'content': '<USER_REQUEST>\n안녕\n</USER_REQUEST>'}))
        self.assertEqual(u_lines, ['[요청] 안녕'])
        m_lines = session_view.readable(json.dumps({'source': 'MODEL', 'content': '확인했습니다', 'tool_calls': [{'name': 'read_file', 'args': {'Path': 'a.py'}}]}))
        self.assertTrue(any('[도구] read_file' in x for x in m_lines))
        self.assertTrue(any('[답] 확인했습니다' in x for x in m_lines))

    def test_name_callout_tamed_at_all_coalescer_and_stale_cleanup(self):
        self.assertEqual(eng.parse_mentions('클로드 지금 상태 알려줘'), (['claude'], '지금 상태 알려줘'))
        self.assertEqual(eng.parse_mentions('안티그래비티야, 확인해줘'), (['agy'], '확인해줘'))
        self.assertEqual(eng.parse_mentions('오늘 일정 정리해줘'), (['aily'], '오늘 일정 정리해줘'))
        self.assertEqual(eng.parse_external_mentions('@all 오늘 공유합니다'), [])
        self.assertEqual(eng.parse_external_mentions('@all @agy 직접 처리 부탁해요'), ['agy'])

        c = eng.TargetCoalescer()
        c.mark_active('agy', 'm1')
        self.assertEqual(c.enqueue_pending('agy', '첫 추가'), ('queued', 1))
        self.assertEqual(c.enqueue_pending('agy', '첫 추가'), ('deduped', 1))
        self.assertEqual(c.enqueue_pending('agy', '둘째 추가'), ('merged', 2))
        c.clear_active_by_msg('m1')
        popped = c.pop_pending('agy')
        self.assertEqual(popped['count'], 2)
        self.assertIn('첫 추가', popped['prompt'])
        self.assertIn('둘째 추가', popped['prompt'])

        m_old = self.engine.add_message('main', 'agy', 'assistant', '실행 중...', status='running')
        cleaned = self.engine.cleanup_stale_running('main', max_age_seconds=0, active_ids=())
        self.assertEqual([x[0] for x in cleaned], [m_old['id']])


if __name__ == '__main__':
    unittest.main()
