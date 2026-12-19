"""Isolated deployment and checked collection for per-cluster experiment."""
import sys,json,tarfile,hashlib,shlex
from pathlib import Path
from tools.stage5_ssh import connect
from tools.realweb_remote import command
from tools.realweb9_delivery_audit import secrets,digest
ROOT=Path(__file__).resolve().parents[1];OUT=ROOT/'outputs/realweb_training.v15';REMOTE='/root/project3-realweb-v15';PY='/data/project3-stage5/venv/bin/python'
def main():
    mode=sys.argv[1];c=connect()
    try:
        if mode=='deploy':
            files=list((ROOT/'tools').glob('*.py'))+list((ROOT/'src/webextractor').glob('*.py'));needles=secrets()
            if any(v in f.read_bytes() for f in files for v in needles):raise ValueError('Secret in source')
            hashes={f.relative_to(ROOT).as_posix():digest(f) for f in files};(OUT/'source_freeze.json').write_text(json.dumps(hashes,indent=2),encoding='utf8')
            names=('config.json','tasks.json','partitions.json','data_audit.json','historical.json');inputs={n:digest(OUT/n) for n in names};(OUT/'input_hashes.json').write_text(json.dumps(inputs,indent=2),encoding='utf8')
            with tarfile.open(OUT/'bundle.tar.gz','w:gz') as tar:
                for f in files:tar.add(f,arcname=f.relative_to(ROOT).as_posix())
                for n in names+('input_hashes.json',):tar.add(OUT/n,arcname='experiment15/'+n)
            r=command(c,'test ! -e '+REMOTE+' && mkdir '+REMOTE+' && ln -s /data/project3-realweb-v4/model '+REMOTE+'/model && ln -s /data/project3-realweb-v4/html '+REMOTE+'/html')
            if r['exit_code']:raise ValueError('Directory already exists')
            with c.open_sftp() as s:s.put(str(OUT/'bundle.tar.gz'),REMOTE+'/bundle.tar.gz')
            print(command(c,'cd '+REMOTE+' && tar xzf bundle.tar.gz && mkdir run15 && df -h .'))
        elif mode=='launch':
            script='cd '+REMOTE+' && export HF_HUB_OFFLINE=1 TOKENIZERS_PARALLELISM=false PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True && timeout 21700 '+PY+' -u -m tools.realweb15_runtime'
            print(command(c,'cd '+REMOTE+' && test ! -e started && touch started && (nohup bash -c '+shlex.quote(script)+' > training.log 2>&1 < /dev/null & echo $!)'))
        elif mode=='status':
            print(command(c,'nvidia-smi --query-gpu=memory.used,utilization.gpu --format=csv,noheader; tail -n 4 '+REMOTE+'/training.log; find '+REMOTE+'/run15 -name complete.json | wc -l',30))
            with c.open_sftp() as s:
                for n in ('start.json','update_smoke.json','progress.json','results.json'):
                    try:raw=s.open(REMOTE+'/run15/'+n).read();(OUT/('remote-'+n)).write_bytes(raw);print(n,json.loads(raw) if n!='results.json' else 'saved')
                    except FileNotFoundError:pass
        elif mode=='collect':
            r=command(c,'cd '+REMOTE+' && tar --exclude="*.safetensors" -czf delivery15.tar.gz run15 experiment15 training.log verification.log tools/*.py src/webextractor/*.py && sha256sum delivery15.tar.gz',180)
            if r['exit_code']:raise ValueError('Archive failed')
            expected=r['stdout'].split()[0]
            with c.open_sftp() as s:size=s.stat(REMOTE+'/delivery15.tar.gz').st_size
            _,stream,errors=c.exec_command('cat -- '+shlex.quote(REMOTE+'/delivery15.tar.gz'),timeout=60)
            with (OUT/'delivery15.tar.gz').open('wb') as dest:
                for b in iter(lambda:stream.read(1024*1024),b''):dest.write(b)
            if stream.channel.recv_exit_status():raise ValueError('Metadata stream failed')
            assert digest(OUT/'delivery15.tar.gz')==expected
            with tarfile.open(OUT/'delivery15.tar.gz') as tar:tar.extractall(OUT/'downloaded',filter='data')
            (OUT/'download_receipt.json').write_text(json.dumps(dict(verified=True,sha256=expected,bytes=size),indent=2),encoding='utf8');print('VERIFIED_DOWNLOAD',size)
    finally:c.close()
if __name__=='__main__':main()
