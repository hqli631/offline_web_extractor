"""Allowlisted isolated v9 deployment, status, phase launch and verified download."""
import sys,json,time,tarfile,hashlib,shlex
from pathlib import Path
from tools.stage5_ssh import connect
from tools.realweb_remote import command
ROOT=Path(__file__).resolve().parents[1];OUT=ROOT/'outputs/realweb_training.v9.run'
REMOTE='/data/project3-realweb-v9';PY='/data/project3-stage5/venv/bin/python'
def main():
    mode=sys.argv[1];c=connect()
    try:
        if mode=='deploy':
            sources=list((ROOT/'tools').glob('realweb*.py'))+list((ROOT/'src/webextractor').glob('*.py'))
            arc=OUT/'bundle9.tar.gz'
            with tarfile.open(arc,'w:gz') as tar:
                for p in sources:tar.add(p,arcname=p.relative_to(ROOT).as_posix())
                for name in ['config.json','tasks.json','train.jsonl','manifest.json']:
                    tar.add(OUT/name,arcname='experiment9/'+name)
            freeze={p.relative_to(ROOT).as_posix():hashlib.sha256(p.read_bytes()).hexdigest() for p in sources}
            (OUT/'source_freeze.json').write_text(json.dumps(freeze,indent=2),encoding='utf8')
            with c.open_sftp() as s:s.put(str(arc),REMOTE+'/bundle9.tar.gz')
            print(command(c,'cd '+REMOTE+' && tar xzf bundle9.tar.gz && df -h /data',60))
        elif mode=='phase':
            phase=sys.argv[2];arg=sys.argv[3] if len(sys.argv)>3 else None
            if phase not in ('smoke','baseline','sft','grpo','opd-sample','opd-update'):raise ValueError('Phase')
            if arg and arg not in ('1','2','3'):raise ValueError('Round')
            ident=phase+('-'+arg if arg else '');runtime=phase+(' '+arg if arg else '')
            cap={'smoke':1000,'baseline':900,'sft':7500,'grpo':11200,'opd-sample':1300,'opd-update':1900}[phase]
            script='cd '+REMOTE+' && export HF_HUB_OFFLINE=1 TOKENIZERS_PARALLELISM=false PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True && timeout '+str(cap)+' '+PY+' -u -m tools.realweb9_runtime '+runtime
            print(command(c,'cd '+REMOTE+' && test ! -e '+ident+'.started && touch '+ident+'.started && (nohup bash -c '+shlex.quote(script)+' > '+ident+'.log 2>&1 < /dev/null & echo $!)'))
        elif mode=='status':
            print(command(c,'pgrep -af "[p]ython -u -m tools.realweb9_runtime"; nvidia-smi --query-gpu=memory.used,utilization.gpu --format=csv,noheader; df -h /data'))
            with c.open_sftp() as s:
                files=['smoke.json','baseline.json','start.json','sft/receipt.json','sft/loss.jsonl','grpo/receipt.json','grpo/rollouts.jsonl','screens.json']
                for phase in ['smoke','baseline','sft','grpo']:
                    files+=['done-'+phase+'.json','error-'+phase+'.json']
                for i in range(1,4):files+=['opd/states-'+str(i)+'.json','opd/round-'+str(i)+'/receipt.json','done-opd-sample-'+str(i)+'.json','done-opd-update-'+str(i)+'.json']
                for n in files:
                    p=OUT/'remote/run9'/n;p.parent.mkdir(parents=True,exist_ok=True);tmp=p.with_suffix(p.suffix+'.part')
                    try:s.get(REMOTE+'/run9/'+n,str(tmp));tmp.replace(p)
                    except FileNotFoundError:tmp.unlink(missing_ok=True)
                for name in ('smoke','baseline','sft','grpo','opd-sample-1','opd-update-1','opd-sample-2','opd-update-2','opd-sample-3','opd-update-3'):
                    p=OUT/'remote'/(name+'.log')
                    try:s.get(REMOTE+'/'+name+'.log',str(p))
                    except FileNotFoundError:pass
            for p in (OUT/'remote/run9').rglob('*.json'):
                if p.name.startswith(('done-','error-')) or p.name=='receipt.json':
                    r=json.loads(p.read_bytes());print(p.relative_to(OUT).as_posix(),{k:r[k] for k in ('completed','steps','stop','error_type','effective_groups','optimizer_updates','round') if k in r})
        elif mode=='put-opd':
            i=sys.argv[2];assert i in ('1','2','3')
            with c.open_sftp() as s:s.put(str(OUT/('opd-labels-'+i+'.json')),REMOTE+'/experiment9/opd-labels-'+i+'.json')
            print('opd_labels_uploaded')
        elif mode=='finalize':
            with c.open_sftp() as s:s.put(str(ROOT/'tools/realweb9_finalize.py'),REMOTE+'/tools/realweb9_finalize.py')
            script='cd '+REMOTE+' && export HF_HUB_OFFLINE=1 TOKENIZERS_PARALLELISM=false && timeout 1800 '+PY+' -u -m tools.realweb9_finalize'
            print(command(c,'cd '+REMOTE+' && test ! -e finalize.started && touch finalize.started && (nohup bash -c '+shlex.quote(script)+' > finalize.log 2>&1 < /dev/null & echo $!)'))
        elif mode=='collect':
            expected=json.loads((OUT/'source_freeze.json').read_bytes());observed={}
            with c.open_sftp() as s:
                for name in expected:
                    # Read-only verification of the actual complete dependency set.
                    with s.open(REMOTE+'/'+name,'rb') as f:observed[name]=hashlib.sha256(f.read()).hexdigest()
            (OUT/'remote_source_hashes.json').write_text(json.dumps(observed,indent=2),encoding='utf8')
            r=command(c,'cd '+REMOTE+' && tar czf delivery9.tar.gz run9 experiment9 *.log tools/realweb9*.py tools/realweb8_protocol.py && sha256sum delivery9.tar.gz',180)
            if r['exit_code']:raise RuntimeError('Archive failed')
            with c.open_sftp() as s:s.get(REMOTE+'/delivery9.tar.gz',str(OUT/'delivery9.tar.gz'))
            sha=hashlib.sha256((OUT/'delivery9.tar.gz').read_bytes()).hexdigest();assert sha==r['stdout'].split()[0]
            with tarfile.open(OUT/'delivery9.tar.gz') as tar:tar.extractall(OUT/'downloaded',filter='data')
            (OUT/'download_receipt.json').write_text(json.dumps(dict(verified=True,sha256=sha,bytes=(OUT/'delivery9.tar.gz').stat().st_size),indent=2),encoding='utf8')
            print('verified_download')
        else:raise ValueError('Unknown mode')
    finally:c.close()
if __name__=='__main__':main()
