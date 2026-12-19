"""Wait for finite training, verify actual saved adapters, then deliver offline reports."""
import json,time,sys,shlex,subprocess
from tools.stage5_ssh import connect
from tools.realweb_remote import command
from tools.realweb15_prepare import ROOT,OUT,dump
REMOTE='/root/project3-realweb-v15';PY='/data/project3-stage5/venv/bin/python'
def main():
    while True:
        c=None
        try:
            c=connect()
            with c.open_sftp() as s:
                try:result=json.loads(s.open(REMOTE+'/run15/results.json').read())
                except FileNotFoundError:result=None
            if result is not None:break
        except Exception as ex:print(type(ex).__name__,flush=True)
        finally:
            if c:c.close()
        time.sleep(45)
    print('TRAINING_ENDED',result['completed'],flush=True)
    c=connect()
    try:
        with c.open_sftp() as s:s.put(str(ROOT/'tools/realweb15_verify.py'),REMOTE+'/tools/realweb15_verify.py')
        script='cd '+REMOTE+' && export HF_HUB_OFFLINE=1 TOKENIZERS_PARALLELISM=false PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True && timeout 3700 '+PY+' -u -m tools.realweb15_verify'
        print(command(c,'nohup bash -c '+shlex.quote(script)+' > '+REMOTE+'/verification.log 2>&1 < /dev/null & echo $!'),flush=True)
    finally:c.close()
    while True:
        time.sleep(30);c=None
        try:
            c=connect();status=command(c,"pgrep -f '^"+PY+" -u -m tools.realweb15_verify$'; tail -n 1 "+REMOTE+'/verification.log',20)
            with c.open_sftp() as s:
                try:checks=json.loads(s.open(REMOTE+'/run15/reload_checks.json').read());dump(OUT/'reload_progress.json',checks)
                except FileNotFoundError:checks={}
            print(json.dumps(dict(reload_checks=len(checks.get('checks',[])),status=status['stdout'][-400:])),flush=True)
            if not any(line.strip().isdigit() for line in status['stdout'].splitlines()):break
        except Exception as ex:print(type(ex).__name__,flush=True)
        finally:
            if c:c.close()
    for module,args in (('tools.realweb15_collect',[]),('tools.realweb15_remote',['collect']),('tools.realweb15_report',[]),('tools.realweb15_audit',[])):
        r=subprocess.run([sys.executable,'-X','utf8','-u','-m',module,*args],cwd=ROOT,check=True)
    print('DELIVERY_FINISHED',flush=True)
if __name__=='__main__':main()
