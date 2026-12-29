# Synthetic auth mode UI: no model execution or real keys.
from pathlib import Path
import sys,tempfile,threading
from http.server import ThreadingHTTPServer
sys.path.insert(0,str(Path(__file__).parent/'float_chat'))
import engine,mobile_server
from playwright.sync_api import sync_playwright
with tempfile.TemporaryDirectory() as td:
    eng=engine.FloatChatEngine(db_path=Path(td)/'fixture.sqlite3')
    srv=mobile_server.MobileWebServer(eng,token='synthetic-owner-test-token',port=0)
    srv._httpd=ThreadingHTTPServer(('127.0.0.1',0),srv._make_handler())
    threading.Thread(target=srv._httpd.serve_forever,daemon=True).start()
    url='http://127.0.0.1:'+str(srv._httpd.server_port)
    try:
        with sync_playwright() as pw:
            browser=pw.chromium.launch(headless=True)
            for width in [390,1440]:
                page=browser.new_page(viewport={'width':width,'height':844})
                page.goto(url+'/?token=synthetic-owner-test-token')
                page.wait_for_function("document.getElementById('roomSel').options.length>0")
                page.evaluate("openTools('team')")
                page.get_by_role('button',name='구독 / API ↗').click()
                dialog=page.locator('#authModeDialog[open]');dialog.wait_for()
                select=dialog.locator('select').first
                select.select_option('api')
                page.once('dialog',lambda d:d.dismiss())
                dialog.get_by_role('button',name='저장').first.click()
                assert eng.get_auth_modes('main')['codex']=='subscription'
                page.once('dialog',lambda d:d.accept())
                dialog.get_by_role('button',name='저장').first.click()
                dialog.get_by_role('button',name='저장됨').wait_for()
                assert eng.get_auth_modes('main')['codex']=='api'
                eng.set_auth_mode('main','codex','subscription')
                assert eng.pop_pending_commands('main')==[]
                page.close()
            browser.close()
    finally:srv.stop()
print('Auth mode browser 390/1440: dismiss/confirm, saved mode, no command queued')
