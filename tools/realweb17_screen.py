"""CPU feasibility screen; no Actor states or training labels are manufactured."""
import json
from collections import Counter
from hashlib import sha256

from tools import realweb8_protocol as v8
from tools.realweb4_env import rulekey
from tools.realweb16_rsi import TASKS, ROOT, read
from tools.realweb17_candidates import OUT, raw_page, write_once
from tools.realweb17_labels import SourceOracle, calibrate, validate_roles


def screen():
    path = OUT / 'supervision_screen.json'
    if path.exists():
        raise ValueError('Screen already frozen')
    tasks = [t for t in read(TASKS) if t['split'] == 'train']
    roles = validate_roles(tasks)
    v8.configure(ROOT)
    records = []
    for task in tasks:
        if task['id'] not in roles:
            continue
        split = roles[task['id']]
        # Necessary condition only: legal terminal candidate must pass the representative gate.
        rules = [r for r in task['candidates'] if v8.quality(task, r, list(split['representative']))['success']]
        raw_cache, oracle_cache, checks = {}, {}, {}
        def inspect(i, r):
            if i not in (*split['proposal'], *split['calibration']):
                raise ValueError('Unexpected screen page role')
            key = i, rulekey(r)
            if key not in checks:
                if i not in raw_cache:
                    raw_cache[i] = raw_page(task['pages'][i])
                    oracle_cache[i] = SourceOracle(raw_cache[i])
                output, _, status = v8.env.execute(raw_cache[i], r)
                checks[key] = oracle_cache[i].compare(output if status == 'ok' else None, task['pages'][i]['silver'])
            return checks[key]
        rubric = calibrate(split, rules, inspect)
        record = dict(task_id=task['id'], representative_qualified=len(rules),
                      role_hashes={k: [task['pages'][i]['sha256'] for i in ids] for k, ids in split.items()},
                      rubric=rubric, conflicts=sum(bool(x['conflicts']) for x in checks.values()),
                      checks=len(checks))
        records.append(record)
        print(json.dumps(dict(task=task['id'], rules=len(rules), accepted=list(rubric['accepted'])), ensure_ascii=True), flush=True)
    counts = Counter(k for r in records for k in r['rubric']['accepted'])
    result = dict(scope='historical screening only, uses no verification pages or Actor labels; not independent generalization',
                  tasks_sha256=sha256(TASKS.read_bytes()).hexdigest(), clusters=len(records),
                  candidate_clusters=sum(r['representative_qualified'] > 0 for r in records),
                  calibrated_clusters=sum(bool(r['rubric']['accepted']) for r in records),
                  calibrated_kinds=dict(counts), records=records, api_calls=0, optimizer_updates=0)
    write_once(path, result)
    print(json.dumps({k:v for k,v in result.items() if k != 'records'}), flush=True)


if __name__ == '__main__':
    screen()
