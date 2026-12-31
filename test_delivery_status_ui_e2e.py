"""Public status UI: synthetic local-only fixture; no model dispatch or remote access."""
from pathlib import Path
import os,sys,tempfile,threading,re
from http.server import ThreadingHTTPServer
os.environ['QT_QPA_PLATFORM']='offscreen'
ROOT=Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT/'float_chat'))
import engine,mobile_server
from playwright.sync_api import sync_playwright
from PySide6.QtWidgets import QApplication,QWidget,QVBoxLayout
from app import MessageBubble
OUT=ROOT/'status-qa';OUT.mkdir(exist_ok=True)
with tempfile.TemporaryDirectory() as td:
 eng=engine.FloatChatEngine(db_path=Path(td)/'fixture.sqlite3')
 for who,role,content,status,meta in [
  ('user','user','Fixture delivered','done',None),
  ('fixture-bot','assistant','Fixture external delivered','done',{'external_agent':True}),
  ('codex','assistant','Fixture executing','running',None),
  ('claude','assistant','Fixture completion','done',None),
  ('agy','assistant','Fixture failure','failed',None),
  ('codex','assistant','Fixture cancelled','cancelled',None)]:
  eng.add_message('main',who,role,content,status=status,meta=meta)
 srv=mobile_server.MobileWebServer(eng,token='synthetic-owner-test-token',port=0)
 srv._httpd=ThreadingHTTPServer(('127.0.0.1',0),srv._make_handler())
 threading.Thread(target=srv._httpd.serve_forever,daemon=True).start()
 url='http://127.0.0.1:'+str(srv._httpd.server_port)
 try:
  with sync_playwright() as pw:
   browser=pw.chromium.launch(headless=True)
   for w,h in [(390,844),(1440,900)]:
    page=browser.new_page(viewport={'width':w,'height':h})
    page.route('**/*',lambda x:x.continue_() if x.request.url.startswith(url) else x.abort())
    page.goto(url+'/?token=synthetic-owner-test-token')
    page.wait_for_function("document.querySelectorAll('#feed article').length>=6")
    checks=[('Fixture delivered','전달됨'),('Fixture external delivered','전달됨'),('Fixture executing','실행 중'),('Fixture completion','완료'),('Fixture failure','실패'),('Fixture cancelled','중지됨')]
    for content,label in checks:
     assert label in page.locator('#feed article').filter(has_text=content).locator('.time').inner_text(),(content,label)
    assert '자동 재시도하지 않습니다' in page.locator('#feed article').filter(has_text='Fixture failure').inner_text()
    page.locator('#txt').fill('synthetic status request '+str(w))
    with page.expect_response(lambda r:'/api/send' in r.url) as wait:page.locator('button.send').click()
    response=wait.value.json();assert response['execution_receipt']['delivery_state']=='queued' and not response['execution_receipt']['execution_started']
    page.wait_for_function("document.getElementById('sendReceipt').textContent.includes('전달 확인 대기')")
    page.screenshot(path=str(OUT/f'web-queued-{w}.png'))
    cmds=eng.pop_pending_commands('main');assert len(cmds)==1
    # Simulate the existing native consumer without invoking a model.
    eng.add_message('main','user','user',cmds[0]['payload'],meta={'queue_command_id':cmds[0]['id']})
    page.evaluate('poll()')
    page.wait_for_function("document.getElementById('sendReceipt').textContent.includes('메시지 전달됨')")
    assert page.evaluate('document.documentElement.scrollWidth-innerWidth')==0
    page.screenshot(path=str(OUT/f'web-delivered-{w}.png'))
    # A consumed command without a matching message remains uncertain, never resent.
    page.locator('#txt').fill('synthetic undelivered request '+str(w))
    with page.expect_response(lambda r:'/api/send' in r.url) as wait:page.locator('button.send').click()
    missing_id=wait.value.json()['id']
    page.wait_for_function("document.getElementById('sendReceipt').textContent.includes('전달 확인 대기')")
    missing=eng.pop_pending_commands('main');assert len(missing)==1 and missing[0]['id']==missing_id
    eng.add_message('main','user','user','unmatched synthetic display',meta={'queue_command_id':'b'*16})
    page.evaluate('poll()')
    page.wait_for_function("document.getElementById('sendReceipt').textContent.includes('전달 확인 대기')")
    assert page.evaluate('(id)=>pendingSendQueue.has(id)',missing_id)
    page.route(re.compile(r'/api/messages(?:\?|$)'),lambda r:r.abort())
    page.evaluate("(id)=>{const item=pendingSendQueue.get(id);item.receivedAt=performance.now()-120001;}",missing_id)
    page.wait_for_function("document.getElementById('sendReceipt').textContent.includes('전달 상태 미확인')")
    assert not page.evaluate('(id)=>pendingSendQueue.has(id)',missing_id)
    assert eng.pop_pending_commands('main')==[], 'no automatic resend'
    page.screenshot(path=str(OUT/f'web-uncertain-{w}.png'))
    page.close()
   browser.close()
 finally:srv.stop()
app=QApplication.instance() or QApplication([])
panel=QWidget();layout=QVBoxLayout(panel)
for sender,role,status,label,meta in [('user','user','done','전달됨',{}),('fixture','assistant','done','전달됨',{'external_agent':True}),('codex','assistant','running','실행 중',{}),('claude','assistant','done','완료',{}),('agy','assistant','failed','실패',{})]:
 bubble=MessageBubble('synthetic',sender,'Synthetic UI',status=status,role=role,meta=meta)
 assert label in bubble.meta_lbl.text(),(status,bubble.meta_lbl.text());layout.addWidget(bubble)
panel.resize(620,520);panel.show();app.processEvents();panel.grab().save(str(OUT/'native-status-fixture.png'));panel.close()
print('Actual public browser 390/1440 receipt transitions and native Qt bubble states PASS; synthetic no-model fixture')
