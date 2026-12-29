# Owner archive and create-time roster browser regression (synthetic only).
from pathlib import Path
import sys,tempfile,threading
from http.server import ThreadingHTTPServer
sys.path.insert(0,str(Path(__file__).parent/'float_chat'))
import engine,mobile_server
from playwright.sync_api import sync_playwright
engine.FloatChatEngine.configured_agents=lambda self:[{'agent_id':'codex','display_name':'Codex','configured':True},{'agent_id':'claude','display_name':'Claude','configured':False}]
with tempfile.TemporaryDirectory() as td:
    eng=engine.FloatChatEngine(db_path=Path(td)/'fixture.sqlite3')
    srv=mobile_server.MobileWebServer(eng,token='synthetic-owner-test-token',port=0)
    srv._httpd=ThreadingHTTPServer(('127.0.0.1',0),srv._make_handler())
    threading.Thread(target=srv._httpd.serve_forever,daemon=True).start()
    url='http://127.0.0.1:'+str(srv._httpd.server_port)
    try:
        with sync_playwright() as pw:
            browser=pw.chromium.launch(headless=True)
            for width,height in [(390,844),(1440,900)]:
                page=browser.new_page(viewport={'width':width,'height':height})
                page.on('dialog',lambda d:d.accept())
                page.goto(url+'/?token=synthetic-owner-test-token')
                page.locator("button[onclick=\"openTools('room')\"]").click()
                page.locator('#newRoomName').fill('Fixture '+str(width))
                page.locator('#createMembers input[value=codex]').check()
                assert page.locator('#createMembers input[value=claude]').is_disabled()
                page.locator('#createRoomBtn').click()
                page.wait_for_function("document.querySelector('#roomTitle').textContent.includes('Fixture')")
                rid=page.locator('#roomSel').input_value()
                assert eng.selected_room_agents(rid)==['codex']
                eng.add_message(rid,'user','user','Retained fixture')
                page.locator("button[onclick=\"openTools('name')\"]").click()
                page.locator('#archiveThis').click()
                page.wait_for_function("document.querySelector('#roomSel').value==='main'")
                assert eng.room_archived(rid)
                page.locator("button[onclick=\"openTools('name')\"]").click()
                assert page.locator('#archiveThis').is_disabled()
                page.locator("button[onclick=\"openTools('archive')\"]").click()
                page.locator('#archivedList').get_by_text('Fixture '+str(width)+' 복원').click()
                page.wait_for_function("document.querySelector('#archivedList').textContent.includes('보관된 방이 없습니다.')")
                assert not eng.room_archived(rid)
                assert eng.list_messages(rid)[0]['content']=='Retained fixture'
                page.close()
            browser.close()
    finally:srv.stop()
print('Create roster + archive and restore browser: 2 viewports passed')
