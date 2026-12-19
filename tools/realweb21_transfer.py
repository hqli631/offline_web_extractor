"""Resume the already-created delivery archive, with bounded parallel SFTP reads."""
import json
import tarfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import PurePosixPath
from tools.realweb20_ssh import connect
from tools.realweb21_prepare import OUT, write
from tools.realweb21_remote import remote, REMOTE
from tools.realweb9_delivery_audit import digest


def main():
    c=connect()
    try:
        remote(c,f'cd {REMOTE} && test "$(cat exit_code)" = 0 && test "$(cat final.exit_code)" = 0')
        sha=remote(c,f'cd {REMOTE} && sha256sum delivery.tar.gz').split()[0]
        with c.open_sftp() as s:
            size=s.stat(REMOTE+'/delivery.tar.gz').st_size
    finally:
        c.close()
    target=OUT/'delivery.tar.gz'
    progress=OUT/'transfer_ranges.json'
    if progress.exists():
        plan=json.loads(progress.read_bytes())
        if plan['sha256']!=sha or plan['bytes']!=size:
            raise ValueError('Remote archive changed')
    else:
        prefix=target.stat().st_size if target.exists() else 0
        if prefix>size:
            raise ValueError('Partial archive larger than source')
        width=max(1,(size-prefix+3)//4)
        plan=dict(sha256=sha,bytes=size,preserved_prefix=prefix,
            ranges=[dict(start=a,end=min(a+width,size),done=False) for a in range(prefix,size,width)])
        with target.open('r+b' if target.exists() else 'w+b') as f:
            f.truncate(size)
        write(progress,plan)

    def fetch(index):
        item=plan['ranges'][index]
        chunks=[(a,min(262144,item['end']-a)) for a in range(item['start'],item['end'],262144)]
        c=connect()
        try:
            from paramiko import SFTPClient
            with SFTPClient.from_transport(c.get_transport(),window_size=16*1024*1024) as s:
                with s.open(REMOTE+'/delivery.tar.gz','rb') as src,target.open('r+b') as dst:
                    dst.seek(item['start'])
                    for expected,block in zip(chunks,src.readv(chunks,max_concurrent_prefetch_requests=32)):
                        if len(block)!=expected[1]:
                            raise ValueError('Short SFTP block')
                        dst.write(block)
        finally:
            c.close()
        return index

    with ThreadPoolExecutor(max_workers=4) as pool:
        jobs=[pool.submit(fetch,i) for i,x in enumerate(plan['ranges']) if not x['done']]
        for job in as_completed(jobs):
            index=job.result();plan['ranges'][index]['done']=True;write(progress,plan)
            print(json.dumps(dict(completed_ranges=sum(x['done'] for x in plan['ranges']),
                total_ranges=len(plan['ranges']))),flush=True)
    if digest(target)!=sha:
        raise ValueError('Resumed archive hash mismatch')
    dest=OUT/'downloaded';dest.mkdir(exist_ok=False)
    with tarfile.open(target) as tar:
        for member in tar.getmembers():
            p=PurePosixPath(member.name)
            if p.is_absolute() or '..' in p.parts or member.issym() or member.islnk():
                raise ValueError('Unsafe delivery path')
        tar.extractall(dest,filter='data')
    write(OUT/'delivery_receipt.json',dict(verified=True,sha256=sha,bytes=size,
        method='resumed pinned SFTP;4 disjoint ranges;original archive unchanged'))
    print('DELIVERY_HASH_VERIFIED',flush=True)


if __name__=='__main__':
    main()
