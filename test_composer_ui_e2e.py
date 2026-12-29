# Synthetic browser composer regression; no model dispatch.
from pathlib import Path
import sys, tempfile, threading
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
            for width,height in [(390,844),(1440,900)]:
                page=browser.new_page(viewport={'width':width,'height':height})
                page.goto(url+'/?token=synthetic-owner-test-token')
                page.wait_for_function("document.getElementById('roomSel').options.length>0")
                box=page.locator('#txt'); box.fill('First')
                box.press('Shift+Enter')
                assert box.input_value()=='First\n'
                page.evaluate("document.querySelector('#txt').dispatchEvent(new CompositionEvent('compositionstart'))")
                box.press('Enter')
                assert eng.pop_pending_commands('main')==[]
                page.evaluate("document.querySelector('#txt').dispatchEvent(new CompositionEvent('compositionend'))")
                box.fill('Composition committed')
                page.evaluate("document.querySelector('#txt').dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',isComposing:true,bubbles:true,cancelable:true}))")
                assert eng.pop_pending_commands('main')==[]
                with page.expect_response(lambda r: '/api/send' in r.url) as pending:
                    page.evaluate("for(let i=0;i<3;i++)document.querySelector('#txt').dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',repeat:i>0,bubbles:true,cancelable:true}));sendMsg()")
                assert pending.value.ok
                page.wait_for_function("document.querySelector('#txt').value==='' && !document.querySelector('button.send').disabled")
                commands=eng.pop_pending_commands('main'); assert len(commands)==1,commands
                box.press('Enter'); assert eng.pop_pending_commands('main')==[]
                page.close()
            browser.close()
    finally:srv.stop()
print('Composer browser: 2 viewports; Enter, Shift+Enter, composition and duplicate-submit passed')
