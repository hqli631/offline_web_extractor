"""Credential-free allowlisted bundle; credentials read only by SSH transport."""
import json,tarfile,sys,time,io
from pathlib import Path
from tools.realweb_env import sha,dump
from tools.stage5_ssh import connect
ROOT=Path(__file__).resolve().parents[1];EXP=ROOT/'outputs/realweb_training.v2';REMOTE='/data/project3-realweb-v2'
def read(p):return json.loads(Path(p).read_bytes())
def command(c,cmd,timeout=60):
    _,o,e=c.exec_command(cmd,timeout=timeout);return dict(stdout=o.read().decode('utf8','replace'),stderr=e.read().decode('utf8','replace'),exit_code=o.channel.recv_exit_status())
def prepare():
    manifest=read(EXP/'manifest.json')
    if not manifest['ready'] or not manifest['reward_audit_passed']:raise ValueError('Preparation gates failed')
    files=list((ROOT/'src/webextractor').glob('*.py'))+[ROOT/'tools'/n for n in ('realweb_env.py','realweb_worker.py','realweb_evaluate.py')]
    files=[p for p in files if p.exists()]
    plan=dict(status='FROZEN',model='Qwen/Qwen2.5-0.5B-Instruct',model_revision='7ae557604adf67be50417f59c2c2f167def9a775',gpu='NVIDIA GeForce RTX 3090',gpu_seconds_cap=21600,sft_steps_cap=600,sft_seconds_cap=5400,grpo_groups_cap=64,grpo_seconds_cap=5400,api_calls_cap=60,api_cost_cap_cny=5,api_used=0,resource_cost='user supplied rental; monetary amount unknown',files_sha256={p.relative_to(ROOT).as_posix():sha(p.read_bytes()) for p in files},data_manifest_sha256=sha((EXP/'manifest.json').read_bytes()))
    dump(EXP/'training_plan.json',plan)
    paths={p['local_path'] for t in read(EXP/'tasks.json') for p in t['pages']}
    archive=EXP/'training_bundle.tar.gz'
    with tarfile.open(archive,'w:gz') as tar:
        for p in files:tar.add(p,arcname=p.relative_to(ROOT).as_posix())
        for name in ('manifest.json','tasks.json','train.jsonl','validation.jsonl','reward_audit.json','training_plan.json'):tar.add(EXP/name,arcname='experiment/'+name)
        for p in sorted(paths):tar.add(p,arcname='html/'+Path(p).name)
    c=connect()
    try:
        check=command(c,'test ! -e '+REMOTE+' && mkdir '+REMOTE)
        if check['exit_code']:raise ValueError('Remote new directory unavailable')
        with c.open_sftp() as s:s.put(str(archive),REMOTE+'/bundle.tar.gz')
        result=command(c,'cd '+REMOTE+' && tar xzf bundle.tar.gz && /data/project3-stage5/venv/bin/python -c '+"'import torch; print(torch.cuda.get_device_name(0))'")
        dump(EXP/'remote_prepare.json',result)
        if result['exit_code']:raise ValueError('remote preflight failed')
    finally:c.close()
def launch():
    c=connect()
    try:
        # timeout wraps all GPU work, including evaluations. No automatic renewal.
        script='cd '+REMOTE+' && export PYTHONPATH='+REMOTE+' && export HF_HUB_OFFLINE=1 && export TOKENIZERS_PARALLELISM=false && export PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True && timeout 21600 bash -c '+"'/data/project3-stage5/venv/bin/python -u -m tools.realweb_worker sft && /data/project3-stage5/venv/bin/python -u -m tools.realweb_worker grpo'"
        result=command(c,'nohup bash -c '+__import__('shlex').quote(script)+' > '+REMOTE+'/training.log 2>&1 < /dev/null & echo $!')
        dump(EXP/'launch.json',dict(**result,remote_directory=REMOTE,launched_at=time.time()))
    finally:c.close()
def collect():
    c=connect()
    try:
        print(json.dumps(command(c,'tail -n 5 '+REMOTE+'/training.log; test -e '+REMOTE+'/run/grpo/receipt.json && cat '+REMOTE+'/run/grpo/receipt.json; pgrep -af "tools.realweb_worker" | head -4'),ensure_ascii=False))
        with c.open_sftp() as s:
            for remote,local in [('training.log','training.log'),('run/sft/receipt.json','sft/receipt.json'),('run/sft/encoding.json','sft/encoding.json'),('run/sft/loss.jsonl','sft/loss.jsonl'),('run/grpo/receipt.json','grpo/receipt.json')]:
                p=EXP/'remote'/local;p.parent.mkdir(parents=True,exist_ok=True)
                try:s.get(REMOTE+'/'+remote,str(p))
                except FileNotFoundError:pass
    finally:c.close()
def final_launch():
    c=connect()
    try:
        with c.open_sftp() as s:s.put(str(EXP/'final_bundle.tar.gz'),REMOTE+'/final_bundle.tar.gz')
        r=command(c,'cd '+REMOTE+' && tar xzf final_bundle.tar.gz && test -f run/grpo/receipt.json')
        if r['exit_code']:raise ValueError('training not complete')
        # Reserve previous attempts conservatively; 2h eval cap + 3h training cap < 6h.
        script='cd '+REMOTE+' && export PYTHONPATH='+REMOTE+' && export HF_HUB_OFFLINE=1 && export TOKENIZERS_PARALLELISM=false && timeout 7200 /data/project3-stage5/venv/bin/python -u -m tools.realweb_evaluate'
        result=command(c,'nohup bash -c '+__import__('shlex').quote(script)+' > '+REMOTE+'/evaluation.log 2>&1 < /dev/null & echo $!')
        dump(EXP/'final_launch.json',dict(**result,started_at=time.time()))
    finally:c.close()
def freeze_models():
    c=connect()
    try:
        script="import json,hashlib; from pathlib import Path; r=Path('"+REMOTE+"'); s=json.loads((r/'run/sft/receipt.json').read_bytes()); g=json.loads((r/'run/grpo/receipt.json').read_bytes()); paths=[Path(s['best']['path']),Path(g['selected_adapter']),Path('/data/project3-stage5/curriculum.v2/training.v1/adapter')]; h={str(p):hashlib.sha256(p.read_bytes()).hexdigest() for d in paths for p in d.glob('*') if p.is_file()}; print(json.dumps(dict(training_complete=True,sft=s['best']['path'],grpo=g['selected_adapter'],files_sha256=h)))"
        result=command(c,'/data/project3-stage5/venv/bin/python -c '+__import__('shlex').quote(script))
        if result['exit_code']:raise ValueError('Cannot freeze incomplete training')
        dump(EXP/'model_freeze.json',json.loads(result['stdout']))
    finally:c.close()
def final_collect():
    c=connect()
    try:
        print(json.dumps(command(c,'tail -n 3 '+REMOTE+'/evaluation.log; test -e '+REMOTE+'/run/final/receipt.json && echo EVALUATION_DONE')))
        with c.open_sftp() as s:
            for name in ('metrics.json','receipt.json'):
                target=EXP/'remote/final'/name;target.parent.mkdir(parents=True,exist_ok=True)
                try:s.get(REMOTE+'/run/final/'+name,str(target))
                except FileNotFoundError:pass
    finally:c.close()
def download():
    c=connect()
    try:
        result=command(c,'cd '+REMOTE+' && tar czf results.tar.gz run training.log training.path_failure.log run.path_failure evaluation.log',timeout=120)
        if result['exit_code']:raise ValueError('archive failed '+result['stderr'])
        archive=EXP/'remote_results.tar.gz'
        with c.open_sftp() as s:s.get(REMOTE+'/results.tar.gz',str(archive))
        with tarfile.open(archive,'r:gz') as tar:
            target=EXP/'remote_full';target.mkdir(exist_ok=True)
            for member in tar.getmembers():
                dest=(target/member.name).resolve()
                if not dest.is_relative_to(target.resolve()) or member.issym() or member.islnk():raise ValueError('unsafe archive path')
            tar.extractall(target,filter='data')
        # Canonical quick-view copies, full original run retained alongside them.
        import shutil
        for name in ('sft','grpo','final'):
            src=target/'run'/name;dst=EXP/'remote'/name
            if src.exists():shutil.copytree(src,dst,dirs_exist_ok=True)
        dump(EXP/'download_receipt.json',dict(archive_sha256=sha(archive.read_bytes()),bytes=archive.stat().st_size,remote_directory=REMOTE))
    finally:c.close()
if __name__=='__main__':globals()[sys.argv[1]]()
