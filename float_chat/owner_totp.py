"""Optional local Windows owner TOTP. Windows DPAPI protects credential state."""
import base64
import ctypes
import hashlib
import hmac
import io
import json
import os
import secrets
import struct
import threading
import time
from ctypes import wintypes
from pathlib import Path
from urllib.parse import quote

class AuthError(Exception):
    def __init__(self, message, status=400):
        self.status=status
        super().__init__(message)

class Blob(ctypes.Structure):
    _fields_=[('cbData',wintypes.DWORD),('pbData',ctypes.POINTER(ctypes.c_ubyte))]

def dpapi(data, decrypt=False):
    if os.name!='nt':raise AuthError('protected_storage_unavailable',503)
    buf=(ctypes.c_ubyte*len(data)).from_buffer_copy(data)
    src=Blob(len(data),ctypes.cast(buf,ctypes.POINTER(ctypes.c_ubyte))); dst=Blob()
    crypt=ctypes.windll.crypt32
    fn=crypt.CryptUnprotectData if decrypt else crypt.CryptProtectData
    if not fn(ctypes.byref(src),None,None,None,None,1,ctypes.byref(dst)):
        raise AuthError('protected_storage_unavailable',503)
    try:return ctypes.string_at(dst.pbData,dst.cbData)
    finally:
        free=ctypes.windll.kernel32.LocalFree;free.argtypes=[ctypes.c_void_p];free.restype=ctypes.c_void_p;free(ctypes.cast(dst.pbData,ctypes.c_void_p))

def totp(seed, timestep):
    digest=hmac.new(base64.b32decode(seed),struct.pack('>Q',timestep),hashlib.sha1).digest()
    offset=digest[-1]&15
    return f'{(struct.unpack(">I",digest[offset:offset+4])[0]&0x7fffffff)%1000000:06d}'

class OwnerTOTP:
    """Per-install DPAPI state; login sessions and enrollment ticket never persisted."""
    def __init__(self,path,clock=time.time,protector=dpapi):
        self.path=Path(path);self.clock=clock;self.protector=protector;self.lock=threading.RLock()
        self.pending=None;self.ticket=None;self.sessions={};self.attempts=[]
    def _load(self):
        if not self.path.exists():return None
        try:
            state=json.loads(self.protector(self.path.read_bytes(),True))
            if not isinstance(state,dict) or not isinstance(state.get('seed'),str):raise ValueError()
            return state
        except Exception:raise AuthError('protected_storage_unavailable',503)
    def _save(self,state):
        data=self.protector(json.dumps(state).encode(),False)
        temp=self.path.with_suffix('.tmp')
        self.path.parent.mkdir(parents=True,exist_ok=True)
        with temp.open('wb') as f:f.write(data);f.flush();os.fsync(f.fileno())
        os.replace(temp,self.path)
    def enabled(self):
        return self.path.exists() # fail closed even if unreadable
    def _limit(self):
        now=self.clock();self.attempts=[x for x in self.attempts if now-x<60]
        if len(self.attempts)>=5:raise AuthError('rate_limited',429)
        self.attempts.append(now)
    def native_ticket(self):
        with self.lock:
            if self.enabled():raise AuthError('already_enabled')
            self.protector(b'test',False) # protected storage availability before enrollment
            self.ticket=(secrets.token_urlsafe(18),self.clock()+300)
            self.pending=None
            return self.ticket[0]
    def begin(self,ticket):
        with self.lock:
            self._limit()
            if self.enabled() or not self.ticket or self.ticket[1]<self.clock() or not hmac.compare_digest(str(ticket),self.ticket[0]):
                raise AuthError('invalid_enrollment_confirmation',403)
            seed=base64.b32encode(secrets.token_bytes(20)).decode('ascii')
            enrollment=secrets.token_urlsafe(24);self.pending=(enrollment,seed,self.clock()+300);self.ticket=None
            uri='otpauth://totp/'+quote('AILY:Local owner')+'?secret='+seed+'&issuer=AILY&digits=6&period=30'
            qr=None
            try:
                import qrcode
                img=qrcode.make(uri);buf=io.BytesIO();img.save(buf,format='PNG')
                qr=base64.b64encode(buf.getvalue()).decode('ascii')
            except (ImportError,OSError):pass
            return {'enrollment':enrollment,'manual_key':seed,'qr_png':qr}
    def _match(self,seed,code,last=-1):
        if not isinstance(code,str) or len(code)!=6 or not code.isascii() or not code.isdigit():raise AuthError('invalid_code',403)
        now=int(self.clock()//30)
        for step in (now,now-1,now+1):
            if step>last and hmac.compare_digest(totp(seed,step),code):return step
        raise AuthError('invalid_or_used_code',403)
    def _session(self):
        key=secrets.token_urlsafe(32);self.sessions={k:v for k,v in self.sessions.items() if v>self.clock()}
        self.sessions[key]=self.clock()+3600*8
        return key
    def verify_enrollment(self,enrollment,code):
        with self.lock:
            self._limit()
            if self.enabled() or not self.pending or self.pending[2]<self.clock() or not hmac.compare_digest(str(enrollment),self.pending[0]):raise AuthError('invalid_enrollment',403)
            seed=self.pending[1];step=self._match(seed,code)
            self._save({'seed':seed,'last':step});self.pending=None;self.sessions.clear()
            return self._session()
    def login(self,code):
        with self.lock:
            self._limit();state=self._load()
            if not state:raise AuthError('not_enabled')
            step=self._match(state['seed'],code,state['last']);state['last']=step;self._save(state)
            return self._session()
    def valid(self,session):
        with self.lock:return bool(session and self.sessions.get(session,0)>self.clock())
    def revoke(self,session):
        with self.lock:self.sessions.pop(session,None)
    def native_reset(self):
        """Local logged-in Windows user recovery only; not callable via HTTP."""
        with self.lock:
            self.path.unlink(missing_ok=True);self.sessions.clear();self.pending=None;self.ticket=None
