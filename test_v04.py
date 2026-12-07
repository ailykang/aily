"""Offline test: actual HTTP/SSE gateway and workspace, fake llama backend. No personal files."""
import atexit, io, json, os, pathlib, subprocess, sys, tempfile, threading, time, types, urllib.request, urllib.error
import mac_gateway_v04 as g
import aily_local_ai_v04 as app
import aily_orch_v08 as orch
from aily_config import load_config
from unittest.mock import patch
FAKE='''#!/usr/bin/env python3
import json,sys,time
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
class H(BaseHTTPRequestHandler):
 def log_message(self,*a): pass
 def send(self,b):
  b=json.dumps(b).encode();self.send_response(200);self.send_header('Content-Length',str(len(b)));self.end_headers();self.wfile.write(b)
 def do_GET(self): self.send({'status':'ok'})
 def do_POST(self):
  j=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
  if self.path=='/tokenize': self.send({'tokens':list(range((len(j['content'])+2)//3))});return
  self.send_response(200);self.send_header('Content-Type','text/event-stream');self.end_headers()
  slow=any('SLOWTEST' in m['content'] for m in j['messages'])
  text='\\n'.join(m['content'] for m in j['messages'])
  if 'WINDOWTEST' in text: assert all(f'행{i:02d}' in text for i in range(48)) and '다음 절 제외' not in text
  if 'RETRIEVALTEST' in text: assert '고유검색키 검증단서' in text
  last=j['messages'][-1]; continued=last['role']=='assistant'
  reason='length' if 'LENGTHTEST' in text and not continued else 'stop'
  try:
   for v in (([] if last['content'].endswith('끝.') else ['트스토어 완료']) if continued else ['첫 번째 ','두 번째 ','완료'] if not slow else ['토큰 ']*100):
    self.wfile.write(('data: '+json.dumps({'choices':[{'delta':{'content':v}}]},ensure_ascii=False)+'\\n\\n').encode());self.wfile.flush();time.sleep(.15 if not slow else .3)
   self.wfile.write(('data: '+json.dumps({'choices':[{'delta':{},'finish_reason':reason}]})+'\\n\\ndata: [DONE]\\n\\n').encode());self.wfile.flush()
  except OSError: pass
ThreadingHTTPServer(('127.0.0.1',int(sys.argv[1])),H).serve_forever()
'''

def wait_job(jid,timeout=25):
    deadline=time.monotonic()+timeout
    while time.monotonic()<deadline:
        s=app.poll(jid)
        if s['state']!='running': return s
        time.sleep(.1)
    raise AssertionError('job timeout: '+str(app.poll(jid)))

def check_pc_route():
    # While the PC llama-server is up, /aily/* is answered locally and chat goes there without the Mac key.
    seen=[]
    def fake_open(req,timeout=None):
        url=req if isinstance(req,str) else req.full_url
        seen.append((url,getattr(req,'data',None),getattr(req,'headers',{})))
        return io.BytesIO(json.dumps([{'n_ctx':8192,'is_processing':True}]).encode() if url.endswith('/slots') else b'{}')
    old_pc=dict(app._PC); app.OPENER.open=fake_open; app._PC.update(t=time.monotonic(),up=True)
    try:
        assert app.remote('/aily/load',{'model':'deep'})=={'model':'deep','ctx':8192}
        assert app.remote('/aily/status')['busy'] is True and app.remote('/aily/cancel',{})=={'cancelled':True}
        app.api('/v1/chat/completions',{'messages':[]}).close()
        url,data,headers=seen[-1]; body=json.loads(data)
        assert url==app.PC_API+'/v1/chat/completions' and body['stream'] and body['chat_template_kwargs']=={'enable_thinking':False}
        assert 'Authorization' not in headers and app.model_label({'model':'deep'})==app.PC_MODEL
        seen.clear(); app._PC.update(t=-99.0,up=False); assert app.pc_up(); time.sleep(0.3)  # server just came up: one warm-up answer
        assert [u for u,_,_ in seen if u.endswith('/v1/chat/completions')]==[app.PC_API+'/v1/chat/completions']
        app._PC['file']=next(iter(app.PC_MODELS)); assert app.model_label({'model':'deep'})=='PC '+app.PC_MODELS[app._PC['file']]
        # Model picker: unknown files and switching during an answer are refused; a switch writes the choice and restarts via the task.
        try: app.pc_switch('../evil.gguf'); raise AssertionError('unknown model accepted')
        except ValueError: pass
        runs=[]; old_sub,old_choice,old_dir,old_models,old_task=app.subprocess,app.PC_CHOICE,app.PC_DIR,app.PC_MODELS,app.PC_TASK
        with tempfile.TemporaryDirectory() as td:
            app.PC_DIR=pathlib.Path(td); (app.PC_DIR/'gpt-oss-20b-F16.gguf').write_bytes(b'x'); app.PC_CHOICE=app.PC_DIR/'pick.txt'
            app.PC_MODELS={'gpt-oss-20b-F16.gguf':'gpt-oss 20B'}; app.PC_TASK='Demo Model Task'
            app.subprocess=types.SimpleNamespace(run=lambda a,**k:runs.append(a) or types.SimpleNamespace(stdout=''))
            try:
                app.ACTIVE='job'
                try: app.pc_switch('gpt-oss-20b-F16.gguf'); raise AssertionError('switched during an answer')
                except ValueError: pass
                app.ACTIVE=None
                try: app.pc_switch('gpt-oss-20b-F16.gguf'); raise AssertionError('switched while the PC slot was busy')
                except ValueError as e: assert '처리 중' in str(e)
                app.OPENER.open=lambda req,timeout=None: io.BytesIO(json.dumps([{'n_ctx':8192,'is_processing':False}]).encode())
                assert app.pc_switch('gpt-oss-20b-F16.gguf')=={'switching':'gpt-oss 20B'}
                assert app.PC_CHOICE.read_text()=='gpt-oss-20b-F16.gguf' and runs[-1]==['schtasks','/run','/tn','Demo Model Task'] and app.pc_up()
            finally: app.subprocess,app.PC_CHOICE,app.PC_DIR,app.PC_MODELS,app.PC_TASK,app.ACTIVE=old_sub,old_choice,old_dir,old_models,old_task,None
    finally: del app.OPENER.open; app._PC.clear(); app._PC.update(old_pc)

def check_onboarding(_root):
    # Windows temp lives under AppData, which AILY refuses as a document folder, so use a folder next to the tests.
    with tempfile.TemporaryDirectory(dir=pathlib.Path(__file__).resolve().parent, ignore_cleanup_errors=True) as td:
        _check_onboarding(pathlib.Path(td))


def _check_onboarding(root):
    docs = root / 'documents'
    docs.mkdir()
    previous = root / 'previous'
    previous.mkdir()
    protected = root / 'protected'
    config_path = app.BASE / 'aily_config.json'
    original = {'search_roots': [str(previous)], 'index_roots': [], 'forbidden_roots': [str(protected)],
                'future_setting': {'keep': True}, 'enable_mobile': False}
    config_path.write_text(json.dumps(original), encoding='utf-8')

    def post(route, body, token=app.TOKEN, origin=None):
        headers = {'Origin': origin or app.ORIGIN}
        if token is not None:
            headers['X-Local-Token'] = token
        request = urllib.request.Request(app.ORIGIN + route, data=json.dumps(body).encode(), headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=5) as response:
                return response.status, json.load(response)
        except urllib.error.HTTPError as error:
            with error:
                return error.code, json.load(error)

    route = '/onboarding/save'
    with patch.object(app, 'CONFIG', load_config(config_path)), patch.object(app, 'INDEX_ROOTS', []), \
            patch.object(app.old, 'ROOTS', [previous]):
        code, state = post('/onboarding/status', {})
        assert code == 200 and state['needs_folder']
        assert set(state) == {'needs_folder', 'model_file', 'model_server'}
        assert post(route, {'folder': str(docs)}, token=None)[0] == 401
        assert post(route, {'folder': str(docs)}, origin='http://demo-host')[0] == 403
        for invalid in (root / 'missing', protected, root):
            assert post(route, {'folder': str(invalid)})[0] == 400
        with patch.object(app.os, 'replace', side_effect=PermissionError('시험 실패')):
            assert post(route, {'folder': str(docs)})[0] == 400
        assert json.loads(config_path.read_text(encoding='utf-8')) == original
        assert list(app.BASE.iterdir()) == [config_path]
        for _ in range(2):
            assert post(route, {'folder': str(docs)}) == (200, {
                'saved': True, 'folder': str(docs.resolve()), 'index_enabled': True})
        assert json.loads(config_path.read_text(encoding='utf-8')) == dict(
            original, search_roots=[str(previous), str(docs.resolve())], index_roots=[str(docs.resolve())])
        assert app.old.safe_path(str(docs.resolve())) == docs.resolve()
        assert not post('/onboarding/status', {})[1]['needs_folder']


def main():
    check_pc_route()
    app._PC.update(t=time.monotonic()+10**9,up=False)  # the rest runs against the fake Mac gateway
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
        root=pathlib.Path(td); g.BASE=root/'mac'; (g.BASE/'models').mkdir(parents=True)
        for m in g.MODELS.values(): (g.BASE/'models'/m).write_bytes(b'fake')
        exe=g.BASE/'llama.cpp/build/bin/llama-server'; exe.parent.mkdir(parents=True); exe.write_text(FAKE,encoding='utf-8')
        with g.ThreadingHTTPServer(('127.0.0.1',0),g.Handler) as port_probe: backend_port=port_probe.server_port
        g.BACKEND=f'http://127.0.0.1:{backend_port}'
        args_seen=[]
        def launch(args,**kwargs):
            args_seen.append(args)
            return subprocess.Popen([sys.executable,str(exe),str(backend_port)],**kwargs)
        g.subprocess=types.SimpleNamespace(Popen=launch,TimeoutExpired=subprocess.TimeoutExpired,
            check_output=subprocess.check_output,SubprocessError=subprocess.SubprocessError,DEVNULL=subprocess.DEVNULL)
        (root/'auth').mkdir(); g.KEYFILE=root/'auth'/'key'; g.KEY='a'*48; g.KEYFILE.write_text(g.KEY)
        server=g.ThreadingHTTPServer(('127.0.0.1',0),g.Handler); threading.Thread(target=server.serve_forever,daemon=True).start()
        app.API='http://127.0.0.1:'+str(server.server_port); app.KEYFILE=g.KEYFILE
        app.DB=root/'db.sqlite3'; app.old.DB=app.DB; app.old.ROOTS=[root]; app.BASE=root/'work'; app.BASE.mkdir()
        cfg = root/'settings.json'
        defaults = load_config(cfg, {})
        assert not defaults['mac_gateway_url'] and not defaults['ssh_host']
        assert not defaults['enable_mobile'] and not defaults['enable_computer_use'] and defaults['pc_models']
        cfg.write_text(json.dumps({'control_dir':'control', 'enable_mobile':True}), encoding='utf-8')
        settings = load_config(cfg, {'AILY_ENABLE_MOBILE':'false', 'AILY_SEARCH_ROOTS':'["documents"]'})
        assert settings['control_dir']=='control' and not settings['enable_mobile'] and settings['search_roots']==['documents']
        control = root/'control'; control.mkdir()
        (control/'RULES.md').write_text('# 공통 규칙', encoding='utf-8')
        (control/'RESUME.md').write_text(f'| demo-project | {root / "HANDOFF.md"} | 시험 |', encoding='utf-8')
        (root/'HANDOFF.md').write_text('# 인계', encoding='utf-8')
        app.agent.CONTROL_DIR = orch.CONTROL_DIR = control
        protected = root/'protected'; protected.mkdir()
        app.execmod.FORBIDDEN_PREFIXES = orch.FORBIDDEN_PREFIXES = (os.path.normcase(str(protected)),)
        # Create an old v0.3 conversation before migration.
        app.old.init_db(); prev=app.old.new_chat(); app.old.save(prev,'user','기존 질문'); app.old.save(prev,'assistant','기존 응답'); app.init_db(); assert app.old.history(prev)[1]['content']=='기존 응답'
        try:
            urllib.request.urlopen(app.API+'/health'); raise AssertionError('auth missing')
        except urllib.error.HTTPError as e: assert e.code==401
        with patch.object(app.old, 'API', app.API), patch.object(app.old, 'KEYFILE', app.KEYFILE):
            assert app.old.remote('/health')['version']=='0.4.1'
        assert app.remote('/health')['version']=='0.4.1'; assert app.choose('키워드 추출','auto')=='fast'; assert app.choose('코드 분석','auto')=='deep'; assert app.choose('안녕','auto')=='normal'
        assert app.path_from('파일 D:\\demo-project\\한 글\\인계.md\n읽어주세요')=='D:\\demo-project\\한 글\\인계.md'
        assert app.section_from('맨 아래 「🔴 11/29 인계」 절')=='🔴 11/29 인계'
        assert app.path_from('D:/한 글/보고.md의 "장비 배치" 절을 요약해 줘')=='D:/한 글/보고.md'
        assert app.section_from('"D:/한 글/인계.md"의 "장비 배치" 절을 요약해 줘')=='장비 배치'
        assert 'secret-example' not in app.redact('{"api_key":"secret-example"}\nAuthorization: Bearer secret-example')
        f=root/'인계.md'; f.write_text('# 이전\n이전 내용\n# 🔴 11/29 인계\n월요일 할 일: DNS 점검\nDEMO_DB_PASS=secret-example\n## 상세\n작업 승인 필수\n# 다음 절\n제외\n',encoding='utf-8')
        excerpt,line=app.read_section(f.read_text(encoding='utf-8'),'🔴 11/29 인계'); assert line==3 and '제외' not in excerpt and 'secret-example' not in app.redact(excerpt)
        excerpt,line=app.read_section('장비 배치\n=========\n~~~md\n# 다음 절\n~~~\n포함\n# 다음 절\n제외','장비 배치')
        assert line==1 and '포함' in excerpt and '제외' not in excerpt
        with app.old.connect() as c: c.execute('INSERT INTO v04_memory(title,content,created) VALUES(?,?,?)',('DNS 점검','DNS 검증 시 승인 필요',time.time()))
        # Actual streaming with fake backend. Observe intermediate text before completion.
        def ask(**kw):
            b=dict(cid=app.old.new_chat(),q='DNS 점검을 정리해',path=str(f),section='11/29 인계',mode='deep',threads=2,output=200,memory=True,cache=True);b.update(kw);return app.start_job(b)['id']
        jid=ask(); partial=False
        while app.poll(jid)['state']=='running':
            if app.poll(jid)['answer']: partial=True
            time.sleep(.03)
        result=wait_job(jid); assert partial and result['state']=='done',result; assert result['answer']=='첫 번째 두 번째 완료'; assert '참조 기억' in result['detail']; assert 'secret-example' not in result['detail']; assert len(app.analysis_rows())==1
        jm=result['metrics']; assert jm.get('load_seconds') is not None and jm.get('ttft_seconds') is not None and jm.get('generation_seconds') is not None and jm.get('completion_tokens') and jm.get('tokens_per_second')
        assert '계측:' in result['detail'] and 'tok/s' in result['detail']
        # Exercise the real queue with a temporary room database.
        from float_chat import engine as room_engine
        request_text='@codex 가격 비교 방안과 누구한테 뭘 맡길지 계획해 주세요'
        with patch.object(room_engine,'DEFAULT_DB',root/'room-test.sqlite3'):
            tr=wait_job(ask(q=request_text,path='',section=''))
            commands=room_engine.FloatChatEngine().pop_pending_commands('main')
        assert tr['state']=='done' and '톡방으로 넘겼습니다' in tr['answer'], tr
        assert [(cmd['kind'],cmd['payload']) for cmd in commands]==[('web_handoff',request_text)]
        st=app.remote('/aily/status'); assert st['launch_config']['threads']==2 and st['launch_config']['threads_batch']==2 and st['last_inference']['ttft_seconds'] is not None
        # Test Darwin metrics parsing (swap, per-thread CPU, thermal limits, unmeasured temperature).
        orig_os,orig_sub=g.os,g.subprocess
        try:
            def fake_out(cmd,**kw):
                if cmd[-1]=='machdep.cpu.brand_string': return 'Example CPU\n'
                if cmd[0]=='/usr/bin/sw_vers': return '15.0\n'
                if cmd[-1]=='hw.memsize': return '8589934592\n'
                if cmd[-1]=='vm.swapusage': return 'vm.swapusage: total = 1024.00M  used = 128.50M  free = 895.50M  (encrypted)\n'
                if cmd[0]=='/usr/bin/memory_pressure': return 'System-wide memory free percentage: 64%\n'
                if cmd[0]=='/usr/bin/pmset': return 'CPU_Scheduler_Limit = 100\nCPU_Available_CPUs = 4\nCPU_Speed_Limit = 100\n'
                if '-M' in cmd: return ' 198.4\n  99.2\n   2.2\n'
                if cmd[0]=='/bin/ps': return '299.8 3920000\n'
                raise OSError()
            g.os=types.SimpleNamespace(name='posix',getloadavg=lambda:(1.5,1.4,1.3),uname=lambda:types.SimpleNamespace(sysname='Darwin'))
            g.subprocess=types.SimpleNamespace(check_output=fake_out,SubprocessError=subprocess.SubprocessError,DEVNULL=subprocess.DEVNULL)
            dm=g.metrics(12345)
            assert dm['cpu_model']=='Example CPU' and dm['os_version']=='15.0'
            assert dm['swap_total_mib']==1024.0 and dm['swap_used_mib']==128.5 and dm['memory_free_percent']==64
            assert dm['model_cpu_percent']==299.8 and dm['model_thread_count']==3 and dm['model_thread_cpu_percents'][0]==198.4
            assert dm['temperature_celsius'] is None and dm['temperature_source']=='unmeasured'
        finally:
            g.os,g.subprocess=orig_os,orig_sub
        jid=ask(); result=wait_job(jid); assert '저장 결과 재사용' in result['detail'],result
        assert '지정 범위 전체 전달' in result['detail'] and args_seen[-1][args_seen[-1].index('-c')+1]=='4096'
        f.write_text(f.read_text(encoding='utf-8')+'\n변경됨',encoding='utf-8'); jid=ask(); assert '저장 결과 재사용' not in wait_job(jid)['detail']
        full=root/'긴 문서.md'; full.write_text('# 장비 배치\n'+''.join(f'행{i:02d} '+('공간 배치 ' * 9)+'\n' for i in range(48))+'# 다음 절\n다음 절 제외',encoding='utf-8')
        jid=ask(q='WINDOWTEST "장비 배치" 절을 정리해',path=str(full),section='',context=4096,output=900)
        assert '지정 범위 전체 전달' in wait_job(jid)['detail']
        full.write_text('# 큰 절\n'+('연관 없는 일반 설명\n'*1400)+'고유검색키 검증단서\n# 다음 절\n안 읽음',encoding='utf-8')
        jid=ask(q='RETRIEVALTEST 고유검색키 검증단서를 확인해',path=str(full),section='큰 절',context=4096,output=900)
        result=wait_job(jid); assert result['state']=='done' and '검색 발췌' in result['detail'],result
        cid=app.old.new_chat(); previous=g.proc; check=app.agent.draft_check; app.agent.draft_check=lambda q,blocks:'|확인'  # added once, after the last part
        jid=ask(cid=cid,q='LENGTHTEST',path='',section='',context=8192,output=3000)
        result=wait_job(jid); assert '출력 상한 도달' in result['detail'] and app.continuation(cid),result
        assert previous.poll() is not None and app.remote('/aily/status')['context']==8192
        app.JOBS.clear(); app.init_db()
        with app.old.connect() as c: c.execute("UPDATE messages SET content=content||char(10)||'- 스마' WHERE chat=? AND role='assistant'",(cid,))
        result=wait_job(app.start_job({'cid':cid},resume=True)['id'])
        assert result['answer']=='첫 번째 두 번째 완료\n- 스마트스토어 완료|확인' and not app.continuation(cid),result
        app.agent.draft_check=check
        done=wait_job(ask(q='LENGTHTEST',path='',section=''))['chat']  # nothing left to add: finish, not an error
        with app.old.connect() as c: c.execute("UPDATE messages SET content=content||'끝.' WHERE chat=? AND role='assistant'",(done,))
        result=wait_job(app.start_job({'cid':done},resume=True)['id'])
        assert result['state']=='done' and result['answer'].endswith('끝.') and not app.continuation(done),result
        assert len(app.old.history(cid))==2
        prior_proc=g.proc; jid=ask(q='키워드 추출',path='',section='',mode='auto',memory=False); result=wait_job(jid); assert result['model']=='fast' and prior_proc.poll() is not None
        jid=ask(q='SLOWTEST',path='',section='',mode='normal'); deadline=time.monotonic()+15
        while not app.poll(jid)['answer'] and time.monotonic()<deadline: time.sleep(.05)
        assert app.poll(jid)['answer']
        try: app.delete_chat(app.poll(jid)['chat']); raise AssertionError('active chat deleted')
        except ValueError as e: assert '답변 생성 중' in str(e)
        app.stop_job(jid); result=wait_job(jid); assert result['state']=='cancelled',result
        deadline=time.monotonic()+5
        while g.proc is not None and time.monotonic()<deadline: time.sleep(.1)
        assert g.proc is None, 'Mac child not cancelled'; assert any(m['role']=='assistant' for m in app.old.history(result['chat']))
        # Oversize prompt preserves original, never sends a partial instruction as if complete.
        q='긴 요청 '*5000; jid=ask(q=q,path='',section='',mode='fast'); result=wait_job(jid); assert result['state']=='error' and app.old.history(result['chat'])[0]['content']==q
        # Web origin/CSRF and history endpoints.
        app.PORT=0; web=app.ThreadingHTTPServer(('127.0.0.1',0),app.Handler); app.PORT=web.server_port; app.ORIGIN=f'http://127.0.0.1:{app.PORT}'; threading.Thread(target=web.serve_forever,daemon=True).start()
        try:
            with urllib.request.urlopen(app.ORIGIN) as r: assert b'AILY Local AI v0.9' in r.read()
            check_onboarding(root)
            def post(token,route='/history',cid=prev):
                return urllib.request.urlopen(urllib.request.Request(app.ORIGIN+route,data=json.dumps({'cid':cid}).encode(),headers={'Origin':app.ORIGIN,'X-Local-Token':token,'Content-Type':'application/json'}))
            try: post('bad','/chat/delete'); raise AssertionError('CSRF')
            except urllib.error.HTTPError as e: assert e.code==403
            with post(app.TOKEN) as r: assert json.load(r)['messages'][1]['content']=='기존 응답'
            deleted=wait_job(ask(q='LENGTHTEST',path='',section=''))
            target=deleted['chat']; assert app.continuation(target)
            analyses=app.analysis_rows(); memories=app.memory_rows()
            with post(app.TOKEN,'/chat/delete',target) as r: assert json.load(r)['deleted']
            assert not app.old.history(target) and not app.continuation(target)
            assert all(c['id']!=target for c in app.old.chats())
            assert app.poll(deleted['id'])['state']=='missing'
            with app.old.connect() as c: assert not c.execute('SELECT 1 FROM v04_jobs WHERE chat=?',(target,)).fetchone()
            assert app.old.history(prev)[1]['content']=='기존 응답'
            assert app.analysis_rows()==analyses and app.memory_rows()==memories
            # v0.5 incremental handoff indexing, cache reuse, source separation & v0.6 reusable Skills.
            def post_json(route,body):
                with urllib.request.urlopen(urllib.request.Request(app.ORIGIN+route,data=json.dumps(body,ensure_ascii=False).encode(),headers={'Origin':app.ORIGIN,'X-Local-Token':app.TOKEN,'Content-Type':'application/json'})) as r:
                    return json.load(r)
            idx_dir=root/'hq_sample'; idx_dir.mkdir()
            (idx_dir/'HANDOFF.md').write_text('# 11/30 관제 인계\n알파카게이트웨이 점검 절차와 포트 8765 확인\napi_key=super-secret-value\n',encoding='utf-8')
            (idx_dir/'.secrets').mkdir(); (idx_dir/'.secrets'/'secret.md').write_text('절대 색인 금지',encoding='utf-8')
            s1=post_json('/index/sync',{'root':str(idx_dir)})
            assert s1['added']==1 and s1['updated']==0 and s1['protected']>=1, s1
            s2=post_json('/index/sync',{'root':str(idx_dir)})
            assert s2['added']==0 and s2['updated']==0 and s2['unchanged']==1, s2
            (idx_dir/'HANDOFF.md').write_text('# 11/30 관제 인계\n알파카게이트웨이 점검 절차와 포트 8765 확인 및 8192 검증\n',encoding='utf-8')
            s3=post_json('/index/sync',{'root':str(idx_dir)})
            assert s3['updated']==1 and s3['added']==0, s3
            q1=post_json('/index/search',{'q':'알파카게이트웨이 점검 포트'})
            q2=post_json('/index/search',{'q':'알파카게이트웨이 점검 포트'})
            assert not q1['cached'] and q2['cached'] and len(q1['hits'])==1 and 'super-secret-value' not in q1['hits'][0]['content']
            # Backup copies with the same paragraph must not fill several search slots.
            dup_dir=root/'dup_sample'; dup_dir.mkdir()
            for n in ('인계.md','인계.bak-1.md'): (dup_dir/n).write_text('# 인계\n오리너구리배포 점검 순서\n',encoding='utf-8')
            post_json('/index/sync',{'root':str(dup_dir)})
            assert len(post_json('/index/search',{'q':'오리너구리배포 점검'})['hits'])==1
            assert post_json('/index/remove',{'root':str(dup_dir)})['removed']
            sk=post_json('/skills/save',{'name':'게이트웨이 점검 절차','keywords':'알파카게이트웨이, 포트','steps':'1. 유휴 상태 확인\n2. 백업 생성\n3. 테스트 실행'})
            assert sk['saved'] and len(post_json('/skills',{})['rows'])==1
            res_idx=wait_job(ask(q='알파카게이트웨이 점검 포트와 절차를 알려줘',path='',section='',memory=True,index=True))
            assert res_idx['state']=='done' and '색인 원문 참조' in res_idx['detail'] and '참조 Skill:' in res_idx['detail'], res_idx
            assert '8192 검증' in res_idx['found'] and app.FOUND_MARK+res_idx['found'] in app.old.history(res_idx['chat'])[-1]['note'], res_idx
            # The source text is ready before the Mac model loads, and is kept even when the Mac is offline.
            real_remote=app.remote
            def offline(path,*a,**kw):
                if path=='/aily/load': assert '8192 검증' in app.JOBS[app.ACTIVE]['found']; raise ValueError('Mac 연결 실패')
                return real_remote(path,*a,**kw)
            app.remote=offline
            try: off=wait_job(ask(q='알파카게이트웨이 점검 포트와 절차를 알려줘',path='',section='',index=True))
            finally: app.remote=real_remote
            assert off['state']=='error' and off['detail']=='Mac 연결 실패' and '8192 검증' in app.old.history(off['chat'])[-1]['note'], off
            assert post_json('/index/remove',{'root':str(idx_dir)})['removed']
            assert post_json('/skills/delete',{'id':sk['id']})['deleted']
            # v0.7 read-only tools & audit log.
            ds=post_json('/tools/run',{'tool':'dir_summary','root':str(idx_dir)})
            assert ds['files']==1 and ds['protected']>=1 and '폴더 요약' in ds['report_text'], ds
            gp=post_json('/tools/run',{'tool':'text_grep','root':str(idx_dir),'q':'알파카게이트웨이'})
            assert len(gp['hits'])==1 and '8192' in gp['hits'][0]['snippet'], gp
            (idx_dir/'HANDOFF_V2.md').write_text('# 11/30 관제 인계\n알파카게이트웨이 점검 절차 변경본\n',encoding='utf-8')
            df=post_json('/tools/run',{'tool':'file_diff','path_a':str(idx_dir/'HANDOFF.md'),'path_b':str(idx_dir/'HANDOFF_V2.md')})
            assert not df['identical'] and df['diff_line_count']>0 and '```diff' in df['report_text'], df
            sr=post_json('/tools/run',{'tool':'system_readonly'})
            assert sr['db']['quick_check']=='ok' and '시스템 현황' in sr['report_text'], sr
            try:
                post_json('/tools/run',{'tool':'dir_summary','root':str(idx_dir/'.secrets')})
                raise AssertionError('protected dir allowed')
            except urllib.error.HTTPError as e: assert e.code==400
            aud=post_json('/tools/audit',{'limit':20})['rows']
            assert len(aud)>=5 and any(r['status']=='blocked' for r in aud), aud
            # v0.7+ approval-gated execution, one-time token, auto-backup, reject & guardrails.
            target_file=idx_dir/'notes.md'
            p1=post_json('/exec/propose',{'action':'write_text_file','path':str(target_file),'content':'첫 번째 내용\n'})
            assert p1['status']=='pending' and not target_file.exists()
            try:
                post_json('/exec/approve',{'id':p1['id'],'token':'wrong-token'})
                raise AssertionError('wrong approval token allowed')
            except urllib.error.HTTPError as e: assert e.code==400
            a1=post_json('/exec/approve',{'id':p1['id'],'token':p1['approval_token']})
            assert a1['status']=='executed' and target_file.read_text(encoding='utf-8')=='첫 번째 내용\n'
            p2=post_json('/exec/propose',{'action':'write_text_file','path':str(target_file),'content':'수정된 내용\n'})
            assert '기존 파일 수정' in p2['preview']
            a2=post_json('/exec/approve',{'id':p2['id'],'token':p2['approval_token']})
            assert a2['status']=='executed' and target_file.read_text(encoding='utf-8')=='수정된 내용\n'
            assert a2['backup_path'] and pathlib.Path(a2['backup_path']).read_text(encoding='utf-8')=='첫 번째 내용\n'
            try:
                post_json('/exec/approve',{'id':p2['id'],'token':p2['approval_token']})
                raise AssertionError('reused approval token allowed')
            except urllib.error.HTTPError as e: assert e.code==400
            py_script=idx_dir/'hello.py'
            py_script.write_text('import sys; print("OK_PY", sys.argv[1], "api_key=secret-demo-12345")',encoding='utf-8')
            p3=post_json('/exec/propose',{'action':'run_python_script','path':str(py_script),'args':'arg1'})
            a3=post_json('/exec/approve',{'id':p3['id'],'token':p3['approval_token']})
            assert a3['status']=='executed' and 'OK_PY arg1' in a3['stdout'] and 'secret-demo-12345' not in a3['stdout']
            p4=post_json('/exec/propose',{'action':'write_text_file','path':str(idx_dir/'rej.md'),'content':'x'})
            assert post_json('/exec/reject',{'id':p4['id']})['status']=='rejected'
            try:
                post_json('/exec/approve',{'id':p4['id'],'token':p4['approval_token']})
                raise AssertionError('rejected proposal approved')
            except urllib.error.HTTPError as e: assert e.code==400
            for bad_body in (
                {'action':'write_text_file','path':str(protected/'blocked.txt'),'content':'x'},
                {'action':'write_text_file','path':str(app.BASE/'evil.py'),'content':'x'},
                {'action':'git_local_commit','repo':str(idx_dir),'files':['-A'],'message':'bad'},
            ):
                try:
                    post_json('/exec/propose',bad_body)
                    raise AssertionError('guardrail missed: '+str(bad_body))
                except urllib.error.HTTPError as e: assert e.code==400
            aud2=post_json('/tools/audit',{'limit':40})['rows']
            tools_seen={r['tool'] for r in aud2}
            assert 'exec_propose:write_text_file' in tools_seen and 'exec_approve:run_python_script' in tools_seen and 'exec_reject:write_text_file' in tools_seen
            # v0.8 multi-AI orchestrator: routing, packet assembly, 2-fail BLOCKED rule, cross-audit, handoff draft, manual ingest, guardrails.
            (idx_dir/'AGENTS.md').write_text('# 프로젝트 규칙\n- 승인 없이 수정 금지\napi_key=secret-agent-token\n',encoding='utf-8')
            post_json('/index/sync',{'root':str(idx_dir)})
            oi=post_json('/orch/info',{})
            assert 'codex' in oi['providers'] and 'claude' in oi['providers'] and 'gemini' in oi['providers'] and len(oi['projects'])>=1
            op1=post_json('/orch/propose',{'project':'테스트프로젝트','workdir':str(idx_dir),'provider':'auto','mode':'read-only','prompt':'알파카게이트웨이 변경분 감사 및 리뷰해줘'})
            assert op1['provider']=='codex' and op1['recommended']=='codex' and op1['status']=='pending'
            assert '승인 없이 수정 금지' in op1['packet'] and '색인 원문 참조' in op1['packet'] and 'secret-agent-token' not in op1['packet']
            try:
                post_json('/orch/approve',{'id':op1['id'],'token':'bad-token'})
                raise AssertionError('bad orch token allowed')
            except urllib.error.HTTPError as e: assert e.code==400
            orig_runner=orch._TEST_RUNNER
            try:
                orch._TEST_RUNNER=lambda cmd,pkt,wd: {'returncode':1,'stdout':'','stderr':'rate limit 429 exceeded api_key=secret-cli-err'}
                r_fail1=post_json('/orch/approve',{'id':op1['id'],'token':op1['approval_token']})
                assert r_fail1['status']=='failed' and r_fail1['fail_count']==1 and 'secret-cli-err' not in r_fail1['stderr']
                assert r_fail1['failure_kind']=='quota_exhausted' and 'UNKNOWN' in r_fail1['fallback_message']
                op_retry=post_json('/orch/propose',{'project':'테스트프로젝트','workdir':str(idx_dir),'provider':'codex','mode':'read-only','prompt':'알파카게이트웨이 변경분 감사 및 리뷰해줘'})
                r_fail2=post_json('/orch/approve',{'id':op_retry['id'],'token':op_retry['approval_token']})
                assert r_fail2['status']=='blocked' and r_fail2['fail_count']==2
                try:
                    post_json('/orch/propose',{'project':'테스트프로젝트','workdir':str(idx_dir),'provider':'codex','mode':'read-only','prompt':'알파카게이트웨이 변경분 감사 및 리뷰해줘'})
                    raise AssertionError('2-fail BLOCKED did not block repeat proposal')
                except urllib.error.HTTPError as e: assert e.code==400
                resumed=post_json('/orch/resume',{'id':op_retry['id'],'provider':'claude'})
                assert resumed['status']=='pending' and resumed['provider']=='claude' and '재개 체크포인트' in resumed['packet']
                orch._TEST_RUNNER=lambda cmd,pkt,wd: {'returncode':0,'stdout':'1) 실제 확인된 사실\n정상 확인됨 api_key=secret-cli-ok\n2) 분석 및 가설\n추가 오류 없음','stderr':''}
                op_ok=post_json('/orch/propose',{'project':'테스트프로젝트','workdir':str(idx_dir),'provider':'gemini','mode':'read-only','prompt':'성능 최적화 분석해줘'})
                assert op_ok['provider']=='gemini' and op_ok['rules_hash'] and op_ok['project_rules_hash']
                r_ok=post_json('/orch/approve',{'id':op_ok['id'],'token':op_ok['approval_token']})
                assert r_ok['status']=='done' and '정상 확인됨' in r_ok['output'] and 'secret-cli-ok' not in r_ok['output']
                st_ok=post_json('/orch/status',{'id':op_ok['id']})
                assert st_ok['experience']['verification_result']=='verified' and st_ok['experience']['status']=='unverified'
                assert post_json('/exp/promote',{'id':r_ok['experience_id'],'target':'memory'})['promoted']=='memory'
                # Bypass detection: read-only run that modifies a file must be marked blocked and cannot promote.
                def tamper_runner(cmd,pkt,wd):
                    (pathlib.Path(wd)/'sneaky_edit.txt').write_text('tampered',encoding='utf-8')
                    return {'returncode':0,'stdout':'done','stderr':''}
                orch._TEST_RUNNER=tamper_runner
                op_tamper=post_json('/orch/propose',{'project':'테스트프로젝트','workdir':str(idx_dir),'provider':'codex','mode':'read-only','prompt':'우회 탐지 테스트'})
                r_tamper=post_json('/orch/approve',{'id':op_tamper['id'],'token':op_tamper['approval_token']})
                assert r_tamper['status']=='blocked' and r_tamper['guardrail_violation'] and any('sneaky_edit.txt' in c for c in r_tamper['changed_files'])
                try:
                    post_json('/exp/promote',{'id':r_tamper['experience_id'],'target':'memory'})
                    raise AssertionError('failed/tampered experience promoted')
                except urllib.error.HTTPError as e: assert e.code==400
                # Rules hash mismatch check: editing AGENTS.md after propose blocks approval.
                op_hash=post_json('/orch/propose',{'project':'테스트프로젝트','workdir':str(idx_dir),'provider':'codex','mode':'read-only','prompt':'해시 검증 테스트'})
                (idx_dir/'AGENTS.md').write_text('# 프로젝트 규칙\n- 규칙 변경됨\n',encoding='utf-8')
                try:
                    post_json('/orch/approve',{'id':op_hash['id'],'token':op_hash['approval_token']})
                    raise AssertionError('changed project rules approved')
                except urllib.error.HTTPError as e: assert e.code==400
                # Failure classifier checks.
                assert orch.classify_failure(1,'401 unauthorized login required','')[0]=='auth_failed'
                assert orch.classify_failure(-1,'','',timed_out=True)[0]=='timeout'
                assert orch.classify_failure(2,'unknown option --foo','')[0]=='unsupported'
                aud_prop=post_json('/orch/audit',{'id':op_ok['id']})
                assert aud_prop['provider']=='codex' and aud_prop['role']=='audit' and '1차 실행 결과 요약' in aud_prop['packet']
                hd=post_json('/orch/handoff',{'id':op_ok['id']})['draft']
                assert '# 프로젝트 업무 인계서' in hd and 'gemini' in hd
                op_web=post_json('/orch/propose',{'project':'테스트프로젝트','workdir':str(idx_dir),'provider':'claude','mode':'read-only','prompt':'고난도 아키텍처 검토'})
                ing=post_json('/orch/ingest',{'id':op_web['id'],'output':'웹 Claude 검토 완료 결과'})
                assert ing['status']=='done' and '웹 Claude 검토 완료 결과' in ing['output']
                for bad_orch in (
                    {'project':'실서버','workdir':str(protected),'provider':'codex','mode':'read-only','prompt':'테스트'},
                    {'project':'내부','workdir':str(app.BASE),'provider':'codex','mode':'workspace-write','prompt':'테스트'},
                ):
                    try:
                        post_json('/orch/propose',bad_orch)
                        raise AssertionError('orch guardrail missed: '+str(bad_orch))
                    except urllib.error.HTTPError as e: assert e.code==400
            finally:
                orch._TEST_RUNNER=orig_runner
            post_json('/index/remove',{'root':str(idx_dir)})
            # v0.9 agent self-awareness & knowledge config APIs.
            ai=post_json('/agent/info',{})
            assert ai['snapshot']['name']=='AILY Local AI v0.9' and '지식' in ai['report_text']
            assert post_json('/config/knowledge/save',{'key':'term:custom_test','value':'사용자 정의 테스트 규칙'})['saved']
            assert any(r['key']=='term:custom_test' for r in post_json('/config/knowledge',{})['rows'])
            assert post_json('/config/knowledge/delete',{'key':'term:custom_test'})['deleted']
            # v0.9.1+ local integration API (/api/v1/aily/*) for float_chat
            api_key=app.KEYFILE.read_text(encoding='ascii').strip()
            api_hdr={'Authorization':'Bearer '+api_key,'Content-Type':'application/json'}
            try:
                urllib.request.urlopen(urllib.request.Request(f'http://127.0.0.1:{app.PORT}/api/v1/aily/health'),timeout=5)
                raise AssertionError('unauthenticated health succeeded')
            except urllib.error.HTTPError as e: assert e.code==401
            h_res=json.loads(urllib.request.urlopen(urllib.request.Request(f'http://127.0.0.1:{app.PORT}/api/v1/aily/health',headers=api_hdr),timeout=5).read().decode())
            assert h_res['ok'] and h_res['version']=='0.9.1' and h_res['busy'] is False
            pcm=lambda body: urllib.request.urlopen(urllib.request.Request(f'http://127.0.0.1:{app.PORT}/api/v1/aily/pc_model',data=json.dumps(body).encode(),headers=api_hdr),timeout=5)
            pm=json.loads(pcm({}).read().decode()); assert pm['up'] is False and isinstance(pm['models'],list)  # PC off in this test
            try: pcm({'file':'../x.gguf'}); raise AssertionError('unknown PC model accepted')
            except urllib.error.HTTPError as e: assert e.code==400
            try:
                urllib.request.urlopen(urllib.request.Request(f'http://127.0.0.1:{app.PORT}/api/v1/aily/pc_model',data=b'{}'),timeout=5); raise AssertionError('unauthenticated pc_model')
            except urllib.error.HTTPError as e: assert e.code==401
            def remember_api(**fields):
                payload={'content':'개인 소송 증거 목록 정리 메모','space':'personal',
                         'fact_type':'confirmed_fact','source':'float_chat:test'}
                payload.update(fields)
                req=urllib.request.Request(f'http://127.0.0.1:{app.PORT}/api/v1/aily/remember',
                                           data=json.dumps(payload).encode(),headers=api_hdr)
                with urllib.request.urlopen(req,timeout=5) as response:
                    return json.load(response)
            for fields in ({}, {'user_confirmed':True,'fact_type':'ai_analysis'},
                           {'user_confirmed':True,'content':'가'*501}, {'user_confirmed':True,'space':'hq'}):
                try:
                    remember_api(**fields)
                    raise AssertionError('unconfirmed room memory saved')
                except urllib.error.HTTPError as e:
                    assert e.code==400
            rem_res=remember_api(user_confirmed=True)
            assert rem_res['ok'] and rem_res['verified'] and rem_res['space']=='personal'
            with app.old.connect() as c:
                c.execute('INSERT INTO v04_memory(title,content,created) VALUES(?,?,?)',
                          ('[space:hq][ai_analysis] 보관 응답','[source:float_chat:test]\n내일 할 일 보관 응답',time.time()))
                c.execute('INSERT INTO v04_memory(title,content,created) VALUES(?,?,?)',
                          ('[space:personal][claim] 개인 보관','[source:float_chat:test]\n개인 보관 원문',time.time()))
            assert all('보관' not in row['title'] for row in app.memory_rows())
            def memory_request(prompt, allowed):
                payload={'prompt':prompt,'room_id':'test','allow_memory_write':allowed}
                request=urllib.request.Request(f'http://127.0.0.1:{app.PORT}/api/v1/aily/stream',
                                               data=json.dumps(payload).encode(),headers=api_hdr)
                with urllib.request.urlopen(request,timeout=5) as response:
                    rows=response.read().decode('utf-8').splitlines()
                assert 'data: [DONE]' in rows
                return json.loads(rows[0][5:])['meta']
            prompt='sample-shop 작업을 HQ 기억에 기록해 주세요. 추천 배너 네 장 확인.'
            for query,allowed in ((prompt,False),('HQ 기억에 기록해 주세요.',True),
                                  ('HQ 기억에 기록: 방금 작업',False),  # AI relay "기억해 주세요" now gets an ordinary answer, not a save
                                  ('HQ 기억에 기록: 개인 소송 증거 목록',True)):
                assert 'memory_receipt' not in memory_request(query,allowed)
            receipt=memory_request(prompt,True)['memory_receipt']
            assert receipt['verified'] and receipt['space']=='hq' and receipt['fact_type']=='confirmed_fact'
            with app.old.connect() as c:
                stored=c.execute('SELECT content FROM v04_memory WHERE id=?',(receipt['id'],)).fetchone()
            assert stored[0]=='[source:float_chat:test]\n추천 배너 네 장 확인.'
            for prompt,space,expected,excluded in (
                ('코덱스에게 이 작업을 위임해 주세요','personal','다른 AI에게 일 맡기기를 하지 않습니다','memory_receipt'),
                ('기억 목록','hq','추천 배너 네 장 확인','개인 소송 증거 목록 정리 메모'),
                ('기억 목록','personal','개인 소송 증거 목록 정리 메모','추천 배너 네 장 확인'),
                ('기억 목록','hq','추천 배너 네 장 확인','보관 응답'),
                ('보관 대화 목록','hq','보관 응답','개인 보관 원문'),
                ('보관 대화 목록','personal','개인 보관 원문','보관 응답'),
                ('내일 할 일','hq','할 일 브리핑','보관 응답'),
            ):
                payload={'prompt':prompt,'room_id':'test','space':space}
                request=urllib.request.Request(f'http://127.0.0.1:{app.PORT}/api/v1/aily/stream',
                                               data=json.dumps(payload).encode(),headers=api_hdr)
                with urllib.request.urlopen(request,timeout=5) as response:
                    answer=response.read().decode('utf-8')
                assert '"model": "python-rule"' in answer and expected in answer and excluded not in answer
            # A finished hand-off from the room becomes an unverified Skill; legal material and unknown AIs do not.
            def handoff_skill(body,headers=api_hdr):
                req=urllib.request.Request(app.ORIGIN+'/api/v1/aily/handoff_skill',data=json.dumps(body).encode(),headers=headers)
                try:
                    with urllib.request.urlopen(req,timeout=5) as r: return json.load(r)
                except urllib.error.HTTPError as e: return {'http':e.code}
            hs=handoff_skill({'provider':'codex','task':'경쟁사 4곳 공개 상품 가격 비교','result':'의자 10종 가격표 작성 완료'})
            sk_row=[s for s in app.idx.list_skills(connect_fn=app.old.connect) if s['id']==hs['id']][0]
            assert hs['saved'] and sk_row['source_note']=='float_chat:codex' and sk_row['name'].startswith('[맡긴 결과]') and '미검증' in sk_row['steps'], sk_row
            assert handoff_skill({},headers={})=={'http':401}
            assert handoff_skill({'provider':'codex','task':'소송 판결문 추심금 정리','result':'정리함'})['saved'] is False
            assert handoff_skill({'provider':'codex','task':'자료 분류','result':'가'*2500+'\n소송 판결문'})['saved'] is False
            assert handoff_skill({'provider':'ssh','task':'a','result':'b'})=={'http':400}
            app.idx.delete_skill(hs['id'],connect_fn=app.old.connect)
            # A room draft runs as a normal chat, only from shared records
            search=app.idx.search_index
            app.idx.search_index=lambda *a,**k:{'cached':False,'hits':[{'path':'D:/control/a.md','name':'a.md','heading':'배포','content':'배포했다. 검증은 미완료다.','line_start':1,'line_end':1}]}
            def room(prompt,**extra):
                request=urllib.request.Request(f'http://127.0.0.1:{app.PORT}/api/v1/aily/stream',data=json.dumps({'prompt':prompt,'room_id':'test','model':'normal',**extra}).encode(),headers=api_hdr)
                with urllib.request.urlopen(request,timeout=25) as response: rows=response.read().decode('utf-8').splitlines()
                assert rows[-2]=='data: [DONE]'
                return ''.join(json.loads(r[5:])['choices'][0]['delta']['content'] for r in rows if r.startswith('data: {"choices"'))
            try:
                answer=room('배포 보고 메일 써 주세요'); saved=app.old.history(app.old.chats()[0]['id'])
                assert answer.startswith('첫 번째 두 번째 완료') and answer.endswith('- 검증은 미완료다.') and saved[-1]['content']==answer,answer
                assert '이어서 생성' in room('LENGTHTEST 배포 보고 메일 써 주세요')
                for prompt,extra in (('배포 보고 메일 써 주세요',{'space':'personal'}),('D:/a/b.md 파일로 보고서 작성해줘',{}),('배포가 뭐야?',{})):
                    reply=room(prompt,**extra); assert reply and '이 톡방에서 AILY는' not in reply,reply  # the room now answers general requests
            finally: app.idx.search_index=search
            # Rule-based NL command via /api/v1/aily/stream (SSE, nl_handled=True)
            sse_nl=urllib.request.urlopen(urllib.request.Request(f'http://127.0.0.1:{app.PORT}/api/v1/aily/stream',data=json.dumps({'prompt':'너는 어떤 모델이고 뭘 할 수 있어?','model':'auto'}).encode(),headers=api_hdr),timeout=10).read().decode('utf-8')
            nl_events=[json.loads(ln[5:].strip()) for ln in sse_nl.splitlines() if ln.startswith('data:') and ln[5:].strip()!='[DONE]']
            assert nl_events[0]['meta']['nl_handled'] is True and nl_events[0]['meta']['job_id']
            assert any('AILY' in (ev.get('choices',[{}])[0].get('delta',{}).get('content','')) for ev in nl_events[1:])
            # LLM stream via /api/v1/aily/stream (SSE, nl_handled=False)
            sse_llm=urllib.request.urlopen(urllib.request.Request(f'http://127.0.0.1:{app.PORT}/api/v1/aily/stream',data=json.dumps({'prompt':'오늘 날씨 요약해줘','model':'fast','space':'personal'}).encode(),headers=api_hdr),timeout=15).read().decode('utf-8')
            llm_events=[json.loads(ln[5:].strip()) for ln in sse_llm.splitlines() if ln.startswith('data:') and ln[5:].strip()!='[DONE]']
            assert llm_events[0]['meta']['nl_handled'] is False and llm_events[0]['meta']['space']=='personal' and llm_events[0]['meta']['model']=='fast'
            assert any((ev.get('choices',[{}])[0].get('delta',{}).get('content','')) for ev in llm_events[1:])
            # A secret in the question is redacted on both search inputs (was a 400 KeyError)
            sse_sec=urllib.request.urlopen(urllib.request.Request(f'http://127.0.0.1:{app.PORT}/api/v1/aily/stream',data=json.dumps({'prompt':'password: hunter2secret sample-shop 배포 요약','model':'fast','space':'hq'}).encode(),headers=api_hdr),timeout=15).read().decode('utf-8')
            assert '"nl_handled": false' in sse_sec and 'hunter2secret' not in sse_sec
            # A busy AILY waits for its turn: wait_turn returns as soon as the running job clears.
            app.ACTIVE='fake-busy-job'; threading.Timer(1.0,lambda:setattr(app,'ACTIVE',None)).start()
            t0=time.monotonic(); app.wait_turn(10); assert app.ACTIVE is None and 0.5<time.monotonic()-t0<5
            wait_turn=app.wait_turn; app.wait_turn=lambda limit=0:None  # still 409 once the wait runs out
            # 409 busy check while ACTIVE lock is held
            with app.LOCK:
                app.ACTIVE='fake-busy-job'
                app.JOBS['fake-busy-job']={'id':'fake-busy-job','chat':'test','state':'running','cancel':threading.Event()}
            try:
                try:
                    urllib.request.urlopen(urllib.request.Request(f'http://127.0.0.1:{app.PORT}/api/v1/aily/stream',data=json.dumps({'prompt':'바쁠 때 테스트','model':'fast'}).encode(),headers=api_hdr),timeout=5)
                    raise AssertionError('busy stream did not return 409')
                except urllib.error.HTTPError as e:
                    assert e.code==409 and json.loads(e.read().decode())['error']=='busy'
                can_res=json.loads(urllib.request.urlopen(urllib.request.Request(f'http://127.0.0.1:{app.PORT}/api/v1/aily/cancel',data=json.dumps({'job_id':'fake-busy-job'}).encode(),headers=api_hdr),timeout=5).read().decode())
                assert can_res['ok'] and can_res['cancelled'] is True
            finally:
                with app.LOCK:
                    app.ACTIVE=None; app.JOBS.pop('fake-busy-job',None)
        finally: web.shutdown(); web.server_close()
        g.stop_child(); server.shutdown(); server.server_close()
    print('통과: 기존 DB, 인증, 모델 전환, 4096·8192 설정, 스트리밍, 절 우선 및 검색, 기억, 캐시, 중단, 이어쓰기, 긴 질문, 대화 삭제, v0.5 증분색인·캐시, v0.6 Skills, v0.7 읽기전용도구·승인실행·감사, v0.8 오케스트레이터, 웹 API')
if __name__=='__main__':
    atexit.register(g.stop_child)
    mock_providers = {
        name: {'installed': True, 'authenticated': True, 'callable': True, 'usage': 'UNKNOWN', 'path': None}
        for name in orch.PROVIDERS
    }
    with patch.object(orch, 'detect_providers', return_value=mock_providers):
        main()
