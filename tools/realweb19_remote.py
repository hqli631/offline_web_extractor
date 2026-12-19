"""Freeze, dispatch and collect one v19 pilot using the existing GPU host."""
import hashlib
import json
import shlex
import sys
import tarfile
from pathlib import PurePosixPath

from tools.realweb16_rsi import ROOT, TASKS, read
from tools.realweb17_candidates import OUT as V17, write_once
from tools.realweb17_labels import validate_roles
from tools.realweb18_boundary import OUT as V18
from tools.realweb4_env import rulekey
from tools.realweb9_delivery_audit import digest, secrets
from tools.realweb_remote import command
from tools.stage5_ssh import connect

OUT = ROOT / 'outputs/realweb_training.v19'
REMOTE = '/root/project3-realweb-v19'
PY = '/data/project3-stage5/venv/bin/python'
OPD = '/data/project3-realweb-v9/run9/opd/round-3/adapter'
MODULES = '''realweb4_core realweb4_env realweb4_score realweb4_worker realweb5_common
realweb5_worker realweb5_grpo realweb6_runtime realweb6_blocks realweb7_grpo
realweb8_protocol realweb10_protocol realweb11_plan realweb12_repair_policy
realweb12_runtime realweb16_evidence realweb16_rsi realweb17_candidates realweb17_labels
realweb17_replay realweb18_boundary realweb18_evidence realweb18_supervision realweb19_pilot'''.split()


def prepare():
    if OUT.exists():
        raise ValueError('New run directory required')
    ts = read(TASKS)
    train = [t for t in ts if t['split'] == 'train']
    dev = [t for t in ts if t['split'] == 'validation']
    roles = validate_roles(train)
    terminal = read(V17 / 'holdout_reservation.json')['sites']
    terminal_sites = {t['site_id'] for t in terminal}
    terminal_hashes = {p['sha256'] for t in terminal for k in ('representative', 'test') for p in t[k]}
    for t in train + dev:
        if t['site_id'] in terminal_sites or any(p['sha256'] in terminal_hashes for p in t['pages']):
            raise ValueError('Terminal reservation overlap')
    supply = {r['task_id']: r for r in read(V18 / 'supply_screen.json')['records']}
    audit = read(V18 / 'boundary_labels.json')
    receipt = read(V18 / 'boundary_supervision.json')
    if digest(V18 / 'boundary_labels.json') != receipt['label_sha256']:
        raise ValueError('Rubric freeze drift')
    active = {r['task_id']: r['active'] for r in audit['records'] if r['active']}
    menu_changes = {}
    for t in train:
        s = supply[t['id']]
        old = {rulekey(r) for r in t['candidates']}
        extra = []
        for k in s['historical_full_pass']:
            r = s['candidates'][k]
            if k.startswith('old_') or rulekey(r) in old:
                continue
            old.add(rulekey(r))
            extra.append(k)
            t['candidates'].append(r)
        if extra:
            menu_changes[t['id']] = extra
        t.pop('quality8', None)
    adapter = ROOT / 'outputs/realweb_training.v9.run/downloaded/run9/opd/round-3/adapter'
    config = dict(seed=79, rounds=8, sample_seconds=3900, gpu_seconds=10800,
                  updates=20, lr=1e-6, kl=.2, opd_path=OPD, roles=roles, active=active,
                  adapter_hashes={n: digest(adapter / n) for n in ('adapter_config.json', 'adapter_model.safetensors')},
                  changed_menus=menu_changes, v18_labels_sha256=receipt['label_sha256'],
                  sampling='all 42 training clusters; first greedy; later categorical temperature .6; no forced actions',
                  gpu_cap_scope='one pilot and any independent evaluation combined; no reallocation')
    write_once(OUT / 'config.json', config)
    write_once(OUT / 'tasks.json', train + dev)
    files = {f'tools/{m}.py': ROOT / 'tools' / (m + '.py') for m in MODULES}
    files.update({p.relative_to(ROOT).as_posix(): p for p in (ROOT / 'src/webextractor').glob('*.py')})
    files.update({f'experiment19/{n}': OUT / n for n in ('config.json', 'tasks.json')})
    needles = secrets()
    for p in files.values():
        if any(v in p.read_bytes() for v in needles):
            raise ValueError('Credential scan failed')
    write_once(OUT / 'inputs.json', {k: digest(p) for k, p in files.items()})
    files['experiment19/inputs.json'] = OUT / 'inputs.json'
    with tarfile.open(OUT / 'bundle.tar.gz', 'x:gz') as archive:
        for name, p in files.items():
            archive.add(p, arcname=name)
    print({'training_clusters': len(train), 'development_clusters': len(dev),
           'active': active, 'changed_menus': menu_changes, 'bundle_sha256': digest(OUT / 'bundle.tar.gz')})


def remote(client, script, limit=60):
    r = command(client, script, limit)
    if r['exit_code']:
        raise RuntimeError(f'Remote command failed ({r["exit_code"]}): {r["stderr"].strip()[-600:]}')
    return r['stdout'].strip()


def main():
    mode = sys.argv[1]
    if mode == 'prepare':
        prepare()
        return
    client = connect()
    try:
        if mode == 'deploy':
            remote(client, f'mkdir {REMOTE} && cd {REMOTE} && ln -s /data/project3-realweb-v4/model model && '
                           'ln -s /data/project3-realweb-v4/html html')
            p = OUT / 'bundle.tar.gz'
            with client.open_sftp() as ftp:
                ftp.put(str(p), REMOTE + '/bundle.tar.gz')
            received = remote(client, f'cd {REMOTE} && sha256sum bundle.tar.gz').split()[0]
            if received != digest(p):
                raise ValueError('Transfer checksum mismatch')
            remote(client, f'cd {REMOTE} && tar xzf bundle.tar.gz && {PY} -B -c "import tools.realweb19_pilot"')
            print('DEPLOYED_AND_IMPORTED')
        elif mode == 'launch':
            cfg = read(OUT / 'config.json')
            for n, expected in cfg['adapter_hashes'].items():
                if remote(client, f'sha256sum {OPD}/{n}').split()[0] != expected:
                    raise ValueError('Original adapter hash mismatch')
            payload = (f'cd {REMOTE} && '
                       'export HF_HUB_OFFLINE=1 TOKENIZERS_PARALLELISM=false PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True && '
                       f'timeout --signal=TERM --kill-after=10 {cfg["gpu_seconds"] - 10} '
                       f'{PY} -B -u -m tools.realweb19_pilot; code=$?; printf "%s\n" "$code" > exit_code')
            print(remote(client, f'cd {REMOTE} && mkdir started && '
                                 f'(nohup bash -c {shlex.quote(payload)} > training.log 2>&1 < /dev/null & echo $!)'))
        elif mode == 'status':
            print(remote(client, f'cd {REMOTE} && if [ -f exit_code ]; then cat exit_code; else echo RUNNING; fi; '
                                 'for f in episodes verification updates; do if [ -f run19/$f.jsonl ]; then wc -l run19/$f.jsonl; fi; done; '
                                 'tail -n 5 training.log'))
        elif mode == 'collect':
            expected = remote(client, f'cd {REMOTE} && test -f exit_code && '
                                       'tar czf delivery.tar.gz exit_code training.log run19 && sha256sum delivery.tar.gz', 180).split()[0]
            target = OUT / 'delivery.tar.gz'
            with client.open_sftp() as ftp, ftp.open(REMOTE + '/delivery.tar.gz', 'rb') as stream, target.open('xb') as local:
                stream.prefetch(max_concurrent_requests=16)
                for block in iter(lambda: stream.read(1024 * 1024), b''):
                    local.write(block)
            if digest(target) != expected:
                raise ValueError('Delivery checksum mismatch')
            with tarfile.open(target) as archive:
                if any(PurePosixPath(m.name).parts[0] not in ('run19', 'exit_code', 'training.log') for m in archive):
                    raise ValueError('Unexpected delivery path')
                archive.extractall(OUT / 'downloaded', filter='data')
            write_once(OUT / 'receipt.json', dict(sha256=expected, verified=True))
            print('VERIFIED_DOWNLOAD')
        else:
            raise ValueError('Unknown mode')
    finally:
        client.close()


if __name__ == '__main__':
    main()
