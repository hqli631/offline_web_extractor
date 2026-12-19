"""Observe and collect the v20 recovery without modifying historical runs."""
import datetime
import hashlib
import json
import tarfile
from pathlib import Path, PurePosixPath

from tools.realweb20_prepare import OUT, ROOT, read
from tools.realweb20_ssh import connect
from tools.realweb_remote import command

REMOTE = '/root/project3-realweb-v20'


def snapshot():
    client = connect()
    try:
        result = command(client,
            f'cd {REMOTE} && '
            'if [ -f recovery.exit_code ]; then echo TERMINAL; cat recovery.exit_code; else echo NO_EXIT_RECEIPT; fi; '
            "ps -eo pid,ppid,etime,pcpu,args | grep '[p]ython -B -u -m tools.realweb20_recovery'; "
            'nvidia-smi --query-gpu=memory.used,utilization.gpu --format=csv,noheader; '
            'for f in loss.jsonl development-step-5.jsonl checks.json result.json; do '
            'if [ -f run20-recovery-1/$f ]; then wc -l run20-recovery-1/$f; fi; done; '
            'tail -n 2 run20-recovery-1/loss.jsonl 2>/dev/null; '
            'tail -c 2200 recovery.training.log', 30)
        record = dict(timestamp=datetime.datetime.now(datetime.timezone.utc).isoformat(), **result)
        with (OUT/'monitor.jsonl').open('a', encoding='utf-8') as stream:
            stream.write(json.dumps(record)+'\n')
        print(json.dumps(record))
    finally:
        client.close()


def collect():
    client = connect()
    target = OUT/'recovery_delivery.tar.gz'
    try:
        result = command(client,
            f'cd {REMOTE} && test -f recovery.exit_code && test -f reload.exit_code && test ! -e recovery_delivery.tar.gz && '
            'tar czf recovery_delivery.tar.gz exit_code training.log run20 recovery.exit_code '
            'recovery.training.log reload.log reload.exit_code run20-recovery-1 experiment20 tools tests && sha256sum recovery_delivery.tar.gz', 180)
        if result['exit_code']:
            raise RuntimeError(result)
        expected = result['stdout'].split()[0]
        with client.open_sftp() as sftp, sftp.open(REMOTE+'/recovery_delivery.tar.gz', 'rb') as source, target.open('xb') as dest:
            source.prefetch(max_concurrent_requests=8)
            for block in iter(lambda: source.read(1024*1024), b''):
                dest.write(block)
        actual = hashlib.sha256(target.read_bytes()).hexdigest()
        if expected != actual:
            raise ValueError('Download hash mismatch')
        destination = OUT/'recovery_downloaded'
        destination.mkdir(exist_ok=False)
        with tarfile.open(target, 'r:gz') as archive:
            for member in archive.getmembers():
                path = PurePosixPath(member.name)
                if (path.is_absolute() or '..' in path.parts or member.issym() or member.islnk()
                        or not (member.isfile() or member.isdir())):
                    raise ValueError('Unsafe archive path or member')
            archive.extractall(destination, filter='data')
        receipt = dict(verified=True, sha256=actual, bytes=target.stat().st_size)
        with (OUT/'recovery_delivery_receipt.json').open('x', encoding='utf-8') as stream:
            json.dump(receipt, stream, indent=2)
        print(json.dumps(receipt))
    finally:
        client.close()


if __name__ == '__main__':
    import sys
    {'snapshot': snapshot, 'collect': collect}[sys.argv[1]]()
