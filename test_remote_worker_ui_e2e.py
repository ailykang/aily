"""Browser fixture: pairing UI, explicit calls and revocation on mobile/desktop."""
from pathlib import Path
import sys,tempfile,threading
from http.server import ThreadingHTTPServer
sys.path.insert(0,str(Path(__file__).parent/'float_chat'))
import engine,mobile_server,remote_worker_client
from playwright.sync_api import sync_playwright
with tempfile.TemporaryDirectory() as td:
    eng=engine.FloatChatEngine(db_path=Path(td)/'fixture.sqlite3')
    srv=mobile_server.MobileWebServer(eng,token='synthetic-owner-credential',port=0)
    srv._httpd=ThreadingHTTPServer(('127.0.0.1',0),srv._make_handler())
    threading.Thread(target=srv._httpd.serve_forever,daemon=True).start()
    url='http://127.0.0.1:'+str(srv._httpd.server_port)
    try:
        with sync_playwright() as pw:
            browser=pw.chromium.launch(headless=True)
            for width,height in [(390,844),(1440,960)]:
                page=browser.new_page(viewport={'width':width,'height':height})
                errors=[]
                page.on('pageerror',lambda e:errors.append(str(e)))
                page.on('dialog',lambda d:d.accept())
                page.goto(url+'/?token=synthetic-owner-credential')
                page.wait_for_function("document.getElementById('roomSel').options.length>0")
                page.locator("button[onclick=\"openTools('team')\"]").click()
                page.locator("button[onclick=\"openTools('workers')\"]").click()
                page.locator('#workerName').fill('Synthetic PC')
                page.locator('#createWorkerBtn').click()
                page.locator('#workerCodeBox').wait_for()
                code=page.locator('#workerCode').input_value()
                assert code.startswith('fc_rwp_')
                pair=remote_worker_client.request(url,'pair',{'pair_code':code})
                token=pair['access_token']
                page.locator('.tool-close').click()
                assert page.locator('#workerCode').input_value()==''
                page.locator("button[onclick=\"openTools('team')\"]").click()
                page.locator("button[onclick=\"openTools('workers')\"]").click()
                page.locator('#workerList').get_by_text('Synthetic PC 호출',exact=False).click()
                assert page.locator('#txt').input_value()=='@'+pair['worker_id']+' '
                page.locator('#txt').fill('@'+pair['worker_id']+' UI explicit test')
                with page.expect_response(lambda r:'/api/send' in r.url) as done:
                    page.locator('button.send').click()
                assert done.value.status==202
                job=remote_worker_client.request(url,'pull',{},token)['job']
                assert job['prompt']=='UI explicit test'
                remote_worker_client.request(url,'complete',{'id':job['id'],'result':'Synthetic reply','ok':True},token)
                page.locator('#feed').get_by_text('Synthetic reply').wait_for()
                assert 'Synthetic PC' in page.locator('#feed').inner_text()
                page.locator("button[onclick=\"openTools('team')\"]").click()
                page.locator("button[onclick=\"openTools('workers')\"]").click()
                page.locator('#workerList').get_by_text('연결 해제 / 제거',exact=True).click()
                page.locator('#workerList').get_by_text('작업자 삭제',exact=True).click()
                page.locator('#workerList').get_by_text('연결된 원격 작업자가 없습니다.').wait_for()
                assert errors==[],errors
                page.close()
            browser.close()
    finally:srv.stop()
print('Remote worker browser: 390px + 1440px pairing, call, reply and removal passed.')
