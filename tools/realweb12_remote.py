"""Isolated OPD continuation deployment; credentials never enter bundle."""
import json,hashlib,tarfile,sys,shlex
from pathlib import Path
from tools.stage5_ssh import connect
from tools.realweb_remote import command
ROOT=Path(__file__).resolve().parents[1];OUT=ROOT/'outputs/realweb_training.v12.run'
REMOTE='/data/project3-realweb-v12';PY='/data/project3-stage5/venv/bin/python'
def prepare():
    if OUT.exists():raise ValueError('New run directory required')
    OUT.mkdir();src=ROOT/'outputs/realweb_training.v10'
    for n in ('tasks.json','train.jsonl','manifest.json'):(OUT/n).write_bytes((src/n).read_bytes())
    labels=[]
    for i in range(1,4):labels+=json.loads((ROOT/f'outputs/realweb_training.v9.run/opd-labels-{i}.json').read_bytes())
    (OUT/'historical_teacher_labels.json').write_text(json.dumps(labels,ensure_ascii=False),encoding='utf8')
    baseline=json.loads((ROOT/'outputs/realweb_training.v11/remote/baseline.json').read_bytes())
    c=dict(version='v12-repair-only-opd',opd_path='/data/project3-realweb-v9/run9/opd/round-3/adapter',
        gpu_cap_seconds=10800,lr=1e-6,kl=.2,max_steps=30,eval_every=5,seed=79,sampling_rounds=8,
        baseline_expected=baseline,api_calls=0,score='unchanged original v8',
        data_gate='80 distinct train states,25 clusters,20 qualified-publish continuations',
        selection='quality>=original-.25; no extra severe or unsafe; coverage>=original-.01; shorter first',
        limitations='reused development; executable planner on historical per-page Teacher silver; repair-only conditional action distillation')
    (OUT/'config.json').write_text(json.dumps(c,ensure_ascii=False,indent=2),encoding='utf8')
    hashes={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in OUT.iterdir() if p.is_file()}
    (OUT/'input_hashes.json').write_text(json.dumps(hashes,indent=2),encoding='utf8')
    print('PREPARED')
def main():
    mode=sys.argv[1]
    if mode=='prepare':prepare();return
    c=connect()
    try:
        if mode=='deploy':
            r=command(c,'test ! -e '+REMOTE+' && mkdir '+REMOTE+' && ln -s /data/project3-realweb-v4/model '+REMOTE+'/model && ln -s /data/project3-realweb-v4/html '+REMOTE+'/html')
            if r['exit_code']:raise ValueError('Remote already exists')
            files=list((ROOT/'tools').glob('realweb*.py'))+list((ROOT/'src/webextractor').glob('*.py'))
            (OUT/'source_freeze.json').write_text(json.dumps({p.relative_to(ROOT).as_posix():hashlib.sha256(p.read_bytes()).hexdigest() for p in files},indent=2),encoding='utf8')
            from tools.realweb9_delivery_audit import secrets
            needles=secrets()
            if any(v in f.read_bytes() for f in files for v in needles):raise ValueError('Credential in source')
            with tarfile.open(OUT/'bundle.tar.gz','w:gz') as tar:
                for p in files:tar.add(p,arcname=p.relative_to(ROOT).as_posix())
                for n in ('tasks.json','train.jsonl','manifest.json','historical_teacher_labels.json','config.json','input_hashes.json'):tar.add(OUT/n,arcname='experiment12/'+n)
            with c.open_sftp() as s:s.put(str(OUT/'bundle.tar.gz'),REMOTE+'/bundle.tar.gz')
            print(command(c,'cd '+REMOTE+' && tar xzf bundle.tar.gz && df -h /data'))
        elif mode=='launch':
            script='cd '+REMOTE+' && export HF_HUB_OFFLINE=1 TOKENIZERS_PARALLELISM=false PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True && timeout 11000 '+PY+' -u -m tools.realweb12_runtime'
            print(command(c,'cd '+REMOTE+' && test ! -e started && touch started && (nohup bash -c '+shlex.quote(script)+' > training.log 2>&1 < /dev/null & echo $!)'))
        elif mode=='status':
            print(command(c,'pgrep -af "[p]ython -u -m tools.realweb12_runtime"; nvidia-smi --query-gpu=memory.used,utilization.gpu --format=csv,noheader; df -h /data; tail -n 2 '+REMOTE+'/training.log | cut -c 1-1500'))
            print(command(c,'tail -n 1 '+REMOTE+'/run12/loss.jsonl 2>/dev/null; wc -l '+REMOTE+'/run12/development-step-*.jsonl 2>/dev/null'))
            with c.open_sftp() as s:
                for n in ('baseline.json','data_audit.json','update_smoke.json','checks.json','training_receipt.json','results.json','error.json'):
                    try:
                        raw=s.open(REMOTE+'/run12/'+n).read();v=json.loads(raw);p=OUT/'remote'/n;p.parent.mkdir(exist_ok=True);p.write_bytes(raw)
                        if n in ('checks.json','baseline.json','results.json','update_smoke.json'):print(n,v if n!='results.json' else {k:v[k] for k in ('status','recommend_update','seconds')})
                        if n=='data_audit.json':print(n,v)
                    except FileNotFoundError:pass
        elif mode=='collect':
            r=command(c,'cd '+REMOTE+' && tar czf delivery12.tar.gz run12 experiment12 training.log tools/realweb*.py src/webextractor/*.py && sha256sum delivery12.tar.gz',180);print(r)
            if r['exit_code']:raise ValueError('Archive failed')
            expected=r['stdout'].split()[0]
            with c.open_sftp() as s,s.open(REMOTE+'/delivery12.tar.gz','rb') as f:
                size=s.stat(REMOTE+'/delivery12.tar.gz').st_size;f.prefetch(size,max_concurrent_requests=32)
                with (OUT/'delivery12.tar.gz').open('wb') as target:
                    for b in iter(lambda:f.read(1024*1024),b''):target.write(b)
            from tools.realweb9_delivery_audit import digest
            if digest(OUT/'delivery12.tar.gz')!=expected:raise ValueError('SHA mismatch')
            with tarfile.open(OUT/'delivery12.tar.gz') as t:t.extractall(OUT/'downloaded',filter='data')
            (OUT/'download_receipt.json').write_text(json.dumps(dict(verified=True,sha256=expected,bytes=size),indent=2),encoding='utf8');print('VERIFIED_DOWNLOAD')
        else:raise ValueError('Mode')
    finally:c.close()
if __name__=='__main__':main()
