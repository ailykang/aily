"""Windows installation helper. Never prints API key."""
import argparse, sqlite3, secrets
from pathlib import Path
p=argparse.ArgumentParser(); p.add_argument('action',choices=['backup','key']); p.add_argument('paths',nargs='+'); a=p.parse_args()
if a.action=='backup':
    if len(a.paths)!=2: raise SystemExit('Expected source and backup')
    with sqlite3.connect(a.paths[0]) as src, sqlite3.connect(a.paths[1]) as dst:
        src.backup(dst)
        if dst.execute('PRAGMA integrity_check').fetchone()[0]!='ok': raise SystemExit('Database integrity check failed')
else:
    if len(a.paths)!=1: raise SystemExit('Expected key path')
    f=Path(a.paths[0]); f.parent.mkdir(parents=True,exist_ok=True)
    if not f.exists():
        with f.open('x',encoding='ascii') as out: out.write(secrets.token_urlsafe(48))
    if len(f.read_text(encoding='ascii').strip())<32: raise SystemExit('Invalid existing key')
