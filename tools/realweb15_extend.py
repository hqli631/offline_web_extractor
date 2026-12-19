"""Resume at a completed-cluster boundary under standing user resource permission."""
import time,json,shlex
from tools.realweb15_prepare import OUT,ROOT,dump,digest
from tools.stage5_ssh import connect
from tools.realweb_remote import command
REMOTE='/root/project3-realweb-v15'
PY='/data/project3-stage5/venv/bin/python'
def main():
    c=connect()
    try:
        with c.open_sftp() as s:
            old=s.open(REMOTE+'/tools/realweb15_runtime.py').read();(OUT/'runtime.before_resource.py').write_bytes(old)
            before=len([n for n in s.listdir(REMOTE+'/run15') if not n.endswith('.json')])
            with s.open(REMOTE+'/stop_at_boundary','w') as f:f.write('resource amendment')
        print('WAITING_SAFE_BOUNDARY',before,flush=True)
        while True:
            r=command(c,"pgrep -f '^"+PY+" -u -m tools.realweb15_runtime$'",20)
            if not r['stdout'].strip():break
            time.sleep(15)
        amendment=dict(wall_cap_seconds=36000,original_wall_cap_seconds=21600,reason='Complete all 65 clusters on existing rented resource after prolonged bridge wait; no purchase, renewal or API budget increase. User authorized reasonable resources and continuation until training ends.',time=time.time(),old_sha256=__import__('hashlib').sha256(old).hexdigest(),new_sha256=digest(ROOT/'tools/realweb15_runtime.py'))
        dump(OUT/'resource_amendment.json',amendment)
        with c.open_sftp() as s:
            s.put(str(ROOT/'tools/realweb15_runtime.py'),REMOTE+'/tools/realweb15_runtime.py')
            s.put(str(OUT/'resource_amendment.json'),REMOTE+'/experiment15/resource_amendment.json')
            s.remove(REMOTE+'/stop_at_boundary')
        script='cd '+REMOTE+' && export HF_HUB_OFFLINE=1 TOKENIZERS_PARALLELISM=false PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True && timeout 36000 '+PY+' -u -m tools.realweb15_runtime'
        print(command(c,'nohup bash -c '+shlex.quote(script)+' >> '+REMOTE+'/training.log 2>&1 < /dev/null & echo $!'),flush=True)
    finally:c.close()
if __name__=='__main__':main()
