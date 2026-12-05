#!/bin/bash
# Optional account verification. No sudo. Gateway listens on loopback.
set -euo pipefail
umask 077
ACCOUNT="$(id -un)"
if [[ "$#" -ne 0 ]]; then
  [[ "$#" -eq 2 && "$1" == --account ]] || { echo 'Usage: install_mac_v04.sh [--account USER]' >&2; exit 1; }
  ACCOUNT="$2"
fi
BASE="$HOME/local-ai"
DIR="$(cd "$(dirname "$0")" && pwd)"
LABEL=local.aily.llama
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
DOMAIN="gui/$(id -u)"
SERVER="$BASE/llama.cpp/build/bin/llama-server"
PYTHON="$(command -v python3)"
[[ "$(id -u)" != 0 && "$(id -un)" == "$ACCOUNT" ]] || { echo 'Use the selected non-root account.' >&2; exit 1; }
[[ -x "$SERVER" && -f "$DIR/api.key" && -f "$DIR/mac_gateway_v04.py" ]] || { echo 'Missing runtime files.' >&2; exit 1; }
[[ "$DIR" == "$BASE"/v04-runtime-* ]] || { echo 'Unexpected install directory.' >&2; exit 1; }
chmod 700 "$DIR"
chmod 600 "$DIR/api.key"
"$PYTHON" -c 'import json, ssl, plistlib, http.server; assert __import__("sys").version_info >= (3,12)'
for MODEL in Qwen3-0.6B-Q8_0.gguf Qwen3-1.7B-Q8_0.gguf Qwen3-4B-Instruct-2507-Q4_K_M.gguf; do
  [[ -s "$BASE/models/$MODEL" ]] || { echo "Missing model: $MODEL" >&2; exit 1; }
done
HELP="$($SERVER --help 2>&1)"
for FLAG in --api-key-file --no-webui --reasoning --parallel; do
  grep -Fq -- "$FLAG" <<< "$HELP" || { echo "Installed llama-server does not support $FLAG; existing setup unchanged." >&2; exit 1; }
done
/bin/launchctl print "$DOMAIN" >/dev/null 2>&1 || { echo 'Log into the Mac desktop first.' >&2; exit 1; }
mkdir -p "$HOME/Library/LaunchAgents" "$BASE/logs" "$DIR/backup"
# Check the existing definition before touching it.
if [[ -f "$PLIST" ]]; then
  "$PYTHON" - "$PLIST" "$SERVER" <<'PY'
import sys,plistlib
with open(sys.argv[1],'rb') as f: p=plistlib.load(f)
a=p.get('ProgramArguments',[])
if p.get('Label')!='local.aily.llama' or not a or not (a[0]==sys.argv[2] or (len(a)>1 and a[1].endswith('/mac_gateway_v04.py'))):
    raise SystemExit('Existing agent is not a recognized AILY installation. Stopping without changes.')
PY
  cp -p "$PLIST" "$DIR/backup/original.plist"
fi
WAS_ACTIVE=0
if /bin/launchctl print "$DOMAIN/$LABEL" >/dev/null 2>&1; then
  [[ -f "$DIR/backup/original.plist" ]] || { echo 'Existing active agent has no saved definition.' >&2; exit 1; }
  WAS_ACTIVE=1
  /bin/launchctl bootout "$DOMAIN/$LABEL"
fi
CHANGED=1
rollback() {
  local rc=$?
  if [[ "$CHANGED" == 1 ]]; then
    echo 'Install failed. Restoring previous Mac launch agent.' >&2
    /bin/launchctl bootout "$DOMAIN/$LABEL" >/dev/null 2>&1 || true
    if [[ -f "$DIR/backup/original.plist" ]]; then
      cp -p "$DIR/backup/original.plist" "$PLIST"
      if [[ "$WAS_ACTIVE" == 1 ]]; then /bin/launchctl bootstrap "$DOMAIN" "$PLIST" || echo 'Restore bootstrap failed; inspect backup.' >&2; fi
    else
      if [[ -f "$PLIST" ]]; then mv "$PLIST" "$DIR/backup/failed.plist"; fi
    fi
  fi
  exit "$rc"
}
trap rollback EXIT
# Never kill an unrelated process or a manually launched server.
for _ in {1..15}; do
  if ! /usr/sbin/lsof -nP -iTCP:8080 -sTCP:LISTEN >/dev/null 2>&1 && ! /usr/sbin/lsof -nP -iTCP:18081 -sTCP:LISTEN >/dev/null 2>&1; then break; fi
  sleep 1
done
if /usr/sbin/lsof -nP -iTCP:8080 -sTCP:LISTEN >/dev/null 2>&1 || /usr/sbin/lsof -nP -iTCP:18081 -sTCP:LISTEN >/dev/null 2>&1; then echo 'Port occupied. Stop old manual llama-server (Ctrl+C) and retry.' >&2; exit 1; fi
"$PYTHON" - "$PLIST" "$DIR" "$PYTHON" <<'PY'
import sys, pathlib, plistlib, os
p=pathlib.Path(sys.argv[1]); d=pathlib.Path(sys.argv[2]); py=sys.argv[3]
x={'Label':'local.aily.llama','ProgramArguments':[py,str(d/'mac_gateway_v04.py'),'--host','127.0.0.1','--key-file',str(d/'api.key')],'RunAtLoad':True,'KeepAlive':True,'ThrottleInterval':30,'WorkingDirectory':str(d),'StandardOutPath':str(d/'gateway.stdout.log'),'StandardErrorPath':str(d/'gateway.stderr.log')}
t=p.with_suffix('.tmp-v04'); t.write_bytes(plistlib.dumps(x)); os.chmod(t,0o600); os.replace(t,p)
PY
/bin/launchctl bootstrap "$DOMAIN" "$PLIST"
"$PYTHON" - "$DIR/api.key" <<'PY'
import sys, pathlib, urllib.request, json, time
key=pathlib.Path(sys.argv[1]).read_text().strip()
o=urllib.request.build_opener(urllib.request.ProxyHandler({}))
for _ in range(30):
    try:
        r=o.open(urllib.request.Request('http://127.0.0.1:8080/health',headers={'Authorization':'Bearer '+key}),timeout=2)
        with r:
            if json.load(r).get('gateway')=='aily-v04': break
    except Exception: pass
    time.sleep(1)
else: raise SystemExit('Gateway health check failed. Check runtime logs.')
print('Mac authenticated gateway ready (model loads on demand).')
PY
CHANGED=0
trap - EXIT
echo "Previous settings backup: $DIR/backup"
echo 'Mac v0.4 installed. Log in after restart to load the launch agent.'
