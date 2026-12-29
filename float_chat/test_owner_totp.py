import tempfile, unittest, threading
from pathlib import Path
from http.server import ThreadingHTTPServer
from urllib.request import Request,urlopen
from urllib.error import HTTPError
import json
from owner_totp import OwnerTOTP,AuthError,totp,dpapi
import engine,mobile_server

class OwnerOTPTests(unittest.TestCase):
    def test_rfc_and_replay(self):
        self.assertEqual(totp('GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ',1),'287082')
        with tempfile.TemporaryDirectory() as td:
            p=Path(td)/'otp.key';now=[1800000000.]
            otp=OwnerTOTP(p,clock=lambda:now[0])
            with self.assertRaises(AuthError):otp.begin('invalid')
            ticket=otp.native_ticket();d=otp.begin(ticket);seed=d['manual_key']
            code=totp(seed,int(now[0]//30));session=otp.verify_enrollment(d['enrollment'],code)
            self.assertNotIn(seed.encode(),p.read_bytes())
            self.assertTrue(otp.valid(session))
            with self.assertRaises(AuthError):otp.login(code)
            otp.revoke(session);self.assertFalse(otp.valid(session))
            now[0]+=61;reloaded=OwnerTOTP(p,clock=lambda:now[0])
            session2=reloaded.login(totp(seed,int(now[0]//30)));self.assertTrue(reloaded.valid(session2))
            for i in range(4):
                with self.assertRaises(AuthError):reloaded.login('abcdef')
            with self.assertRaises(AuthError) as e:reloaded.login('abcdef')
            self.assertEqual(e.exception.status,429)
            reloaded.native_reset();self.assertFalse(reloaded.enabled());self.assertFalse(reloaded.valid(session2))
    def test_unavailable_protected_storage(self):
        with tempfile.TemporaryDirectory() as td:
            def broken(*a):raise AuthError('protected_storage_unavailable',503)
            otp=OwnerTOTP(Path(td)/'state.key',protector=broken)
            with self.assertRaises(AuthError):otp.native_ticket()
            self.assertFalse(otp.enabled())
    def test_http_gate(self):
        with tempfile.TemporaryDirectory() as td:
            eng=engine.FloatChatEngine(db_path=Path(td)/'db.sqlite3')
            srv=mobile_server.MobileWebServer(eng,token='synthetic-base-token',port=0)
            srv._httpd=ThreadingHTTPServer(('127.0.0.1',0),srv._make_handler())
            threading.Thread(target=srv._httpd.serve_forever,daemon=True).start()
            base='http://127.0.0.1:'+str(srv._httpd.server_port)
            def req(path,body=None,cookie='',origin=''):
                headers={'Content-Type':'application/json','X-Float-Token':'synthetic-base-token'}
                if cookie:headers['Cookie']=cookie
                if origin:headers['Origin']=origin
                try:
                    with urlopen(Request(base+path,data=json.dumps(body).encode() if body is not None else None,headers=headers),timeout=5) as r:
                        return r.status,json.loads(r.read()),r.headers.get('Set-Cookie','')
                except HTTPError as e:
                    with e:return e.code,json.loads(e.read()),''
            try:
                self.assertEqual(req('/api/rooms')[0],200)
                self.assertEqual(req('/api/owner-otp/begin',{'ticket':'invalid'})[0],403)
                ticket=srv.owner_totp.native_ticket()
                self.assertEqual(req('/api/owner-otp/begin',{'ticket':ticket},origin='https://foreign.invalid')[0],403)
                d=req('/api/owner-otp/begin',{'ticket':ticket})[1]
                code=totp(d['manual_key'],int(srv.owner_totp.clock()//30))
                status,_,cookie=req('/api/owner-otp/verify',{'enrollment':d['enrollment'],'code':code})
                self.assertEqual(status,200);session=cookie.split(';')[0]
                self.assertIn('HttpOnly',cookie)
                self.assertEqual(req('/api/rooms')[0],401)
                self.assertEqual(req('/api/messages')[0],401)
                self.assertEqual(req('/api/send',{'text':'blocked','room_id':'main'})[0],401)
                self.assertEqual(req('/api/rooms',cookie=session)[0],200)
                self.assertEqual(req('/api/owner-otp/login',{'code':code})[0],403)
                self.assertEqual(req('/api/owner-otp/logout',{},cookie=session)[0],200)
                self.assertEqual(req('/api/rooms',cookie=session)[0],401)
                srv.owner_totp.native_reset()
                self.assertEqual(req('/api/rooms')[0],200)
            finally:srv.stop()
