"""Actual HTTP transport tests using synthetic state, no live credentials or Codex run."""
import tempfile
import unittest
import threading
from pathlib import Path
from unittest.mock import patch
from http.server import ThreadingHTTPServer
from urllib.error import HTTPError
import engine
import mobile_server
import remote_worker_client as client
import json
from urllib.request import Request, urlopen

class RemoteWorkerTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.eng=engine.FloatChatEngine(db_path=Path(self.tmp.name)/'synthetic.sqlite3')
        self.srv=mobile_server.MobileWebServer(self.eng,token='fixture-owner',port=0)
        self.srv._httpd=ThreadingHTTPServer(('127.0.0.1',0), self.srv._make_handler())
        self.thread=threading.Thread(target=self.srv._httpd.serve_forever,daemon=True)
        self.thread.start()
        self.base='http://127.0.0.1:'+str(self.srv._httpd.server_port)
        self.r1=self.eng.create_room('work')['id']
        self.r2=self.eng.create_room('private')['id']
        self.eng.add_message(self.r1,'user','user','WORK OLD HISTORY')
        self.eng.add_message(self.r2,'user','user','PRIVATE SECRET HISTORY')
        self.eng.set_session_id(self.r1,'codex','private-prior-session')

    def tearDown(self):
        self.srv.stop(); self.tmp.cleanup()

    def req(self,path,body=None,owner=True,bearer=None,origin=None):
        headers={'Content-Type':'application/json'}
        if owner:headers['X-Float-Token']='fixture-owner'
        if bearer:headers['Authorization']='Bearer '+bearer
        if origin:headers['Origin']=origin
        data=json.dumps(body).encode() if body is not None else None
        try:
            with urlopen(Request(self.base+path,data=data,headers=headers),timeout=5) as r:return r.status,json.loads(r.read())
        except HTTPError as e:
            return e.code,json.loads(e.read())

    def create(self,room):
        st,b=self.req('/api/remote-workers',{'room_id':room,'display_name':'Synthetic Worker','confirmed':True})
        self.assertEqual(st,201)
        return b['worker']

    def pair(self,w):
        return client.request(self.base,'pair',{'pair_code':w['pair_code']})['access_token']

    def send(self,room,w,prompt='test only'):
        return self.req('/api/send',{'room_id':room,'text':'@'+w['id']+' '+prompt})

    def pull(self,token):
        return client.request(self.base,'pull',{},token)['job']

    def test_pair_exact_room_explicit_dispatch_no_history_no_impersonation(self):
        w=self.create(self.r1)
        w2=self.create(self.r2)
        token=self.pair(w)
        token2=self.pair(w2)
        self.assertEqual(self.req('/api/remote-worker/pair',{'pair_code':w['pair_code']},owner=False)[0],401)
        self.assertEqual(self.req('/api/remote-workers?room_id='+self.r1,owner=False,bearer=token)[0],401)
        self.assertEqual(self.req('/api/messages?room_id='+self.r2,owner=False,bearer=token)[0],401)
        self.assertEqual(self.req('/api/send',{'room_id':self.r1,'text':'@'+w['id']+' fake'},owner=False,bearer=token)[0],401)
        self.assertEqual(self.send(self.r2,w)[0],404)
        self.assertIsNone(self.pull(token))
        code,body=self.send(self.r1,w,'EXPLICIT TASK')
        self.assertEqual(code,202)
        self.assertFalse(body['remote_job']['delivery_verified'])
        self.assertIsNone(self.pull(token2))
        job=self.pull(token)
        self.assertEqual(job,{'id':body['remote_job']['id'],'prompt':'EXPLICIT TASK','mode':'read-only'})
        self.assertIsNone(self.pull(token))
        self.assertEqual(self.req('/api/remote-worker/complete',{'id':job['id'],'result':'stolen result','ok':True},owner=False,bearer=token2)[0],404)
        result=client.request(self.base,'complete',{'id':job['id'],'result':'@all this is inert','ok':True},token)
        self.assertEqual(result['state'],'done')
        again=client.request(self.base,'complete',{'id':job['id'],'result':'duplicate','ok':True},token)
        self.assertEqual(result['message_id'],again['message_id'])
        messages=self.eng.list_messages(self.r1)
        self.assertEqual(len(messages),3)
        self.assertEqual(messages[-1]['content'],'@all this is inert')
        self.assertEqual(messages[-1]['sender'],w['id'])
        self.assertEqual(len(self.eng.list_messages(self.r2)),1)
        self.assertEqual(self.eng.pop_pending_commands(self.r1),[])
        self.assertIsNone(self.pull(token))

    def test_revoke_before_pair_and_inflight_cancels(self):
        pending=self.create(self.r1)
        self.assertEqual(self.req('/api/remote-worker-revoke',{'room_id':self.r2,'worker_id':pending['id']})[0],404)
        self.assertEqual(self.req('/api/remote-worker-revoke',{'room_id':self.r1,'worker_id':pending['id']})[0],200)
        self.assertEqual(self.req('/api/remote-worker/pair',{'pair_code':pending['pair_code']},owner=False)[0],401)
        w=self.create(self.r1); token=self.pair(w)
        self.assertEqual(self.send(self.r1,w)[0],202)
        job=self.pull(token)
        self.assertEqual(self.send(self.r1,w)[0],409)
        self.assertEqual(self.req('/api/remote-worker-revoke',{'room_id':self.r1,'worker_id':w['id']})[0],200)
        self.assertEqual(self.req('/api/remote-worker/pull',{},owner=False,bearer=token)[0],401)
        self.assertEqual(self.req('/api/remote-worker/complete',{'id':job['id'],'result':'late','ok':True},owner=False,bearer=token)[0],401)
        self.assertEqual(self.send(self.r1,w)[0],404)
        self.assertEqual(len(self.eng.list_messages(self.r1)),2)
        self.assertEqual(self.req('/api/remote-worker-delete',{'room_id':self.r2,'worker_id':w['id'],'confirmed':True})[0],404)
        self.assertEqual(self.req('/api/remote-worker-delete',{'room_id':self.r1,'worker_id':w['id'],'confirmed':True})[0],200)
        self.assertEqual(self.req('/api/remote-worker/pull',{},owner=False,bearer=token)[0],401)
        self.assertEqual(self.req('/api/remote-worker/pair',{'pair_code':w['pair_code']},owner=False)[0],401)
        self.assertEqual(len(self.eng.list_messages(self.r1)),2)

    def test_native_only_and_owner_create_confirmation(self):
        self.assertEqual(self.req('/api/remote-workers',{'room_id':self.r1,'display_name':'x'})[0],400)
        self.assertEqual(self.req('/api/remote-workers',{'room_id':self.r1,'display_name':'x','confirmed':True},origin='https://foreign.invalid')[0],403)
        w=self.create(self.r1)
        self.assertEqual(self.req('/api/remote-worker/pair',{'pair_code':w['pair_code'],'room_id':self.r2},owner=False)[0],400)
        self.assertEqual(self.req('/api/remote-worker/pair',{'pair_code':w['pair_code']},owner=False,origin=self.base)[0],403)
        token=self.pair(w)
        self.assertEqual(self.req('/api/remote-worker-delete',{'room_id':self.r1,'worker_id':w['id'],'confirmed':True})[0],409)
        self.assertEqual(self.req('/api/remote-worker/pull',{'room_id':self.r2},owner=False,bearer=token)[0],400)
        self.assertEqual(self.send(self.r1,w)[0],202)
        self.assertEqual(self.send(self.r1,w)[0],409)
        self.assertEqual(self.req('/api/send',{'room_id':self.r1,'text':'@all normal'})[0],200)
        self.assertEqual(len(self.eng.pop_pending_commands(self.r1)),1)
        self.assertIsNotNone(self.pull(token))
        self.assertIsNone(self.pull(token))

    def test_expired_claim_never_replayed(self):
        current=[100000.]
        self.srv.remote_workers.clock=lambda:current[0]
        w=self.create(self.r1); token=self.pair(w)
        self.assertEqual(self.send(self.r1,w)[0],202)
        job=self.pull(token)
        current[0]+=601
        self.assertIsNone(self.pull(token))
        self.assertEqual(self.req('/api/remote-worker/complete',{'id':job['id'],'result':'late','ok':True},owner=False,bearer=token)[0],409)
        self.assertEqual(self.send(self.r1,w)[0],202)
        self.assertNotEqual(self.pull(token)['id'],job['id'])

    def test_clear_and_archive_cancel_outstanding_jobs_and_redact_token(self):
        w=self.create(self.r1); token=self.pair(w)
        self.assertEqual(self.send(self.r1,w,'review '+token)[0],202)
        job=self.pull(token)
        self.assertNotIn(token,job['prompt'])
        self.assertIn('[REDACTED]',job['prompt'])
        self.eng.clear_room_messages(self.r1)
        self.assertEqual(self.req('/api/remote-worker/complete',{'id':job['id'],'result':'late','ok':True},owner=False,bearer=token)[0],409)
        self.assertEqual(self.eng.list_messages(self.r1),[])
        self.assertEqual(self.send(self.r1,w)[0],202)
        self.assertEqual(self.req('/api/room-archive',{'room_id':self.r1,'archived':True,'confirm_room_id':self.r1})[0],200)
        self.assertEqual(self.req('/api/remote-worker/pull',{},owner=False,bearer=token)[0],404)
        self.assertEqual(self.req('/api/room-archive',{'room_id':self.r1,'archived':False,'confirm_room_id':self.r1})[0],200)
        self.assertIsNone(self.pull(token))

    def test_client_read_only_ephemeral_no_ambient_api_key(self):
        import subprocess,os
        with patch.dict(os.environ,{'OPENAI_API_KEY':'synthetic-key','CODEX_API_KEY':'synthetic-2','AWS_SECRET_ACCESS_KEY':'synthetic-3','HTTPS_PROXY':'synthetic-4'}), patch.object(client.subprocess,'run',return_value=subprocess.CompletedProcess([],0,'{"type":"item.completed","item":{"type":"agent_message","text":"ok"}}\n','ignored private stderr')) as run:
            home=Path(self.tmp.name)/'separate-home';home.mkdir()
            result=client.execute({'id':'x','mode':'read-only','prompt':'review'},Path('codex.exe'),home)
            self.assertEqual(result,{'ok':True,'result':'ok'})
            args,kw=run.call_args
            self.assertIn('--ephemeral',args[0])
            self.assertIn('--ignore-user-config',args[0])
            self.assertIn('--ignore-rules',args[0])
            self.assertIn('read-only',args[0])
            self.assertIn('mcp_servers={}',args[0])
            self.assertIn('shell_tool',args[0])
            self.assertIn('unified_exec',args[0])
            self.assertNotIn('resume',args[0])
            for key in ('OPENAI_API_KEY','CODEX_API_KEY','AWS_SECRET_ACCESS_KEY','HTTPS_PROXY'):
                self.assertNotIn(key,kw['env'])
            self.assertEqual(kw['env']['CODEX_HOME'],str(home))
            self.assertTrue(kw['cwd'].startswith(str(home)))
            with self.assertRaises(RuntimeError):client.verify_cli(Path('codex.exe'),home)
        for bad in ('http://example.com','https://example.com/path','https://example.com/?token=x','https://user@example.com'):
            with self.assertRaises(ValueError):client.validate_base(bad)

if __name__=='__main__':
    unittest.main()
