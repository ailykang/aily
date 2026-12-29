"""Synthetic browser enrollment with real Windows DPAPI, no private data or model calls."""
from pathlib import Path
import sys,tempfile,threading
from http.server import ThreadingHTTPServer
sys.path.insert(0,str(Path(__file__).parent/'float_chat'))
import engine,mobile_server
from owner_totp import totp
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
            page=browser.new_page(viewport={'width':390,'height':844})
            page.goto(url+'/?token=synthetic-owner-test-token')
            page.wait_for_function("document.querySelector('#roomSel').options.length>0")
            page.get_by_role('button',name='OTP',exact=True).click()
            page.locator('#otpTicket').fill(srv.owner_totp.native_ticket())
            page.locator('#otpBegin').click()
            page.locator('#otpManual').wait_for()
            seed=page.locator('#otpManual').inner_text()
            assert len(seed)==32
            page.locator('#otpCode').fill(totp(seed,int(srv.owner_totp.clock()//30)))
            with page.expect_response(lambda r:'/api/owner-otp/verify' in r.url) as response:
                page.locator('#otpVerify').click()
            assert response.value.ok,response.value.status
            page.wait_for_function("document.querySelector('#roomSel').options.length>0")
            assert srv.owner_totp.enabled()
            page.get_by_role('button',name='OTP',exact=True).click()
            with page.expect_response(lambda r:'/api/owner-otp/logout' in r.url) as response:
                page.locator('#otpLogout').click()
            assert response.value.ok
            page.wait_for_function("document.querySelector('#roomNav').children.length===0")
            page.locator('#otpCode').wait_for()
            assert page.locator('#roomNav button').count()==0
            assert page.request.get(url+'/api/rooms',headers={'X-Float-Token':'synthetic-owner-test-token'}).status==401
            srv.owner_totp.native_reset()
            page.reload()
            page.wait_for_function("document.querySelector('#roomSel').options.length>0")
            browser.close()
    finally:srv.stop()
print('Browser enrollment, logout, protection, native recovery passed')
