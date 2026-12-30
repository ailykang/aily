"""Room owner controls. Added tables only; no permission/token or legacy data mutation."""
import base64
import binascii
import hashlib
import json
import re
import secrets
import time
from pathlib import Path

class RoomToolError(Exception):
    def __init__(self, code, message):
        self.code, self.message = code, message
        super().__init__(message)

SCHEMA = """
CREATE TABLE IF NOT EXISTS room_attachments (
 room_id TEXT NOT NULL,id TEXT NOT NULL,name TEXT NOT NULL,mime TEXT NOT NULL,data BLOB NOT NULL,created REAL NOT NULL,
 PRIMARY KEY(room_id,id)
);
CREATE TABLE IF NOT EXISTS room_invitations (
  id TEXT PRIMARY KEY, room_id TEXT NOT NULL, display_name TEXT NOT NULL,
  permissions TEXT NOT NULL, invite_hash TEXT UNIQUE NOT NULL,
  access_hash TEXT UNIQUE, expires REAL NOT NULL, created REAL NOT NULL,
  accepted REAL, revoked REAL, message_cursor INTEGER
);
CREATE INDEX IF NOT EXISTS room_invitations_room ON room_invitations(room_id);
CREATE TABLE IF NOT EXISTS workspace_settings (
  key TEXT PRIMARY KEY, value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS room_members (
  room_id TEXT NOT NULL, agent_id TEXT NOT NULL, display_name TEXT NOT NULL,
  role TEXT NOT NULL, updated REAL NOT NULL,
  PRIMARY KEY(room_id, agent_id)
);
CREATE TABLE IF NOT EXISTS room_documents (
  room_id TEXT NOT NULL, id TEXT NOT NULL, title TEXT NOT NULL,
  markdown TEXT NOT NULL, revision INTEGER NOT NULL, created_by TEXT NOT NULL,
  created REAL NOT NULL, updated REAL NOT NULL, request_id TEXT NOT NULL,
  request_hash TEXT NOT NULL,
  PRIMARY KEY(room_id,id), UNIQUE(room_id,request_id)
);
CREATE TABLE IF NOT EXISTS room_document_versions (
  room_id TEXT NOT NULL, document_id TEXT NOT NULL, revision INTEGER NOT NULL,
  title TEXT NOT NULL, markdown TEXT NOT NULL, created REAL NOT NULL,
  PRIMARY KEY(room_id,document_id,revision)
);
"""

def clean(value, label, limit, required=False):
    if not isinstance(value, str):
        raise RoomToolError(400, label + ' must be text')
    if len(value) > limit or (required and not value.strip()):
        raise RoomToolError(400, label + ' invalid')
    if any(ord(x) < 32 and x not in '\n\r\t' for x in value):
        raise RoomToolError(400, label + ' invalid')
    return value if label == 'markdown' else value.strip()

def display_title(value, label):
    value=clean(value,label,80,True)
    if any(ord(x)<32 or ord(x)==127 for x in value):
        raise RoomToolError(400,label+' invalid')
    return value

class RoomTools:
    def __init__(self, engine):
        self.engine = engine
        with engine._db() as c:
            c.executescript(SCHEMA)

    def require_room(self, c, room_id, include_archived=False):
        if not isinstance(room_id, str) or not c.execute('SELECT 1 FROM rooms WHERE id=?', (room_id,)).fetchone():
            raise RoomToolError(404, 'room_not_found')
        if not include_archived and c.execute("SELECT 1 FROM room_settings WHERE room_id=? AND key='archived' AND value='1'",(room_id,)).fetchone():
            raise RoomToolError(404,'room_archived')

    def validate_initial_members(self, ids):
        if not isinstance(ids,list) or len(ids)>10 or not all(isinstance(x,str) for x in ids) or len(set(ids))!=len(ids):
            raise RoomToolError(400,'invalid_members')
        configured={a['agent_id']:a for a in self.engine.configured_agents() if a['configured']}
        if any(x not in configured for x in ids):raise RoomToolError(400,'unconfigured_agent')
        return [configured[x] for x in ids]

    def insert_initial_members(self,c,rid,members,now):
        c.executemany('INSERT INTO room_members(room_id,agent_id,display_name,role,updated) VALUES(?,?,?,?,?)',[(rid,a['agent_id'],a['display_name'],'Member',now) for a in members])

    def archived_rooms(self):
        return [{'id':r['id'],'name':r['name']} for r in self.engine.get_rooms(include_archived=True) if self.engine.room_archived(r['id'])]

    def set_archived(self,room_id,body):
        if room_id=='main' or type(body.get('archived')) is not bool or body.get('confirm_room_id')!=room_id:
            raise RoomToolError(400,'explicit_room_confirmation_required')
        flag=body['archived']
        with self.engine._db() as c:
            c.execute('BEGIN IMMEDIATE')
            self.require_room(c,room_id,include_archived=True)
            if flag and (c.execute("SELECT 1 FROM messages WHERE room_id=? AND status IN ('running','streaming')",(room_id,)).fetchone() or c.execute("SELECT 1 FROM mobile_commands WHERE room_id=? AND status='pending'",(room_id,)).fetchone()):
                raise RoomToolError(409,'room_busy')
            c.execute("INSERT INTO room_settings(room_id,key,value) VALUES(?,'archived',?) ON CONFLICT(room_id,key) DO UPDATE SET value=excluded.value",(room_id,'1' if flag else '0'))
            if flag and c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='remote_jobs'").fetchone():
                c.execute("UPDATE remote_jobs SET state='cancelled',prompt='',finished=? WHERE room_id=? AND state IN ('queued','claimed')",(time.time(),room_id))
        return {'id':room_id,'archived':flag}

    def create_room(self, body):
        name = display_title(body.get('name',''), 'name')
        purpose = clean(body.get('purpose',''), 'purpose', 250)
        members=self.validate_initial_members(body.get('member_ids',[]))
        # Owner web route cannot select arbitrary filesystem/workdir or exec permissions.
        rid = 'room-' + secrets.token_hex(8)
        now = time.time()
        # Per-room empty local working directory; do not inherit another room's project.
        root = self.engine.db_path.parent / 'room_workspaces'
        workdir = root / rid
        workdir.mkdir(parents=True, exist_ok=False)
        wd = str(workdir.resolve())
        with self.engine._db() as c:
            c.execute('BEGIN IMMEDIATE')
            c.execute('INSERT INTO rooms(id,name,workdir,created,updated) VALUES(?,?,?,?,?)',(rid,name,wd,now,now))
            c.executemany('INSERT INTO room_settings(room_id,key,value) VALUES(?,?,?)', [(rid,'owner','owner'),(rid,'purpose',purpose),(rid,'exec_mode','read-only'),(rid,'owner_tools_private','1')])
            self.insert_initial_members(c,rid,members,now)
        return {'id':rid,'name':name,'owner':'owner','purpose':purpose,'exec_mode':'read-only'}

    def rename_room(self, room_id,body):
        name=display_title(body.get('name',''),'name')
        with self.engine._db() as c:
            c.execute('BEGIN IMMEDIATE')
            self.require_room(c,room_id)
            c.execute('UPDATE rooms SET name=? WHERE id=?',(name,room_id))
        return {'id':room_id,'name':name}

    def get_workspace_name(self):
        with self.engine._db() as c:
            r=c.execute("SELECT value FROM workspace_settings WHERE key='display_name'").fetchone()
            return {'display_name':r['value'] if r else 'AILY'}

    def rename_workspace(self,body):
        value=display_title(body.get('display_name',''),'display_name')
        with self.engine._db() as c:
            c.execute("INSERT INTO workspace_settings(key,value) VALUES('display_name',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",(value,))
        return {'display_name':value}

    @staticmethod
    def invitation_view(row, now):
        state = 'revoked' if row['revoked'] is not None else 'expired' if row['expires'] <= now else 'accepted' if row['accepted'] is not None else 'pending'
        return {'id':row['id'],'room_id':row['room_id'],'display_name':row['display_name'],'permissions':json.loads(row['permissions']),'expires':row['expires'],'state':state}

    @staticmethod
    def credential_hash(value, prefix):
        if not isinstance(value,str) or not re.fullmatch(prefix+r'[A-Za-z0-9_-]{43}',value):
            raise RoomToolError(401,'invalid_credential')
        return hashlib.sha256(value.encode('ascii')).hexdigest()

    def create_invitation(self, room_id,body):
        name=display_title(body.get('display_name',''),'display_name')
        permissions=body.get('permissions')
        if permissions not in (['read'],['read','post']):
            raise RoomToolError(400,'explicit_permissions_required')
        ttl=body.get('ttl_minutes',60)
        if type(ttl) is not int or not 1<=ttl<=1440:
            raise RoomToolError(400,'invalid_ttl_minutes')
        now=time.time(); iid=secrets.token_hex(16); code='fc_inv_'+secrets.token_urlsafe(32)
        with self.engine._db() as c:
            c.execute('BEGIN IMMEDIATE'); self.require_room(c,room_id)
            c.execute('INSERT INTO room_invitations(id,room_id,display_name,permissions,invite_hash,expires,created) VALUES(?,?,?,?,?,?,?)', (iid,room_id,name,json.dumps(permissions),self.credential_hash(code,'fc_inv_'),now+ttl*60,now))
            row=c.execute('SELECT * FROM room_invitations WHERE id=?',(iid,)).fetchone()
            return {**self.invitation_view(row,now),'invite_code':code}

    def list_invitations(self, room_id):
        now=time.time()
        with self.engine._db() as c:
            self.require_room(c,room_id)
            return [self.invitation_view(r,now) for r in c.execute('SELECT * FROM room_invitations WHERE room_id=? ORDER BY created DESC',(room_id,))]

    def revoke_invitation(self, room_id,body):
        iid=clean(body.get('id',''),'id',32,True); now=time.time()
        with self.engine._db() as c:
            c.execute('BEGIN IMMEDIATE'); self.require_room(c,room_id)
            c.execute('UPDATE room_invitations SET revoked=COALESCE(revoked,?) WHERE room_id=? AND id=?',(now,room_id,iid))
            row=c.execute('SELECT * FROM room_invitations WHERE room_id=? AND id=?',(room_id,iid)).fetchone()
            if not row: raise RoomToolError(404,'invitation_not_found')
            return self.invitation_view(row,now)

    def accept_invitation(self,body):
        digest=self.credential_hash(body.get('invite_code'),'fc_inv_')
        token='fc_guest_'+secrets.token_urlsafe(32)
        with self.engine._db() as c:
            c.execute('BEGIN IMMEDIATE'); now=time.time()
            row=c.execute('SELECT * FROM room_invitations WHERE invite_hash=?',(digest,)).fetchone()
            if not row or row['revoked'] is not None or row['accepted'] is not None or row['expires']<=now:
                raise RoomToolError(401,'invalid_credential')
            self.require_room(c,row['room_id'])
            cursor=c.execute('SELECT COALESCE(MAX(rowid),0) FROM messages WHERE room_id=?',(row['room_id'],)).fetchone()[0]
            c.execute('UPDATE room_invitations SET accepted=?,access_hash=?,message_cursor=? WHERE id=?',(now,self.credential_hash(token,'fc_guest_'),cursor,row['id']))
            return {'access_token':token,'room_id':row['room_id'],'display_name':row['display_name'],'permissions':json.loads(row['permissions']),'expires':row['expires']}

    def _guest(self,c,token,permission='read'):
        digest=self.credential_hash(token,'fc_guest_'); now=time.time()
        row=c.execute('SELECT * FROM room_invitations WHERE access_hash=?',(digest,)).fetchone()
        if not row or row['accepted'] is None or row['revoked'] is not None or row['expires']<=now:
            raise RoomToolError(401,'invalid_credential')
        if permission not in json.loads(row['permissions']): raise RoomToolError(403,'scope_forbidden')
        self.require_room(c,row['room_id'])
        return row

    def guest_room(self,token):
        with self.engine._db() as c:
            c.execute('BEGIN'); r=self._guest(c,token)
            room=c.execute('SELECT id,name FROM rooms WHERE id=?',(r['room_id'],)).fetchone()
            return dict(room)

    def guest_messages(self,token):
        with self.engine._db() as c:
            c.execute('BEGIN'); r=self._guest(c,token)
            # No pre-acceptance history. No internal metadata, paths, roles/commands, document or attachment payloads.
            rows=c.execute("SELECT id,sender,content,created FROM messages WHERE room_id=? AND rowid>? AND created>=? AND role IN ('user','assistant','guest') AND status='done' AND COALESCE(CASE WHEN json_valid(meta_json) THEN json_extract(meta_json,'$.event') END,'')<>'room_attachment' ORDER BY rowid DESC LIMIT 80",(r['room_id'],r['message_cursor'],r['accepted'])).fetchall()
            return [dict(x) for x in reversed(rows)]

    def guest_post(self,token,body):
        content=clean(body.get('content',''),'content',8000,True)
        with self.engine._db() as c:
            c.execute('BEGIN IMMEDIATE'); r=self._guest(c,token,'post'); now=time.time()
            mid=secrets.token_hex(8)
            # Plain stored comment only, not owner or assistant, no command/mention routing.
            sender='guest-'+r['id']; meta=json.dumps({'guest':True,'display_name':r['display_name']},ensure_ascii=False)
            c.execute('INSERT INTO messages(id,room_id,sender,role,content,status,meta_json,created) VALUES(?,?,?,?,?,?,?,?)',(mid,r['room_id'],sender,'guest',content,'done',meta,now))
            return {'id':mid,'room_id':r['room_id'],'sender':sender,'triggered':False}

    def list_members(self, room_id):
        with self.engine._db() as c:
            self.require_room(c, room_id)
            return [dict(r) for r in c.execute('SELECT agent_id,display_name,role,updated FROM room_members WHERE room_id=? ORDER BY display_name,agent_id',(room_id,))]

    def assign_member(self, room_id, body):
        aid=clean(body.get('agent_id',''),'agent_id',32,True).casefold()
        if not re.fullmatch(r'[a-z][a-z0-9_-]{0,31}',aid) or aid in {'all','owner','user','system'}:
            raise RoomToolError(400,'invalid_agent_id')
        name=clean(body.get('display_name',''),'display_name',80,True)
        role=clean(body.get('role',''),'role',160,True)
        now=time.time()
        with self.engine._db() as c:
            self.require_room(c,room_id)
            c.execute("""INSERT INTO room_members(room_id,agent_id,display_name,role,updated) VALUES(?,?,?,?,?)
            ON CONFLICT(room_id,agent_id) DO UPDATE SET display_name=excluded.display_name,role=excluded.role,updated=excluded.updated""",(room_id,aid,name,role,now))
        # Descriptive organization membership only. Never modifies token/room/CLI ACLs.
        return {'agent_id':aid,'display_name':name,'role':role,'updated':now,'access_changed':False}

    def remove_member(self,room_id,agent_id):
        aid=clean(agent_id,'agent_id',32,True)
        with self.engine._db() as c:
            self.require_room(c,room_id)
            c.execute('DELETE FROM room_members WHERE room_id=? AND agent_id=?',(room_id,aid))
        return {'agent_id':aid,'access_changed':False}

    def upload_attachment(self,room_id,body):
        name=display_title(body.get('name',''),'name')
        if '/' in name or chr(92) in name or name in ('.','..'):raise RoomToolError(400,'invalid_filename')
        allowed={'.png':'image/png','.jpg':'image/jpeg','.jpeg':'image/jpeg','.webp':'image/webp','.pdf':'application/pdf','.txt':'text/plain','.md':'text/plain','.csv':'text/plain'}
        mime=allowed.get(Path(name).suffix.lower())
        if not mime:raise RoomToolError(400,'unsupported_file_type')
        encoded=body.get('data')
        if not isinstance(encoded,str) or len(encoded)>14_000_000:raise RoomToolError(413,'attachment_too_large')
        try:data=base64.b64decode(encoded,validate=True)
        except (ValueError,binascii.Error):raise RoomToolError(400,'invalid_attachment')
        if not data or len(data)>10*1024*1024:raise RoomToolError(413,'attachment_too_large')
        valid=(data.startswith(bytes.fromhex('89504e470d0a1a0a')) if mime=='image/png' else data.startswith(bytes.fromhex('ffd8ff')) if mime=='image/jpeg' else data[:4]==b'RIFF' and data[8:12]==b'WEBP' if mime=='image/webp' else data.startswith(b'%PDF-') if mime=='application/pdf' else b'\x00' not in data)
        if not valid:raise RoomToolError(400,'invalid_file_type')
        aid=secrets.token_hex(16); now=time.time()
        with self.engine._db() as c:
            c.execute('BEGIN IMMEDIATE');self.require_room(c,room_id)
            c.execute('INSERT INTO room_attachments VALUES(?,?,?,?,?,?)',(room_id,aid,name,mime,data,now))
            meta=json.dumps({'event':'room_attachment','attachment_id':aid,'name':name,'mime':mime},ensure_ascii=False)
            c.execute('INSERT INTO messages(id,room_id,sender,role,content,status,meta_json,created) VALUES(?,?,?,?,?,?,?,?)',(secrets.token_hex(8),room_id,'user','user','첨부: '+name,'done',meta,now))
        return {'id':aid,'name':name,'mime':mime,'size':len(data)}

    def get_attachment(self,room_id,aid):
        with self.engine._db() as c:
            self.require_room(c,room_id)
            row=c.execute('SELECT id,name,mime,data FROM room_attachments WHERE room_id=? AND id=?',(room_id,aid)).fetchone()
            if not row:raise RoomToolError(404,'attachment_not_found')
            return {'id':row['id'],'name':row['name'],'mime':row['mime'],'data':base64.b64encode(row['data']).decode('ascii')}

    def list_documents(self, room_id):
        with self.engine._db() as c:
            self.require_room(c,room_id)
            return [dict(r) for r in c.execute('SELECT id,title,revision,created,updated FROM room_documents WHERE room_id=? ORDER BY updated DESC',(room_id,))]

    def get_document(self, room_id, did):
        with self.engine._db() as c:
            self.require_room(c,room_id)
            row=c.execute('SELECT id,title,markdown,revision,created,updated FROM room_documents WHERE room_id=? AND id=?',(room_id,did)).fetchone()
            if not row: raise RoomToolError(404,'document_not_found')
            return dict(row)

    def create_document(self, room_id, body):
        title=clean(body.get('title',''),'title',120,True)
        md=clean(body.get('markdown',''),'markdown',64000)
        req=clean(body.get('request_id',''),'request_id',80,True)
        if not re.fullmatch(r'[A-Za-z0-9_-]{8,80}',req): raise RoomToolError(400,'invalid_request_id')
        digest=hashlib.sha256(json.dumps([title,md],ensure_ascii=False).encode()).hexdigest()
        did=secrets.token_hex(16); now=time.time()
        with self.engine._db() as c:
            c.execute('BEGIN IMMEDIATE')
            self.require_room(c,room_id)
            old=c.execute('SELECT id,request_hash FROM room_documents WHERE room_id=? AND request_id=?',(room_id,req)).fetchone()
            if old:
                if old['request_hash']!=digest: raise RoomToolError(409,'idempotency_conflict')
                did=old['id']
            else:
                c.execute('INSERT INTO room_documents VALUES(?,?,?,?,?,?,?,?,?,?)',(room_id,did,title,md,1,'owner',now,now,req,digest))
                c.execute('INSERT INTO room_document_versions VALUES(?,?,?,?,?,?)',(room_id,did,1,title,md,now))
                meta=json.dumps({'event':'room_document_created','document_id':did,'title':title},ensure_ascii=False)
                c.execute('INSERT INTO messages(id,room_id,sender,role,content,status,meta_json,created) VALUES(?,?,?,?,?,?,?,?)',(secrets.token_hex(8),room_id,'system','system','문서 생성됨: '+title,'done',meta,now))
                c.execute('UPDATE rooms SET updated=? WHERE id=?',(now,room_id))
        return self.get_document(room_id,did), not bool(old)

    def update_document(self, room_id,body):
        did=clean(body.get('id',''),'id',32,True)
        title=clean(body.get('title',''),'title',120,True)
        md=clean(body.get('markdown',''),'markdown',64000)
        revision=body.get('revision')
        if type(revision) is not int or revision<1: raise RoomToolError(400,'invalid_revision')
        now=time.time()
        with self.engine._db() as c:
            c.execute('BEGIN IMMEDIATE')
            self.require_room(c,room_id)
            old=c.execute('SELECT revision FROM room_documents WHERE room_id=? AND id=?',(room_id,did)).fetchone()
            if not old: raise RoomToolError(404,'document_not_found')
            if old['revision']!=revision: raise RoomToolError(409,'revision_conflict')
            c.execute('UPDATE room_documents SET title=?,markdown=?,revision=?,updated=? WHERE room_id=? AND id=?',(title,md,revision+1,now,room_id,did))
            c.execute('INSERT INTO room_document_versions VALUES(?,?,?,?,?,?)',(room_id,did,revision+1,title,md,now))
        return self.get_document(room_id,did)
