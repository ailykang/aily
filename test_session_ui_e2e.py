# Synthetic browser regression: no live DB, private logs or CLI execution.
from pathlib import Path
import sys, tempfile, threading
from http.server import ThreadingHTTPServer
sys.path.insert(0,str(Path(__file__).parent/'float_chat'))
import engine,mobile_server
from playwright.sync_api import sync_playwright
with tempfile.TemporaryDirectory() as td:
    eng=engine.FloatChatEngine(db_path=Path(td)/'fixture.sqlite3')
    m=eng.add_message('main','codex','assistant','Known answer',meta={'session_id':'exact-session-123'})
    eng.add_message('main','codex','assistant','No session')
    eng.set_session_id('main','codex','other-latest')
    srv=mobile_server.MobileWebServer(eng,token='synthetic-owner-test-token',port=0)
    srv._httpd=ThreadingHTTPServer(('127.0.0.1',0),srv._make_handler())
    threading.Thread(target=srv._httpd.serve_forever,daemon=True).start()
    url='http://127.0.0.1:'+str(srv._httpd.server_port)
    try:
        with sync_playwright() as pw:
            browser=pw.chromium.launch(headless=True)
            for width,height in [(390,844),(1440,900)]:
                page=browser.new_page(viewport={'width':width,'height':height})
                page.goto(url+'/?token=synthetic-owner-test-token')
                button=page.locator('[data-session-id]')
                button.wait_for();assert button.count()==1
                button.click();dialog=page.locator('dialog[open]')
                assert dialog.locator('input[readonly]').input_value()=='exact-session-123'
                dialog.locator('button').click();assert not dialog.count()
                assert eng.pop_pending_commands('main')==[]
                page.close()
            browser.close()
    finally:srv.stop()
print('Session reference: exact-message dialog on 2 viewports; no command queued')
