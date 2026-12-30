"""Outbound-only worker client. Run on a separately restricted OS account.

The server supplies only an explicit owner prompt, not commands or project paths.
The local operator chooses the Codex executable and dedicated authenticated home.
The beta is text-only; it does not expose a checkout or shell tools.
"""
import argparse
import getpass
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
from urllib.parse import urlsplit
from urllib.request import Request, build_opener, HTTPRedirectHandler, ProxyHandler
from urllib.error import HTTPError, URLError

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):
        return None

def validate_base(base):
    u=urlsplit(base)
    if not u.hostname or u.username or u.password or u.query or u.fragment or u.path not in ('','/'):
        raise ValueError('Use the worker server origin only; never put a token in a URL.')
    if u.scheme!='https' and not (u.scheme=='http' and u.hostname in ('127.0.0.1','::1','localhost')):
        raise ValueError('HTTPS or explicitly forwarded loopback HTTP only.')
    return base.rstrip('/')

def request(base,path,body,token=None):
    headers={'Content-Type':'application/json','User-Agent':'AILY-RemoteWorker/1'}
    if token:headers['Authorization']='Bearer '+token
    opener=build_opener(ProxyHandler({}),NoRedirect())
    req=Request(validate_base(base)+'/api/remote-worker/'+path, data=json.dumps(body).encode(),headers=headers,method='POST')
    with opener.open(req,timeout=15) as r:
        raw=r.read(131073)
        if len(raw)>131072:raise ValueError('Server reply too large')
        result=json.loads(raw.decode('utf-8'))
        if not isinstance(result,dict) or result.get('ok') is not True:raise ValueError('Invalid server reply')
        return result

# Required options are checked before pairing; older clients fail closed.
REQUIRED_FLAGS = ('--ignore-user-config','--ignore-rules','--strict-config','--ephemeral','--sandbox','--disable')
DISABLED_FEATURES = ('shell_tool','unified_exec','apps','plugins','hooks','multi_agent','remote_plugin','shell_snapshot','skill_search','skill_mcp_dependency_install')
# No user-specific environment, API keys, tokens, proxies, or arbitrary credentials.
ENV_KEYS = {'SYSTEMROOT','WINDIR','SYSTEMDRIVE','COMSPEC','TEMP','TMP','TMPDIR','LANG','LC_ALL','LC_CTYPE'}

def isolated_env(home,exe):
    env={k:v for k,v in os.environ.items() if k.upper() in ENV_KEYS}
    # A dedicated authenticated home is selected locally. No inherited personal HOME.
    env['HOME']=str(home);env['USERPROFILE']=str(home);env['CODEX_HOME']=str(home)
    env['APPDATA']=str(home/'appdata');env['LOCALAPPDATA']=str(home/'localappdata')
    if os.name=='nt':
        sysroot=Path(env.get('SYSTEMROOT',r'C:\Windows'))
        env['PATH']=os.pathsep.join(str(x) for x in (exe.parent,sysroot/'System32',sysroot))
    else:env['PATH']=os.pathsep.join((str(exe.parent),'/usr/bin','/bin'))
    return env

def verify_cli(exe,home):
    # Use only help, no provider login or model invocation.
    res=subprocess.run([str(exe),'exec','--help'],env=isolated_env(home,exe),encoding='utf-8',
                       errors='replace',capture_output=True,timeout=15)
    if res.returncode or not all(flag in res.stdout for flag in REQUIRED_FLAGS):
        raise RuntimeError('Codex CLI lacks required isolation flags; upgrade before pairing.')

def execute(job,exe,codex_home):
    prompt=job.get('prompt')
    if job.get('mode')!='read-only' or not isinstance(prompt,str) or not 0<len(prompt)<=8000:
        raise ValueError('Invalid job')
    exe=Path(exe);codex_home=Path(codex_home)
    cmd=[str(exe),'exec','--ephemeral','--ignore-user-config','--ignore-rules','--strict-config',
         '--json','--sandbox','read-only','--skip-git-repo-check','-c','approval_policy="never"',
         '-c','mcp_servers={}','-c','web_search="disabled"','-c','shell_environment_policy.inherit="none"',
         '-c','project_doc_max_bytes=0','-c','forced_login_method="chatgpt"','-c','model_provider="openai"','-c','cli_auth_credentials_store="file"']
    for feature in DISABLED_FEATURES:cmd+=['--disable',feature]
    cmd+=['-']
    # OS/VM restrictions are mandatory; CLI flags are defense-in-depth, not an OS ACL.
    safe_prompt=('You are a text-only isolated remote work assistant. Use no tools, files, '
                 'shell, network or other agents. Answer only from the explicit task text. '
                 'Do not ask for or expose secrets.\n\n'+prompt)
    with tempfile.TemporaryDirectory(prefix='aily-worker-empty-',dir=codex_home) as empty:
        proc=subprocess.run(cmd,cwd=empty,input=safe_prompt,encoding='utf-8',errors='replace',
                            env=isolated_env(codex_home,exe),capture_output=True,timeout=480)
    lines=[]
    for line in proc.stdout.splitlines():
        try: event=json.loads(line)
        except ValueError:continue
        if event.get('type') in ('item.started','item.updated','item.completed'):
            item=event.get('item') or {}
            if item.get('type') not in ('agent_message','reasoning','error'):
                return {'ok':False,'result':'Worker isolation check failed: non-text activity detected.'}
        if event.get('type')=='item.completed':
            item=event.get('item') or {}
            if item.get('type')=='agent_message' and isinstance(item.get('text'),str):
                lines.append(item['text'])
    if proc.returncode or not lines:return {'ok':False,'result':'Codex execution failed or returned no final response (local diagnostics omitted).'}
    return {'ok':True,'result':'\n'.join(lines)[:12000]}

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--server',required=True)
    p.add_argument('--codex-exe',required=True,type=Path)
    p.add_argument('--codex-home',required=True,type=Path)
    p.add_argument('--confirm-isolated',action='store_true',help='Confirm a restricted account/VM and independent organization permission')
    p.add_argument('--once',action='store_true',help='Poll a single time then exit')
    a=p.parse_args()
    base=validate_base(a.server)
    if not a.confirm_isolated:p.error('Run only in a separately restricted OS account/VM with approved provider egress; confirm --confirm-isolated.')
    home=a.codex_home.resolve(strict=True);exe=a.codex_exe.resolve(strict=True)
    if not home.is_dir() or not exe.is_file():p.error('Dedicated Codex home and executable must exist')
    if os.name=='nt' and exe.suffix.lower()!='.exe':p.error('Use the trusted native Codex executable, not a shell script')
    standard=(Path.home()/'.codex').resolve()
    if home==standard:p.error('Use a separate Codex home, not the normal session directory')
    try:verify_cli(exe,home)
    except (RuntimeError,OSError,subprocess.TimeoutExpired) as e:p.error(str(e))
    mode=input('Pairing code (p) or existing worker token (t)? [p/t] ').strip().lower()
    if mode=='p':
        pair=request(base,'pair',{'pair_code':getpass.getpass('One-time pairing code: ')})
        token=pair['access_token']
        print('Worker paired. Token retained in memory only; stopping requires pairing a new worker or securely retaining the token externally.')
    elif mode=='t':
        token=getpass.getpass('Worker access token: ')
    else:p.error('Choose p or t')
    while True:
        try:
            job=request(base,'pull',{},token)['job']
        except HTTPError as e:
            if e.code in (401,403,404):print('Disconnected or revoked.');return
            if a.once:raise
            time.sleep(10);continue
        except (URLError,TimeoutError):
            if a.once:raise
            time.sleep(10);continue
        if job:
            try: outcome=execute(job,exe,home)
            except (OSError,ValueError,subprocess.TimeoutExpired):
                outcome={'ok':False,'result':'Worker execution failed or timed out; check the remote computer.'}
            try: request(base,'complete',{'id':job['id'],**outcome},token)
            except HTTPError as e:
                if e.code in (401,403,404,409):print('Result rejected: worker revoked, expired or disconnected.');return
                raise
        if a.once:return
        time.sleep(5)

if __name__=='__main__':
    main()
