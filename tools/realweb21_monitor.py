"""Read-only bounded foreground-job monitoring; never restarts training."""
import json
import shlex
import time
from tools.realweb20_ssh import connect
from tools.realweb21_prepare import OUT
from tools.realweb_remote import command

SCRIPT='''import json,pathlib
p=pathlib.Path('/root/project3-realweb-v21')
phase=2 if (p/'final.started').exists() else 1
r=p/('run21-final' if phase==2 else 'run21')
exitfile=p/('final.exit_code' if phase==2 else 'exit_code')
out={'terminal':exitfile.exists(),'phase':phase}
if out['terminal']:out['exit_code']=exitfile.read_text().strip()
f=r/'loss.jsonl'
if f.exists():
 line=f.read_text().splitlines()[-1];x=json.loads(line)
 out.update({k:x[k] for k in ['step','combined_step','epoch','teacher_ce','anchor_kl','seconds'] if k in x})
f=r/'checks.json'
if f.exists():
 x=json.loads(f.read_text())[-1]
 out['last_check']={k:x[k] for k in ['step','score100','mean_steps','page_coverage','severe_rate','unsafe_publications','safe']}
for name in ['development-old.jsonl','development-new.jsonl']:
 f=r/name
 if f.exists():out[name]=len(f.read_text().splitlines())
f=r/'error.json'
if f.exists():out['error']=json.loads(f.read_text())
print(json.dumps(out))
'''


def main():
    c=connect();started=time.monotonic();last=None
    try:
        while time.monotonic()-started<6000:
            r=command(c,'/data/project3-stage5/venv/bin/python -c '+shlex.quote(SCRIPT),30)
            if r['exit_code']:raise RuntimeError('Read-only monitoring failed')
            x=json.loads(r['stdout'])
            with (OUT/'monitor.jsonl').open('a',encoding='utf-8') as f:
                f.write(json.dumps(dict(monitor_seconds=time.monotonic()-started,**x))+'\n')
            milestone=(x['phase'],x.get('step',0)//10,json.dumps(x.get('last_check')),x['terminal'])
            if milestone!=last:
                print(json.dumps(x),flush=True);last=milestone
            if x['terminal']:break
            time.sleep(20)
    finally:c.close()


if __name__=='__main__':main()
