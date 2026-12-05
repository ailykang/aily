#!/usr/bin/env python3
"""Authenticated single-model llama.cpp gateway, Python stdlib, macOS."""
import argparse, hmac, json, os, re, signal, subprocess, threading, time, urllib.request, urllib.error
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

BASE=Path.home()/'local-ai'
MODELS={'fast':'Qwen3-0.6B-Q8_0.gguf','normal':'Qwen3-1.7B-Q8_0.gguf','deep':'Qwen3-4B-Instruct-2507-Q4_K_M.gguf'}
CONTEXTS=(2048,4096,8192)
BACKEND='http://127.0.0.1:18081'
OPENER=urllib.request.build_opener(urllib.request.ProxyHandler({}))
KEY=''; KEYFILE=None; THREADS=2; proc=None; current=None; profile=None; active=None; cancelled=False
ACTIVE_STAGE='idle'; LAST_INFERENCE=None
LOCK=threading.Lock(); STATE=threading.RLock()

def backend(path,body=None,timeout=5):
    data=None if body is None else json.dumps(body,ensure_ascii=False).encode()
    return OPENER.open(urllib.request.Request(BACKEND+path,data=data,headers={'Authorization':'Bearer '+KEY,'Content-Type':'application/json'}),timeout=timeout)

def stop_child():
    global proc,current,profile
    with STATE:
        if proc is not None:
            if proc.poll() is None:
                proc.terminate()
                try: proc.wait(timeout=8)
                except subprocess.TimeoutExpired: proc.kill(); proc.wait(timeout=5)
            proc=None
        current=profile=None

def check_cancel():
    with STATE:
        if cancelled: raise RuntimeError('cancelled')

def load_model(model,threads,context):
    global proc,current,profile
    check_cancel()
    with STATE:
        if cancelled: raise RuntimeError('cancelled')
        if proc is not None and proc.poll() is None and current==model and profile==(threads,context): return
        stop_child()
        p=BASE/'models'/MODELS[model]
        if not p.is_file(): raise RuntimeError('model file missing: '+model)
        exe=BASE/'llama.cpp/build/bin/llama-server'
        args=[str(exe),'-m',str(p),'-t',str(threads),'-tb',str(threads),'-c',str(context),'-ngl','0','--parallel','1','--host','127.0.0.1','--port','18081','--api-key-file',str(KEYFILE),'--no-webui','--reasoning','off']
        # Only lower priority, not a temperature guarantee.
        proc=subprocess.Popen(['/usr/bin/nice','-n','5']+args,cwd=str(BASE/'llama.cpp'),stdin=subprocess.DEVNULL)
        current=model; profile=(threads,context)
    deadline=time.monotonic()+180
    while time.monotonic()<deadline:
        check_cancel()
        with STATE:
            if proc is None or proc.poll() is not None: raise RuntimeError('llama-server exited; check Mac log')
        try:
            with backend('/health') as r:
                if json.load(r).get('status')=='ok': return
        except (OSError,ValueError): pass
        time.sleep(.5)
    stop_child(); raise RuntimeError('model loading timed out')

def _parse_mib(text):
    m=re.fullmatch(r'(\d+(?:\.\d+)?)([KMGTP])?',text.strip(),re.I)
    if not m: return None
    val=float(m[1]); unit=(m[2] or 'M').upper()
    scale={'K':1/1024,'M':1.0,'G':1024.0,'T':1048576.0,'P':1073741824.0}[unit]
    return round(val*scale,2)

def metrics(pid):
    if os.name!='posix': return {}
    result={'load_average':os.getloadavg()}
    if os.uname().sysname!='Darwin': return result
    commands={
        'cpu': ['/usr/sbin/sysctl','-n','machdep.cpu.brand_string'],
        'os': ['/usr/bin/sw_vers','-productVersion'],
        'memory': ['/usr/sbin/sysctl','-n','hw.memsize'],
        'swap': ['/usr/sbin/sysctl','-n','vm.swapusage'],
        'pressure': ['/usr/bin/memory_pressure','-Q'],
        'thermal': ['/usr/bin/pmset','-g','therm'],
    }
    if pid:
        commands['model']=['/bin/ps','-p',str(pid),'-o','%cpu=','-o','rss=']
        commands['model_threads']=['/bin/ps','-M','-p',str(pid),'-o','%cpu=']
    for key,cmd in commands.items():
        try: value=subprocess.check_output(cmd,stderr=subprocess.DEVNULL,text=True,timeout=2).strip()
        except (OSError,subprocess.SubprocessError): continue
        if key=='cpu' and value: result['cpu_model']=value
        if key=='os' and value: result['os_version']=value
        if key=='memory' and value.isdecimal(): result['memory_bytes']=int(value)
        if key=='swap':
            for label,field in (('total','swap_total_mib'),('used','swap_used_mib'),('free','swap_free_mib')):
                m=re.search(rf'\b{label}\s*=\s*([^\s]+)',value)
                if m:
                    parsed=_parse_mib(m[1])
                    if parsed is not None: result[field]=parsed
        if key=='pressure':
            match=re.search(r'(\d+)%',value)
            if match: result['memory_free_percent']=int(match[1])
        if key=='thermal':
            limits={name:int(n) for name,n in re.findall(r'(CPU_Speed_Limit|CPU_Scheduler_Limit|CPU_Available_CPUs)\s*=\s*(\d+)',value)}
            if limits: result['thermal_limits']=limits
        if key=='model':
            fields=value.split()
            if len(fields)==2 and fields[1].isdecimal():
                try: result.update(model_cpu_percent=float(fields[0]),model_rss_kib=int(fields[1]))
                except ValueError: pass
        if key=='model_threads':
            threads_cpu=[]
            for line in value.splitlines():
                line=line.strip()
                if not line: continue
                try: threads_cpu.append(float(line))
                except ValueError: pass
            if threads_cpu:
                threads_cpu.sort(reverse=True)
                result['model_thread_count']=len(threads_cpu)
                result['model_thread_cpu_percents']=threads_cpu
    result['temperature_celsius']=None
    result['temperature_source']='unmeasured'
    return result

class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args): pass
    def setup(self):
        super().setup(); self.connection.settimeout(600)
    def reply(self,code,obj):
        b=json.dumps(obj,ensure_ascii=False).encode(); self.send_response(code); self.send_header('Content-Type','application/json'); self.send_header('Content-Length',str(len(b))); self.send_header('Cache-Control','no-store'); self.end_headers(); self.wfile.write(b)
    def auth(self):
        return hmac.compare_digest(self.headers.get('Authorization','').encode(),('Bearer '+KEY).encode()) and not self.headers.get('Origin')
    def do_GET(self):
        if not self.auth(): return self.reply(401,{'error':'authentication required'})
        if self.path not in ('/health','/aily/status','/v1/models'): return self.reply(404,{'error':'not found'})
        with STATE:
            pid=proc.pid if proc is not None and proc.poll() is None else None
            threads,context=profile if pid else (None,4096)
            launch_cfg={'threads':threads,'threads_batch':threads,'context':context,'parallel':1,'ngl':0,'nice':5} if pid else None
            if self.path=='/v1/models': result={'object':'list','data':[{'id':k,'name':v,'object':'model','meta':{'n_ctx':context}} for k,v in MODELS.items() if (BASE/'models'/v).is_file()]}
            else: result={'status':'ok','gateway':'aily-v04','version':'0.4.1','model':current if pid else None,'threads':threads,'context':context,'contexts':CONTEXTS,'busy':active is not None,'active_stage':ACTIVE_STAGE if active is not None else 'idle','launch_config':launch_cfg,'last_inference':LAST_INFERENCE,'models':MODELS}
        if self.path=='/aily/status': result['metrics']=metrics(pid)
        self.reply(200,result)
    def do_POST(self):
        global active,cancelled,ACTIVE_STAGE,LAST_INFERENCE
        if not self.auth(): return self.reply(401,{'error':'authentication required'})
        if self.path not in ('/aily/load','/aily/cancel','/tokenize','/v1/chat/completions'): return self.reply(404,{'error':'not found'})
        try:
            n=int(self.headers.get('Content-Length','0'))
            if not 0<n<=2*1024*1024: raise ValueError()
            j=json.loads(self.rfile.read(n)); job=j.get('job','')
            if not isinstance(job,str) or not re.fullmatch('[a-f0-9]{32}',job): raise ValueError()
        except Exception: return self.reply(400,{'error':'invalid request'})
        if self.path=='/aily/cancel':
            with STATE:
                hit=active==job
                if hit: cancelled=True; stop_child()
            return self.reply(200,{'cancelled':hit})
        model=j.get('model'); threads=j.get('threads',2); context=j.get('context',2048)
        if not isinstance(model,str) or model not in MODELS or type(threads) is not int or threads not in (1,2) or type(context) is not int or context not in CONTEXTS:
            return self.reply(400,{'error':'invalid model, CPU or context setting'})
        if self.path=='/v1/chat/completions':
            messages=j.get('messages'); max_tokens=j.get('max_tokens',512)
            if not isinstance(messages,list) or not 1<=len(messages)<=30 or any(not isinstance(m,dict) or m.get('role') not in ('system','user','assistant') or not isinstance(m.get('content'),str) for m in messages):
                return self.reply(400,{'error':'invalid messages'})
            if type(max_tokens) is not int or not 32<=max_tokens<=max(1536,context//2):
                return self.reply(400,{'error':'invalid output limit'})
        if not LOCK.acquire(False): return self.reply(409,{'error':'another request is running'})
        started=False; success=False
        try:
            with STATE: active=job; cancelled=False; ACTIVE_STAGE='loading'
            load_model(model,threads,context); check_cancel()
            if self.path=='/aily/load': self.reply(200,{'model':model,'ctx':context}); success=True; return
            if self.path=='/tokenize':
                text=j.get('content','')
                if not isinstance(text,str) or len(text)>1000000: raise ValueError('invalid tokenization input')
                with backend('/tokenize',{'content':text,'add_special':False},30) as r: result=json.load(r)
                self.reply(200,result); success=True; return
            payload={'model':MODELS[model],'messages':messages,'stream':True,'stream_options':{'include_usage':True},'max_tokens':max_tokens,'temperature':0.2,'chat_template_kwargs':{'enable_thinking':False}}
            check_cancel()
            req_start=time.monotonic(); first_tok_at=None; usage_info={}; timings_info={}
            with STATE: ACTIVE_STAGE='prompt_eval'
            with backend('/v1/chat/completions',payload,600) as r:
                self.send_response(200); self.send_header('Content-Type','text/event-stream'); self.send_header('Cache-Control','no-store'); self.end_headers(); started=True
                for line in r:
                    check_cancel()
                    if line.startswith(b'data:'):
                        raw_data=line[5:].strip()
                        if raw_data and raw_data!=b'[DONE]':
                            try:
                                pkt=json.loads(raw_data)
                                if first_tok_at is None and any((ch.get('delta',{}).get('content') or '') for ch in pkt.get('choices',[])):
                                    first_tok_at=time.monotonic()
                                    with STATE: ACTIVE_STAGE='generating'
                                if isinstance(pkt.get('usage'),dict): usage_info=pkt['usage']
                                if isinstance(pkt.get('timings'),dict): timings_info=pkt['timings']
                            except ValueError: pass
                    self.wfile.write(line); self.wfile.flush()
            done_at=time.monotonic()
            ttft=round(first_tok_at-req_start,3) if first_tok_at is not None else None
            gen_s=round(done_at-first_tok_at,3) if first_tok_at is not None else None
            comp_tok=usage_info.get('completion_tokens') or timings_info.get('predicted_n')
            prompt_tok=usage_info.get('prompt_tokens') or timings_info.get('prompt_n')
            tps=timings_info.get('predicted_per_second')
            if tps is None and isinstance(comp_tok,int) and gen_s and gen_s>0: tps=round(comp_tok/gen_s,2)
            elif tps is not None: tps=round(float(tps),2)
            with STATE:
                LAST_INFERENCE={'model':model,'threads':threads,'context':context,'ttft_seconds':ttft,'generation_seconds':gen_s,'total_seconds':round(done_at-req_start,3),'prompt_tokens':prompt_tok,'completion_tokens':comp_tok,'tokens_per_second':tps}
            success=True
        except (BrokenPipeError,ConnectionResetError): pass
        except Exception as e:
            # Never echo prompts, auth, or upstream error bodies.
            msg=str(e) if isinstance(e,(RuntimeError,ValueError)) else 'backend request failed'
            if not started:
                try: self.reply(503,{'error':msg})
                except OSError: pass
        finally:
            with STATE:
                if not success or cancelled: stop_child()
                active=None; cancelled=False; ACTIVE_STAGE='idle'
            LOCK.release()

def main():
    global KEY,KEYFILE
    ap=argparse.ArgumentParser()
    ap.add_argument('--host', choices=('127.0.0.1',), default='127.0.0.1')
    ap.add_argument('--key-file', required=True)
    args=ap.parse_args()
    KEYFILE=Path(args.key_file); KEY=KEYFILE.read_text(encoding='ascii').strip()
    if len(KEY)<32: raise SystemExit('API key missing/too short')
    server=ThreadingHTTPServer((args.host,8080),Handler)
    def quit_server(*_):
        stop_child(); raise SystemExit(0)
    signal.signal(signal.SIGTERM,quit_server)
    try: server.serve_forever()
    finally: stop_child(); server.server_close()
if __name__=='__main__': main()
