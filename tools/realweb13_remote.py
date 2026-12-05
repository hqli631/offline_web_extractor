"""Isolated system-disk deployment and verified result collection."""
import json,tarfile,shlex,hashlib,sys
from pathlib import Path
from tools.stage5_ssh import connect
from tools.realweb_remote import command
from tools.realweb9_delivery_audit import secrets,digest
ROOT=Path(__file__).resolve().parents[1];OUT=ROOT/'outputs/realweb_training.v13'
REMOTE='/root/project3-realweb-v13';PY='/data/project3-stage5/venv/bin/python'
def main():
    mode=sys.argv[1];c=connect()
    try:
        if mode=='deploy':
            files=list((ROOT/'tools').glob('*.py'))+list((ROOT/'src/webextractor').glob('*.py'))
            needles=secrets()
            if any(v in f.read_bytes() for f in files for v in needles):raise ValueError('Secret in source')
            hashes={f.relative_to(ROOT).as_posix():digest(f) for f in files}
            (OUT/'source_freeze.json').write_text(json.dumps(hashes,indent=2),encoding='utf8')
            inputs={n:digest(OUT/n) for n in ('config.json','rows.json','tasks.json','manifest.json','data_audit.json','routes.json')}
            (OUT/'input_hashes.json').write_text(json.dumps(inputs,indent=2),encoding='utf8')
            with tarfile.open(OUT/'bundle.tar.gz','w:gz') as t:
                for f in files:t.add(f,arcname=f.relative_to(ROOT).as_posix())
                for n in list(inputs)+['input_hashes.json']:t.add(OUT/n,arcname='experiment13/'+n)
            r=command(c,'test ! -e '+REMOTE+' && mkdir '+REMOTE+' && ln -s /data/project3-realweb-v4/model '+REMOTE+'/model && ln -s /data/project3-realweb-v4/html '+REMOTE+'/html')
            if r['exit_code']:raise ValueError('New remote directory required')
            with c.open_sftp() as s:s.put(str(OUT/'bundle.tar.gz'),REMOTE+'/bundle.tar.gz')
            print(command(c,'cd '+REMOTE+' && tar xzf bundle.tar.gz && df -h .'))
        elif mode=='launch':
            script='cd '+REMOTE+' && export HF_HUB_OFFLINE=1 TOKENIZERS_PARALLELISM=false PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True && timeout 11000 '+PY+' -u -m tools.realweb13_runtime'
            print(command(c,'cd '+REMOTE+' && test ! -e started && touch started && (nohup bash -c '+shlex.quote(script)+' > training.log 2>&1 < /dev/null & echo $!)'))
        elif mode=='status':
            print(command(c,'nvidia-smi --query-gpu=memory.used,utilization.gpu --format=csv,noheader; tail -n 1 '+REMOTE+'/training.log | cut -c 1-1200; tail -n 1 '+REMOTE+'/run13/loss.jsonl 2>/dev/null; wc -l '+REMOTE+'/run13/development-*.jsonl 2>/dev/null'))
            with c.open_sftp() as s:
                for n in ('baseline.json','checks.json','training_receipt.json','results.json','error.json'):
                    try:
                        raw=s.open(REMOTE+'/run13/'+n).read();v=json.loads(raw);(OUT/'remote').mkdir(exist_ok=True);(OUT/'remote'/n).write_bytes(raw)
                        if n=='checks.json':print('checks',[{k:r[k] for k in ('epoch','score100','mean_steps','safe','target_probability','greedy_changed')} for r in v])
                        elif n in ('baseline.json','error.json'):print(n,v)
                        elif n=='results.json':print(n,{k:v[k] for k in ('status','recommend_update','seconds')})
                    except FileNotFoundError:pass
        elif mode=='reload':
            script='''import json,torch
from pathlib import Path
from peft import PeftModel
from tools.realweb13_protocol import configure
root=Path.cwd(); w=configure(root); b,t=w.load()
m=PeftModel.from_pretrained(b,str(root/'run13/epoch-1/policy'));m.eval();p=w.Policy(m,t)
r=json.loads((root/'experiment13/rows.json').read_bytes())[0]
with torch.no_grad(): lp=p.distribution(r['state'],w.menu(r['state']))
ii=[i for i,a in enumerate(w.menu(r['state'])) if a in r['targets']]
actual=float(lp[ii].exp().sum())
expected=json.loads((root/'run13/behavior-epoch-1.json').read_bytes())[0]['target_probability']
result=dict(loadable=True,id=r['id'],target_probability=actual,expected_probability=expected,absolute_error=abs(actual-expected),passed=abs(actual-expected)<1e-4)
(root/'run13/reload_audit.json').write_text(json.dumps(result,indent=2))
print(json.dumps(result));assert result['passed']
'''
            print(command(c,'cd '+REMOTE+' && HF_HUB_OFFLINE=1 TOKENIZERS_PARALLELISM=false '+PY+' -c '+shlex.quote(script),180))
        elif mode=='collect':
            r=command(c,'cd '+REMOTE+' && tar czf delivery13.tar.gz run13 experiment13 training.log tools/*.py src/webextractor/*.py && sha256sum delivery13.tar.gz',180)
            if r['exit_code']:raise ValueError('Archive failed')
            expected=r['stdout'].split()[0]
            with c.open_sftp() as s,s.open(REMOTE+'/delivery13.tar.gz','rb') as f:
                size=s.stat(REMOTE+'/delivery13.tar.gz').st_size;f.prefetch(size,max_concurrent_requests=32)
                with (OUT/'delivery13.tar.gz').open('wb') as target:
                    for block in iter(lambda:f.read(1024*1024),b''):target.write(block)
            if digest(OUT/'delivery13.tar.gz')!=expected:raise ValueError('SHA mismatch')
            with tarfile.open(OUT/'delivery13.tar.gz') as t:t.extractall(OUT/'downloaded',filter='data')
            (OUT/'download_receipt.json').write_text(json.dumps(dict(verified=True,sha256=expected,bytes=size),indent=2),encoding='utf8');print('VERIFIED_DOWNLOAD',size)
    finally:c.close()
if __name__=='__main__':main()
