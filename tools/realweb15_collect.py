"""Collect only completed cluster directories; verified per-cluster immutable snapshots."""
import json,time,tarfile,sys,shlex
from pathlib import Path
from tools.stage5_ssh import connect
from tools.realweb_remote import command
from tools.realweb9_delivery_audit import digest
from tools.realweb15_prepare import OUT,dump
REMOTE='/root/project3-realweb-v15'
def main():
    archive=OUT/'cluster_archives';archive.mkdir(exist_ok=True);receipt=OUT/'cluster_downloads.json';done=json.loads(receipt.read_bytes()) if receipt.exists() else {};out=OUT/'downloaded';out.mkdir(exist_ok=True)
    while True:
        c=None
        try:
            c=connect()
            with c.open_sftp() as s:
                for name in s.listdir(REMOTE+'/run15'):
                    if name.endswith('.json') or name in done:continue
                    try:s.stat(REMOTE+'/run15/'+name+'/complete.json')
                    except FileNotFoundError:continue
                    r=command(c,'cd '+REMOTE+' && tar czf cluster-'+name+'.tar.gz run15/'+name+' && sha256sum cluster-'+name+'.tar.gz',180)
                    if r['exit_code']:raise ValueError('Archive failed')
                    expected=r['stdout'].split()[0];path=archive/(name+'.tar.gz')
                    size=s.stat(REMOTE+'/cluster-'+name+'.tar.gz').st_size
                    _,stream,errors=c.exec_command('cat -- '+shlex.quote(REMOTE+'/cluster-'+name+'.tar.gz'),timeout=60)
                    with path.with_suffix('.part').open('wb') as target:
                        for b in iter(lambda:stream.read(1024*1024),b''):target.write(b)
                    if stream.channel.recv_exit_status():raise ValueError('Stream failed')
                    path.with_suffix('.part').replace(path)
                    if digest(path)!=expected:raise ValueError('Transfer SHA mismatch')
                    with tarfile.open(path) as t:t.extractall(out,filter='data')
                    done[name]=dict(sha256=expected,bytes=size,verified=True);dump(receipt,done)
                    s.remove(REMOTE+'/cluster-'+name+'.tar.gz')
                    print(json.dumps(dict(downloaded=len(done),cluster=name,bytes=size)),flush=True)
                try:s.stat(REMOTE+'/run15/results.json');print('COLLECTION_COMPLETE',len(done),flush=True);return
                except FileNotFoundError:pass
        except Exception as ex:print(json.dumps(dict(collector_error_type=type(ex).__name__)),flush=True)
        finally:
            if c:c.close()
        time.sleep(20)
if __name__=='__main__':main()
