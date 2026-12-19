"""Pinned deployment and checksum-verified result download for v21."""
import hashlib
import json
import shlex
import tarfile
from pathlib import Path,PurePosixPath

from tools.realweb21_prepare import ROOT,OUT,write
from tools.realweb20_ssh import connect
from tools.realweb_remote import command
from tools.realweb9_delivery_audit import secrets,digest

REMOTE='/root/project3-realweb-v21'
PY='/data/project3-stage5/venv/bin/python'
MODULES='''realweb4_core realweb4_env realweb4_score realweb4_worker realweb5_common
realweb5_worker realweb5_grpo realweb6_runtime realweb6_blocks realweb7_grpo
realweb8_protocol realweb10_protocol realweb11_plan realweb12_runtime realweb12_repair_policy
realweb21_runtime realweb21_teacher'''.split()


def remote(c,cmd,timeout=60):
    r=command(c,cmd,timeout)
    if r['exit_code']:raise RuntimeError(str(r))
    return r['stdout'].strip()


def deploy():
    files={f'tools/{n}.py':ROOT/'tools'/f'{n}.py' for n in MODULES}
    files.update({p.relative_to(ROOT).as_posix():p for p in (ROOT/'src/webextractor').glob('*.py')})
    for name in ['tasks.json','config.json','manifest.json','soft_targets.jsonl','data_audit.json']:
        files['experiment21/'+name]=OUT/name
    needles=secrets()
    for p in files.values():
        if any(s in p.read_bytes() for s in needles):raise ValueError('Credential found in upload')
    hashes={k:digest(p) for k,p in files.items()}
    write(OUT/'bundle_inputs.json',hashes);files['experiment21/bundle_inputs.json']=OUT/'bundle_inputs.json'
    with tarfile.open(OUT/'bundle.tar.gz','x:gz') as tar:
        for name,p in files.items():tar.add(p,arcname=name)
    c=connect()
    try:
        config=json.loads((OUT/'config.json').read_bytes())
        status=remote(c,'nvidia-smi --query-gpu=name,memory.free --format=csv,noheader; df -PB1 / /data; '+
            'sha256sum '+config['base_opd_path']+'/adapter_model.safetensors '+config['base_opd_path']+'/adapter_config.json')
        for name,expected in config['base_adapter_hashes'].items():
            if expected not in status:raise ValueError('Old adapter hash mismatch: '+name)
        lines=status.splitlines()
        if '3090' not in lines[0] or int(lines[0].split(',')[-1].strip().split()[0])<20000:
            raise ValueError('GPU unavailable')
        free=int(lines[2].split()[3])
        if free<1_000_000_000:raise ValueError('Insufficient isolated output disk')
        remote(c,f'test ! -e {REMOTE} && mkdir {REMOTE} && cd {REMOTE} && ln -s /data/project3-realweb-v4/model model && ln -s /data/project3-realweb-v4/html html')
        with c.open_sftp() as s:s.put(str(OUT/'bundle.tar.gz'),REMOTE+'/bundle.tar.gz')
        if remote(c,f'cd {REMOTE} && sha256sum bundle.tar.gz').split()[0]!=digest(OUT/'bundle.tar.gz'):
            raise ValueError('Upload hash mismatch')
        remote(c,f'cd {REMOTE} && tar xzf bundle.tar.gz && {PY} -B -c "import tools.realweb21_runtime"')
        (OUT/'remote_preflight.txt').write_text(status,encoding='utf-8')
        print('FROZEN_DEPLOYMENT_VERIFIED')
    finally:c.close()


def launch():
    c=connect()
    try:
        seconds=json.loads((OUT/'config.json').read_bytes())['gpu_seconds_cap']
        payload=(f'cd {REMOTE} && export HF_HUB_OFFLINE=1 TOKENIZERS_PARALLELISM=false '+
            f'PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True && timeout --signal=TERM --kill-after=10 {seconds} '+
            f'{PY} -B -u -m tools.realweb21_runtime; code=$?; printf "%s\\n" "$code" > exit_code')
        print(remote(c,f'cd {REMOTE} && test ! -e started && mkdir started && '+
            f'(nohup bash -c {shlex.quote(payload)} > training.log 2>&1 < /dev/null & echo $!)'))
    finally:c.close()


def status():
    c=connect()
    try:
        print(remote(c,f'cd {REMOTE} && if [ -f exit_code ]; then echo TERMINAL; cat exit_code; else echo RUNNING; fi; '+
            'nvidia-smi --query-gpu=memory.used,utilization.gpu --format=csv,noheader; '+
            'for f in run21/development-old.jsonl run21/development-step-*.jsonl run21/loss.jsonl; do test ! -f "$f" || wc -l "$f"; done; '+
            'test ! -f run21/loss.jsonl || tail -n 1 run21/loss.jsonl; tail -c 2200 training.log'))
    finally:c.close()


def strengthen():
    c=connect()
    try:
        remote(c,f'cd {REMOTE} && test -f exit_code && test "$(cat exit_code)" = 0 && test ! -e final.started')
        result=json.loads(remote(c,f'cd {REMOTE} && cat run21/result.json'))
        checks=json.loads(remote(c,f'cd {REMOTE} && cat run21/checks.json'))
        if result['recommend'] or not all(x['safe'] for x in checks) or 5400-result['gpu_seconds']<900:
            print('STRENGTH_EXTENSION_SKIPPED_BY_FIXED_GATE');return
        path=ROOT/'tools/realweb21_strength.py';sha=digest(path)
        write(OUT/'strength_input_hashes.json',dict(source_sha256=sha,
            original_config_sha256=digest(OUT/'config.json'),original_data_sha256=digest(OUT/'soft_targets.jsonl'),
            cumulative_gpu_cap_seconds=5400,reason='single recorded coverage/strength amendment'))
        with c.open_sftp() as s:s.put(str(path),REMOTE+'/tools/realweb21_strength.py')
        if remote(c,f'cd {REMOTE} && sha256sum tools/realweb21_strength.py').split()[0]!=sha:
            raise ValueError('Strength source transfer mismatch')
        seconds=int(5400-result['gpu_seconds'])
        payload=(f'cd {REMOTE} && export HF_HUB_OFFLINE=1 TOKENIZERS_PARALLELISM=false '+
            f'PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True && timeout --signal=TERM --kill-after=10 {seconds} '+
            f'{PY} -B -u -m tools.realweb21_strength; code=$?; printf "%s\\n" "$code" > final.exit_code')
        print(remote(c,f'cd {REMOTE} && mkdir final.started && '+
            f'(nohup bash -c {shlex.quote(payload)} > final.log 2>&1 < /dev/null & echo $!)'))
    finally:c.close()


def collect():
    c=connect()
    try:
        remote(c,f'cd {REMOTE} && test -f exit_code && test "$(cat exit_code)" = 0')
        with c.open_sftp() as s:
            s.put(str(ROOT/'tools/realweb21_adapter_audit.py'),REMOTE+'/tools/realweb21_adapter_audit.py')
        print(remote(c,f'cd {REMOTE} && {PY} -B -m tools.realweb21_adapter_audit',60))
        extra=''
        if (OUT/'strength_input_hashes.json').exists():
            remote(c,f'cd {REMOTE} && test -f final.exit_code && test "$(cat final.exit_code)" = 0')
            extra='run21-final final.log final.exit_code'
        sha=remote(c,f'cd {REMOTE} && test -f exit_code && tar czf delivery.tar.gz exit_code training.log run21 experiment21 tools src {extra} && sha256sum delivery.tar.gz',180).split()[0]
        target=OUT/'delivery.tar.gz'
        with c.open_sftp() as s,s.open(REMOTE+'/delivery.tar.gz','rb') as src,target.open('xb') as dst:
            src.prefetch(max_concurrent_requests=8)
            for chunk in iter(lambda:src.read(1024*1024),b''):dst.write(chunk)
        if digest(target)!=sha:raise ValueError('Delivery hash mismatch')
        dest=OUT/'downloaded';dest.mkdir(exist_ok=False)
        with tarfile.open(target) as tar:
            for member in tar.getmembers():
                p=PurePosixPath(member.name)
                if p.is_absolute() or '..' in p.parts or member.issym() or member.islnk():
                    raise ValueError('Unsafe archive path')
            tar.extractall(dest,filter='data')
        write(OUT/'delivery_receipt.json',dict(verified=True,sha256=sha,bytes=target.stat().st_size))
        print('DELIVERY_HASH_VERIFIED')
    finally:c.close()


if __name__=='__main__':
    import sys
    dict(deploy=deploy,launch=launch,status=status,collect=collect,strengthen=strengthen)[sys.argv[1]]()
