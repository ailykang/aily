"""Optional owner-dispatched, single-room remote workers. No room history API."""
import hashlib
import json
import re
import secrets
import time

from room_tools import RoomToolError, display_title

PAIR_TTL = 600
ACCESS_TTL = 30 * 86400
JOB_TTL = 600
MAX_PROMPT = 8000
MAX_RESULT = 12000

SCHEMA = """
CREATE TABLE IF NOT EXISTS remote_workers(
 id TEXT PRIMARY KEY, room_id TEXT NOT NULL, display_name TEXT NOT NULL,
 invite_hash TEXT UNIQUE NOT NULL, invite_expires REAL NOT NULL,
 access_hash TEXT UNIQUE, expires REAL, revoked REAL, created REAL NOT NULL,
 last_seen REAL);
CREATE TABLE IF NOT EXISTS remote_jobs(
 id TEXT PRIMARY KEY, worker_id TEXT NOT NULL, room_id TEXT NOT NULL,
 prompt TEXT NOT NULL, state TEXT NOT NULL, created REAL NOT NULL,
 claimed REAL, finished REAL, message_id TEXT);
CREATE INDEX IF NOT EXISTS idx_remote_jobs_worker ON remote_jobs(worker_id,state,created);
"""

def _digest(value, prefix):
    if not isinstance(value, str) or not re.fullmatch(prefix + r'[A-Za-z0-9_-]{43}', value):
        raise RoomToolError(401, 'invalid_worker_credential')
    return hashlib.sha256(value.encode('ascii')).hexdigest()

def _token(prefix):
    return prefix + secrets.token_urlsafe(32)

def _text(value, max_len, error):
    if not isinstance(value, str) or not value.strip() or len(value) > max_len:
        raise RoomToolError(400, error)
    return value.strip()

class RemoteWorkers:
    def __init__(self, engine, clock=time.time):
        self.engine, self.clock = engine, clock
        with engine._db() as c:
            c.executescript(SCHEMA)

    def _room(self, c, room_id):
        if not isinstance(room_id, str) or not c.execute(
            """SELECT 1 FROM rooms r WHERE id=? AND NOT EXISTS
               (SELECT 1 FROM room_settings s WHERE s.room_id=r.id AND key='archived' AND value='1')""",
            (room_id,)).fetchone():
            raise RoomToolError(404, 'room_not_found')

    def _view(self, row):
        now = self.clock()
        state = ('revoked' if row['revoked'] is not None else
                 ('expired' if (row['expires'] or row['invite_expires']) <= now else
                  'paired' if row['access_hash'] else 'pending'))
        return {k: row[k] for k in ('id','room_id','display_name','last_seen')} | {'state': state, 'expires': row['expires'] or row['invite_expires']}

    def create(self, room_id, body):
        if body.get('confirmed') is not True:
            raise RoomToolError(400, 'explicit_worker_confirmation_required')
        name = display_title(body.get('display_name',''), 'display_name')
        now = self.clock()
        wid = 'rw-' + secrets.token_hex(8)
        code = _token('fc_rwp_')
        with self.engine._db() as c:
            c.execute('BEGIN IMMEDIATE')
            self._room(c, room_id)
            c.execute('INSERT INTO remote_workers(id,room_id,display_name,invite_hash,invite_expires,created) VALUES(?,?,?,?,?,?)',
                      (wid, room_id, name, _digest(code,'fc_rwp_'), now+PAIR_TTL, now))
            row = c.execute('SELECT * FROM remote_workers WHERE id=?',(wid,)).fetchone()
            return self._view(row) | {'pair_code': code}

    def list(self, room_id):
        with self.engine._db() as c:
            self._room(c, room_id)
            workers = []
            for r in c.execute('SELECT * FROM remote_workers WHERE room_id=? ORDER BY created DESC',(room_id,)).fetchall():
                self._expire_jobs(c,r['id'])
                job=c.execute('SELECT state,created,claimed,finished FROM remote_jobs WHERE worker_id=? ORDER BY created DESC LIMIT 1',(r['id'],)).fetchone()
                workers.append(self._view(r) | {'last_job': dict(job) if job else None})
            return workers

    def revoke(self, room_id, body):
        wid = body.get('worker_id')
        if not isinstance(wid,str) or not re.fullmatch(r'rw-[a-f0-9]{16}',wid):raise RoomToolError(400,'invalid_worker_id')
        now = self.clock()
        with self.engine._db() as c:
            c.execute('BEGIN IMMEDIATE')
            self._room(c, room_id)
            row = c.execute('SELECT * FROM remote_workers WHERE id=? AND room_id=?',(wid,room_id)).fetchone()
            if not row: raise RoomToolError(404,'worker_not_found')
            c.execute('UPDATE remote_workers SET revoked=COALESCE(revoked,?),access_hash=NULL WHERE id=?',(now,wid))
            c.execute("UPDATE remote_jobs SET state='cancelled',prompt='',finished=? WHERE worker_id=? AND state IN ('queued','claimed')",(now,wid))
            return self._view(c.execute('SELECT * FROM remote_workers WHERE id=?',(wid,)).fetchone())

    def delete(self, room_id, body):
        wid = body.get('worker_id')
        if not isinstance(wid,str) or not re.fullmatch(r'rw-[a-f0-9]{16}',wid):
            raise RoomToolError(400,'invalid_worker_id')
        if body.get('confirmed') is not True:
            raise RoomToolError(400,'explicit_worker_confirmation_required')
        with self.engine._db() as c:
            c.execute('BEGIN IMMEDIATE')
            self._room(c,room_id)
            row=c.execute('SELECT * FROM remote_workers WHERE id=? AND room_id=?',(wid,room_id)).fetchone()
            if not row:raise RoomToolError(404,'worker_not_found')
            if row['revoked'] is None:raise RoomToolError(409,'revoke_worker_first')
            # Removed hashes cannot authenticate; unique random worker IDs are never reused.
            # Existing room messages are intentionally retained as historical evidence.
            c.execute('DELETE FROM remote_jobs WHERE worker_id=? AND room_id=?',(wid,room_id))
            c.execute('DELETE FROM remote_workers WHERE id=? AND room_id=?',(wid,room_id))
            return {'id':wid,'state':'deleted'}

    def cancel_room(self, room_id):
        with self.engine._db() as c:
            c.execute('BEGIN IMMEDIATE')
            self._room(c,room_id)
            c.execute("UPDATE remote_jobs SET state='cancelled',prompt='',finished=? WHERE room_id=? AND state IN ('queued','claimed')",(self.clock(),room_id))

    def pair(self, body):
        # No owner credentials, room IDs, or paths accepted from worker.
        if set(body) != {'pair_code'}: raise RoomToolError(400, 'invalid_pair_request')
        digest = _digest(body['pair_code'],'fc_rwp_')
        now = self.clock()
        access = _token('fc_rwa_')
        with self.engine._db() as c:
            c.execute('BEGIN IMMEDIATE')
            row = c.execute('SELECT * FROM remote_workers WHERE invite_hash=?',(digest,)).fetchone()
            if not row or row['revoked'] is not None or row['access_hash'] or row['invite_expires'] <= now:
                raise RoomToolError(401,'invalid_worker_credential')
            self._room(c,row['room_id'])
            c.execute('UPDATE remote_workers SET access_hash=?,expires=?,last_seen=? WHERE id=?',
                      (_digest(access,'fc_rwa_'),now+ACCESS_TTL,now,row['id']))
            return {'access_token': access, 'worker_id': row['id'], 'expires': now+ACCESS_TTL}

    def _auth(self,c,token):
        digest = _digest(token,'fc_rwa_')
        now = self.clock()
        row = c.execute('SELECT * FROM remote_workers WHERE access_hash=?',(digest,)).fetchone()
        if not row or row['revoked'] is not None or row['expires'] <= now:
            raise RoomToolError(401,'invalid_worker_credential')
        self._room(c,row['room_id'])
        c.execute('UPDATE remote_workers SET last_seen=? WHERE id=?',(now,row['id']))
        return row

    def _expire_jobs(self,c,wid):
        now = self.clock()
        c.execute("""UPDATE remote_jobs SET state='expired',prompt='',finished=? WHERE worker_id=? AND
                   ((state='queued' AND created<=?) OR (state='claimed' AND claimed<=?))""",
                   (now,wid,now-JOB_TTL,now-JOB_TTL))

    def submit(self,room_id,worker_id,prompt):
        # Only invoked by direct owner-send entry points.
        import engine
        prompt = _text(prompt, MAX_PROMPT, 'invalid_worker_prompt')
        prompt = engine.redact(prompt)
        now = self.clock()
        jid = secrets.token_hex(16)
        mid = secrets.token_hex(8)
        with self.engine._db() as c:
            c.execute('BEGIN IMMEDIATE')
            self._room(c,room_id)
            w=c.execute('SELECT * FROM remote_workers WHERE id=? AND room_id=?',(worker_id,room_id)).fetchone()
            if not w or self._view(w)['state'] != 'paired': raise RoomToolError(404,'worker_not_connected')
            self._expire_jobs(c,worker_id)
            if c.execute("SELECT 1 FROM remote_jobs WHERE worker_id=? AND state IN ('queued','claimed')",(worker_id,)).fetchone():
                raise RoomToolError(409,'worker_busy')
            c.execute('INSERT INTO remote_jobs(id,worker_id,room_id,prompt,state,created) VALUES(?,?,?,?,?,?)',
                      (jid,worker_id,room_id,prompt,'queued',now))
            c.execute('INSERT INTO messages(id,room_id,sender,role,content,status,meta_json,created) VALUES(?,?,?,?,?,?,?,?)',
                      (mid,room_id,'user','user','@'+worker_id+' '+prompt,'done',json.dumps({'remote_job_id':jid}),now))
            c.execute('UPDATE rooms SET updated=? WHERE id=?',(now,room_id))
        return {'id':jid,'message_id':mid,'state':'queued','delivery_verified':False}

    def pull(self,token,body):
        if body: raise RoomToolError(400,'invalid_pull_request')
        now = self.clock()
        with self.engine._db() as c:
            c.execute('BEGIN IMMEDIATE')
            w = self._auth(c,token)
            self._expire_jobs(c,w['id'])
            row = c.execute("SELECT * FROM remote_jobs WHERE worker_id=? AND room_id=? AND state='queued' ORDER BY created LIMIT 1",(w['id'],w['room_id'])).fetchone()
            if not row: return {'job': None}
            # At most once: lost claims are expired, never rerun automatically.
            c.execute("UPDATE remote_jobs SET state='claimed',claimed=?,prompt='' WHERE id=?",(now,row['id']))
            return {'job':{'id':row['id'],'prompt':row['prompt'],'mode':'read-only'}}

    def complete(self,token,body):
        import engine
        if set(body) != {'id','result','ok'} or type(body['ok']) is not bool or not isinstance(body['id'],str) or not re.fullmatch(r'[a-f0-9]{32}',body['id']):
            raise RoomToolError(400,'invalid_result')
        result=engine.redact(_text(body['result'],MAX_RESULT,'invalid_result'))
        now=self.clock()
        with self.engine._db() as c:
            c.execute('BEGIN IMMEDIATE')
            w=self._auth(c,token)
            self._expire_jobs(c,w['id'])
            row=c.execute('SELECT * FROM remote_jobs WHERE id=? AND worker_id=? AND room_id=?',(body['id'],w['id'],w['room_id'])).fetchone()
            if not row:raise RoomToolError(404,'job_not_found')
            if row['state'] in ('done','failed'):return {'id':row['id'],'state':row['state'],'message_id':row['message_id']}
            if row['state']!='claimed':raise RoomToolError(409,'job_not_claimed')
            mid=secrets.token_hex(8); state='done' if body['ok'] else 'failed'
            meta={'remote_worker':True,'display_name':w['display_name'],'remote_job_id':row['id']}
            # Display as inert assistant result. Never route result mentions or commands.
            c.execute('INSERT INTO messages(id,room_id,sender,role,content,status,meta_json,created) VALUES(?,?,?,?,?,?,?,?)',
                      (mid,w['room_id'],w['id'],'assistant',result,'done',json.dumps(meta,ensure_ascii=False),now))
            c.execute('UPDATE rooms SET updated=? WHERE id=?',(now,w['room_id']))
            c.execute('UPDATE remote_jobs SET state=?,finished=?,message_id=? WHERE id=?',(state,now,mid,row['id']))
            return {'id':row['id'],'state':state,'message_id':mid}

    def owner_mention(self,room_id,text):
        # A single explicit leading worker mention, not @all, never an assistant relay.
        m=re.match(r'^\s*@(rw-[a-f0-9]{16})(?=\s|$)\s*(.*)$',text, re.S)
        if not m:
            if re.match(r'^\s*@rw-',text):raise RoomToolError(400,'invalid_worker_mention')
            return None
        return self.submit(room_id,m.group(1),m.group(2))
