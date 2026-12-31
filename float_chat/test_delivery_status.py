import unittest,json,tempfile,threading,urllib.request
from pathlib import Path
from unittest.mock import patch
from http.server import ThreadingHTTPServer
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
import delivery_status as d
import engine as eng,ext_api
from room_tools import RoomTools
class DisplayTest(unittest.TestCase):
 def test_distinct_states(self):
  self.assertEqual(d.message_display('done','user','user')['state'],'delivered')
  self.assertEqual(d.message_display('done','assistant','outside',{'external_agent':True})['state'],'delivered')
  self.assertEqual(d.message_display('done','assistant','codex')['state'],'completed')
  for value,expected in [('queued','queued'),('streaming','running'),('running','running'),('failed','failed'),('limited','failed'),('cancelled','stopped'),('stopped','stopped'),('unknown','unknown')]:
   self.assertEqual(d.message_display(value,'assistant','codex')['state'],expected)
  self.assertEqual(d.message_display('done','system','system')['state'],'recorded')
 def test_receipt(self):
  for requested,queued,state in [(['codex'],['codex'],'queued'),(['codex'],[],'not_queued'),([],[],'not_requested')]:
   x=d.dispatch_receipt(requested,queued);self.assertEqual(x['dispatch_state'],state);self.assertEqual(x['delivery_state'],'delivered');self.assertFalse(x['execution_started'])
 def test_native_mobile_command_id_metadata(self):
  import types
  from unittest.mock import MagicMock
  import app
  fake=types.SimpleNamespace(room_id='main',_closing=False,engine=MagicMock(),_relay_stopped_rooms=set(),_append_if_viewing=MagicMock(),_viewing=lambda room:False)
  fake.engine.room_archived.return_value=False
  fake.engine.resolve_room_mentions.return_value=([],'fixture')
  fake.engine.add_message.return_value={'id':'synthetic'}
  app.FloatingChatWindow._send_text(fake,'fixture',from_mobile=True,room_id='main',command_id='a'*16)
  self.assertEqual(fake.engine.add_message.call_args_list[0].kwargs['meta'],{'queue_command_id':'a'*16})
  fake.engine.add_message.reset_mock()
  app.FloatingChatWindow._send_text(fake,'fixture',from_mobile=True,room_id='main',command_id='invalid')
  self.assertIsNone(fake.engine.add_message.call_args_list[0].kwargs['meta'])
 def test_actual_external_queue_and_read(self):
  with tempfile.TemporaryDirectory() as tmp:
   db=Path(tmp)/'fixture.sqlite3';tok=Path(tmp)/'tokens.json';engine=eng.FloatChatEngine(db_path=db)
   with patch.object(eng.FloatChatEngine,'configured_agents',return_value=[{'agent_id':'agy','configured':True}]):
    room=engine.get_rooms()[0]['id'];RoomTools(engine).assign_member(room,{'agent_id':'agy','display_name':'AGY','role':'review'})
    token=ext_api.issue_token('fixture_bot','Fixture',tokens_file=tok);srv=ThreadingHTTPServer(('127.0.0.1',0),ext_api.make_handler(db_path=db,tokens_file=tok));threading.Thread(target=srv.serve_forever,daemon=True).start()
    try:
     url='http://127.0.0.1:'+str(srv.server_port)+'/api/ext/rooms/'+room+'/messages'
     def post(content):
      req=urllib.request.Request(url,data=json.dumps({'content':content}).encode(),headers={'Authorization':'Bearer '+token,'Content-Type':'application/json'},method='POST')
      with urllib.request.urlopen(req,timeout=5) as resp:return json.load(resp)
     normal=post('hello fixture');self.assertFalse(normal['triggered']);self.assertEqual(normal['execution_receipt']['dispatch_state'],'not_requested')
     queued=post('@agy please review fixture');self.assertTrue(queued['triggered']);self.assertEqual(queued['execution_receipt']['dispatch_state'],'queued');self.assertFalse(queued['execution_receipt']['execution_started'])
     self.assertEqual(len(engine.pop_pending_commands(room)),1)
     req=urllib.request.Request(url,headers={'Authorization':'Bearer '+token})
     with urllib.request.urlopen(req,timeout=5) as resp:items=json.load(resp)['messages']
     self.assertTrue(all(x['display_state']=='delivered' and 'meta_json' not in x for x in items))
    finally:srv.shutdown();srv.server_close()
if __name__=='__main__':unittest.main()
