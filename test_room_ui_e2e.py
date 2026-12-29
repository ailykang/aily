
from pathlib import Path
import sys,tempfile,threading,json,os
from http.server import ThreadingHTTPServer
sys.path.insert(0,str(Path(__file__).parent/'float_chat'))
import mobile_server, engine,room_tools
from unittest.mock import patch
from playwright.sync_api import sync_playwright
engine.FloatChatEngine.configured_agents=lambda self:[{"agent_id":a,"display_name":n,"icon":n[0],"configured":True,"availability":"configured_unverified"} for a,n in [("codex","Codex"),("claude","Claude")]]
base=Path(os.environ.get("AILY_TEST_ARTIFACTS",tempfile.mkdtemp(prefix="aily-ui-test-")))
base.mkdir(parents=True,exist_ok=True)
results=[]
with tempfile.TemporaryDirectory() as td:
 eng=engine.FloatChatEngine(db_path=Path(td)/'fixture.sqlite3')
 eng.add_message('main','user','user','Synthetic main message')
 srv=mobile_server.MobileWebServer(eng,token='synthetic-owner-credential',port=0)
 srv._httpd=ThreadingHTTPServer(('127.0.0.1',0),srv._make_handler())
 thread=threading.Thread(target=srv._httpd.serve_forever,daemon=True);thread.start()
 url='http://127.0.0.1:'+str(srv._httpd.server_port)
 try:
  with sync_playwright() as pw:
   browser=pw.chromium.launch(headless=True)
   for width,height in [(360,780),(390,844),(1440,960)]:
    page=browser.new_page(viewport={'width':width,'height':height})
    errors=[];posts=[];external=[]
    page.on('pageerror',lambda e:errors.append(str(e)))
    page.on('request',lambda r:posts.append(r.url) if r.method=='POST' and '/api/room-read' not in r.url else None)
    page.on('request',lambda r:external.append(r.url) if not r.url.startswith(url) else None)
    page.goto(url+'/?token=synthetic-owner-credential')
    page.locator('#roomTitle').wait_for()
    page.wait_for_function("document.getElementById('roomSel').options.length>0")
    assert 'token=' not in page.url
    page.locator("button[onclick=\"openTools('room')\"]").click()
    page.locator('#newRoomName').fill('Synthetic Room '+str(width))
    page.locator('#newRoomPurpose').fill('Local QA only')
    page.locator('#createRoomBtn').click()
    page.wait_for_function("document.querySelector('#roomTitle').textContent.includes('Synthetic Room')")
    rid=page.locator('#roomSel').input_value()
    assert page.locator('#feed').inner_text()==''
    assert eng.get_setting(rid,'exec_mode')=='read-only'
    page.locator("button[onclick=\"openTools('name')\"]").click()
    page.locator('#renameRoomName').fill('Renamed Room '+str(width))
    page.locator('#renameRoomBtn').click()
    page.wait_for_function("document.querySelector('#roomTitle').textContent.includes('Renamed Room')")
    assert page.locator('#roomSel').input_value()==rid
    page.locator("button[onclick=\"openTools('name')\"]").click()
    page.locator("button.tool-item[onclick=\"openTools('workspace')\"]").click()
    page.locator('#workspaceName').fill('EXAMPLE Studio '+str(width))
    page.screenshot(path=str(base/f'workspace-{width}.png'))
    page.locator('#workspaceNameBtn').click()
    page.wait_for_function("document.title.includes('EXAMPLE Studio')")
    page.reload()
    page.wait_for_function("document.title.includes('EXAMPLE Studio')")
    page.wait_for_function("document.querySelector('#roomTitle').textContent.includes('Renamed Room')")
    assert page.locator('#roomSel').input_value()==rid
    page.screenshot(path=str(base/f'renamed-{width}.png'))
    page.locator("button[onclick=\"openTools('team')\"]").click()
    for aid,name,role in [('codex','Codex','Implementation'),('claude','Claude','Review')]:
     page.locator('#memberId').select_option(aid);page.locator('#memberName').fill(name);page.locator('#memberRole').fill(role)
     page.locator('#saveMemberBtn').click()
     page.locator('#memberList').get_by_text(name,exact=False).wait_for()
    page.screenshot(path=str(base/f'team-{width}.png'))
    count=len(posts)
    page.locator('#memberList').get_by_text('Codex',exact=False).click()
    assert '@codex ' in page.locator('#txt').input_value()
    page.locator("button[onclick=\"openTools('team')\"]").click()
    page.locator('#memberList').get_by_text('Claude',exact=False).click()
    assert '@claude ' in page.locator('#txt').input_value() and '@codex ' in page.locator('#txt').input_value()
    assert len(posts)==count
    assert eng.pop_pending_commands(rid)==[]
    page.locator("button[onclick=\"openTools('docs')\"]").click()
    page.locator('#docTitle').fill('Synthetic QA document')
    page.locator('#docMarkdown').fill('# Review\n\n<svg onload=alert(1)> raw text')
    page.locator('#saveDocBtn').click()
    page.wait_for_function("document.querySelector('#docRevision').textContent.includes('1')")
    page.screenshot(path=str(base/f'document-{width}.png'))
    page.locator('.tool-close').click()
    page.locator("button[onclick=\"openTools('team')\"]").click()
    page.locator("button[onclick=\"openTools('invite')\"]").click()
    page.locator('#inviteName').fill('Synthetic guest')
    page.locator('#createInviteBtn').click()
    page.locator('#inviteCodeBox').wait_for()
    assert page.locator('#inviteCode').input_value()
    code=page.locator('#inviteCode').input_value()
    guest=browser.new_context(viewport={'width':width,'height':height})
    guestpage=guest.new_page()
    guestpage.goto(url+'/guest')
    guestpage.screenshot(path=str(base/f'guest-entry-{width}.png'))
    guestpage.locator('#code').fill(code)
    with guestpage.expect_response(lambda r:'/api/guest/accept' in r.url) as result:
     guestpage.locator('#join').click()
    r=result.value;assert r.ok,r.text()
    token=r.json()['guest']['access_token']
    guestpage.locator('#chat').wait_for()
    assert guestpage.locator('#post').is_hidden()
    assert guestpage.locator('#feed').inner_text()==''
    assert guestpage.evaluate("localStorage.length+sessionStorage.length")==0
    guestpage.screenshot(path=str(base/f'guest-room-{width}.png'))
    headers={'Authorization':'Bearer '+token}
    assert guest.request.get(url+'/api/guest/room',headers=headers).ok
    assert guest.request.post(url+'/api/guest/messages',headers=headers,data={'content':'No post should occur'}).status==403
    page.locator('.tool-close').click()
    assert page.locator('#inviteCode').input_value()==''
    page.locator("button[onclick=\"openTools('team')\"]").click()
    page.locator("button[onclick=\"openTools('invite')\"]").click()
    page.locator('#inviteList').get_by_text('Synthetic guest 초대 회수').wait_for()
    page.screenshot(path=str(base/f'invite-{width}.png'))
    page.on('dialog',lambda d:d.accept())
    page.locator('#inviteList').get_by_text('Synthetic guest 초대 회수').click()
    page.wait_for_function("document.querySelector('#inviteList').textContent.includes('회수됨')")
    assert guest.request.get(url+'/api/guest/room',headers=headers).status in (401,403)
    guestpage.wait_for_function("document.querySelector('#chat').hidden")
    guest.close()
    page.locator('.tool-close').click()
    card=page.locator('.doc-card')
    card.wait_for();page.screenshot(path=str(base/f'chat-{width}.png'))
    card.click()
    page.wait_for_function("document.querySelector('#docRevision').textContent.includes('1')")
    assert '<svg onload=alert(1)>' in page.locator('#docMarkdown').input_value()
    page.locator('#docMarkdown').fill('# Edited\n\nSecond revision')
    page.locator('#saveDocBtn').click()
    page.wait_for_function("document.querySelector('#docRevision').textContent.includes('2')")
    page.locator('.tool-close').click()
    page.reload()
    page.locator('.doc-card').wait_for();page.locator('.doc-card').click()
    page.wait_for_function("document.querySelector('#docRevision').textContent.includes('2')")
    assert page.locator('#docMarkdown').input_value()=='# Edited\n\nSecond revision'
    messages=eng.list_messages(rid);assert len(messages)==1 and messages[0]['sender']=='system'
    x=page.evaluate("({w:document.documentElement.scrollWidth,inner:innerWidth,dialog:document.querySelector('dialog').getBoundingClientRect().right})")
    assert x['w']<=width and x['dialog']<=width
    assert not errors,errors
    assert not external,external
    assert not any('/api/send' in p for p in posts)
    results.append({'view':width,'ok':True,'real_posts':len(posts),'persisted_messages':len(messages),'overflow':x['w']-width,'errors':errors,'external':external,'no_send':True})
    page.close()
   browser.close()
 finally:
  srv.stop()
(base/'ui-test-results.json').write_text(json.dumps(results,indent=2),encoding='utf-8')
print(json.dumps(results,indent=2))
