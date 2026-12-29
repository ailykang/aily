"""Synthetic browser unread indicator check, no live DB/network."""
import os,sys,tempfile,threading
from pathlib import Path
from http.server import ThreadingHTTPServer
sys.path.insert(0,str(Path(__file__).parent/'float_chat'))
import engine,mobile_server
from playwright.sync_api import sync_playwright
with tempfile.TemporaryDirectory() as td:
    root=Path(td); eng=engine.FloatChatEngine(db_path=root/'fixture.sqlite3')
    eng.create_room('Design review',workdir=td,room_id='design')
    eng.create_room('Release planning',workdir=td,room_id='release')
    for i in range(3):eng.add_message('design','codex','assistant','Fixture reply '+str(i))
    eng.add_message('release','claude','assistant','Fixture other')
    srv=mobile_server.MobileWebServer(eng,token='synthetic-owner-test-token',port=0)
    srv._httpd=ThreadingHTTPServer(('127.0.0.1',0),srv._make_handler());threading.Thread(target=srv._httpd.serve_forever,daemon=True).start()
    url='http://127.0.0.1:'+str(srv._httpd.server_port)
    try:
        with sync_playwright() as pw:
            browser=pw.chromium.launch(headless=True);page=browser.new_page(viewport={'width':1440,'height':900})
            page.goto(url+'/?token=synthetic-owner-test-token')
            design=page.locator('#roomNav button').filter(has_text='Design review');release=page.locator('#roomNav button').filter(has_text='Release planning')
            assert design.locator('.unread-badge').inner_text()=='3';assert release.locator('.unread-badge').inner_text()=='1'
            assert design.locator('.unread-badge').evaluate('(e)=>getComputedStyle(e).backgroundColor')=='rgb(217, 45, 63)'
            if os.environ.get('AILY_TEST_ARTIFACTS'):
                page.screenshot(path=str(Path(os.environ['AILY_TEST_ARTIFACTS'])/'unread-browser.png'))
            design.click();design.locator('.unread-badge').wait_for(state='hidden');assert release.locator('.unread-badge').inner_text()=='1'
            eng.add_message('release','claude','assistant','Fixture another');release.locator('.unread-badge').get_by_text('2',exact=True).wait_for()
            assert eng.unread_counts().get('design',0)==0
            browser.close()
    finally:srv.stop()
print('Unread browser: red badge, per-room reset, live updates verified')
