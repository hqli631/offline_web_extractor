"""Check the completed pilot against its frozen inputs and actual update logs."""
import json
from collections import Counter, defaultdict

from tools.realweb5_common import digest as state_digest
from tools.realweb9_delivery_audit import digest
from tools.realweb12_repair_policy import branch_for
from tools.realweb16_rsi import ROOT, read
from tools.realweb19_pilot import qualifies
from tools import realweb10_protocol as protocol

OUT = ROOT / 'outputs/realweb_training.v19'


def jsonlines(path):
    return [json.loads(line) for line in path.read_text(encoding='utf8').splitlines()] if path.exists() else []


def require(condition, message):
    if not condition:
        raise ValueError(message)


def audit(out=OUT):
    d = out / 'downloaded'
    receipt = read(out / 'receipt.json')
    require(receipt['verified'] and receipt['sha256'] == digest(out / 'delivery.tar.gz'), 'Delivery drift')
    code = int((d / 'exit_code').read_text(encoding='ascii').strip())
    run = d / 'run19'
    episodes = jsonlines(run / 'episodes.jsonl')
    updates = jsonlines(run / 'updates.jsonl')
    if code != 0:
        return dict(exit_code=code, completed_episodes=len(episodes), logged_updates=len(updates),
                    status='INCOMPLETE', log=str(d / 'training.log'))
    cfg, result = read(out / 'config.json'), read(run / 'result.json')
    tasks = {t['id']: t for t in read(out / 'tasks.json') if t['split'] == 'train'}
    worker = protocol.configure(ROOT)
    natural, seen_episodes = {}, set()
    for e in episodes:
        tid, rnd = e['task_id'], e['sampling_round']
        require(tid in tasks and not e['exploration'] and 0 <= rnd < cfg['rounds'], 'Not a training rollout')
        require((tid, rnd) not in seen_episodes, 'Duplicate rollout')
        seen_episodes.add((tid, rnd))
        for step in e['trace']:
            s = step['state']
            opts = worker.menu(s)
            require(s['candidates'] == tasks[tid]['candidates'] and step['action'] in opts, 'Menu drift')
            if branch_for(s, opts) == 'repair':
                natural.setdefault(state_digest([tid, s]), (tid, step['action']))
    rows = read(run / 'label_selection.json')
    by_id = {r['id']: r for r in rows}
    require(len(by_id) == len(rows) and by_id.keys() == natural.keys(), 'Repair-state inventory mismatch')
    for r in rows:
        require(natural[r['id']] == (r['task_id'], r['observed']) and
                state_digest([r['task_id'], r['state']]) == r['id'], 'Row trace mismatch')
    changes = {r['id'] for r in rows if r['A'] and r['B'] and
               {state_digest(a) for a in r['A']['targets']} != {state_digest(a) for a in r['B']['targets']}}
    outcome = jsonlines(run / 'verification.jsonl')
    require(changes == {v['id'] for v in outcome} and len(changes) == len(outcome) and
            all(v['task_id'] == by_id[v['id']]['task_id'] for v in outcome), 'Verification inventory mismatch')
    passed, counts = qualifies(rows, [(v['task_id'], v['status']) for v in outcome])
    gate = read(run / 'gate.json')
    require(gate == result['gate'] and all(gate[k] == v for k, v in counts.items()) and
            gate['passed'] == passed and gate['repair_states'] == len(rows), 'Gate receipt mismatch')
    require(result['episodes'] == len(episodes) and result['optimizer_updates'] == len(updates) and
            0 < result['worker_seconds'] <= cfg['gpu_seconds'] and result['api_calls'] == 0, 'Budget or count mismatch')
    batches = defaultdict(list)
    for u in updates:
        arm, batch = u['arm'], u['rows']
        require(arm in ('A', 'B') and u['step'] == len(batches[arm]) + 1 and 0 < len(batch) <= 4 and
                all(by_id[i]['A'] and by_id[i]['B'] for i in batch), 'Unpaired update')
        batches[arm].append(batch)
    counts_by_arm = {a: len(batches[a]) for a in ('A', 'B')}
    require(batches['A'] == batches['B'] and len(batches['A']) <= cfg['updates'], 'Unequal update budgets or order')
    require(bool(updates) == passed, 'Did not honor parameter-update gate')
    used = {i for batch in batches['A'] for i in batch}
    return dict(exit_code=code, status=result['status'], completed_episodes=len(episodes),
                per_round=dict(Counter(e['sampling_round'] for e in episodes)), gate=gate,
                updates_by_arm=counts_by_arm, changed_rows_used=len(used & changes),
                verified_benefit_clusters_used=sorted({v['task_id'] for v in outcome
                    if v['id'] in used and v['status'] == 'verified_benefit'}),
                worker_seconds=result['worker_seconds'], api_calls=0,
                development=result.get('development'))


if __name__ == '__main__':
    print(json.dumps(audit(), indent=2, ensure_ascii=True))
