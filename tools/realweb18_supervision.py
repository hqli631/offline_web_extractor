"""Freeze a historical label diagnostic before looking at verification pages."""
from collections import Counter
from hashlib import sha256
from pathlib import Path

from tools import realweb8_protocol as v8
from tools.realweb16_rsi import ROOT, TASKS, MIN_ROWS, MIN_CLUSTERS, MIN_BENEFIT, pick, read
from tools.realweb17_candidates import OUT as V17, raw_page, write_once
from tools.realweb17_labels import validate_roles
from tools.realweb18_boundary import OUT
from tools.realweb18_evidence import BoundaryOracle, contrasts
from tools.realweb4_env import rulekey
from tools.realweb5_common import digest


def inspector(task, indices):
    caches, outputs = {}, {}

    def inspect(i, r):
        if i not in indices:
            raise ValueError('Page access outside evidence role')
        key = i, rulekey(r)
        if key not in outputs:
            page = task['pages'][i]
            if i not in caches:
                raw = raw_page(page)
                caches[i] = raw, BoundaryOracle(raw, task['site_id'])
            raw, oracle = caches[i]
            doc, n, status = v8.env.execute(raw, r)
            outputs[key] = oracle.compare(doc if status == 'ok' and n == 1 else None, page['silver'])
        return outputs[key]
    return inspect


def paired_labels(routes, active, inspect, indices):
    admitted, preferred = [], set()
    checks = {}
    for route in routes:
        r = route['rule']
        key = rulekey(r)
        if key not in checks:
            checks[key] = [inspect(i, r) for i in indices]
        evidence = checks[key]
        if any(e['conflicts'] for e in evidence):
            continue
        admitted.append(route)
        if all(any(k in e['boundary_known'] for e in evidence) for k in active) and not any(
            e['defects'].get(k) for e in evidence for k in active
        ):
            preferred.add(key)
    pools = admitted, [r for r in admitted if rulekey(r['rule']) in preferred]
    result = {}
    for arm, pool in zip(('A', 'B'), pools):
        best = pick(pool)
        if best:
            # Preserve every tied completion under a selected action, not just a
            # single canonical route. Apply the same severity and quality envelope.
            severity = min(r['severe'] for r in pool)
            score = max(r['score'] for r in pool if r['severe'] <= severity + 1e-12)
            best['tied_routes'] = [r for r in pool if r['first'] in best['targets']
                                  and r['steps'] == best['selected']['steps']
                                  and r['severe'] <= severity + 1e-12
                                  and r['score'] >= score - .25 - 1e-12]
        result[arm] = best
    return result


def verify_pair(roles, row, active, inspect):
    if not row['A'] or not row['B']:
        return 'unpaired'
    a, b = ({digest(action) for action in row[k]['targets']} for k in ('A', 'B'))
    if a == b:
        return 'unchanged'
    old = [r['rule'] for r in row['A']['tied_routes'] if digest(r['first']) in a - b]
    new = [r['rule'] for r in row['B']['tied_routes']]
    if not old or not new:
        return 'no_removed_target'
    for before in old:
        for after in new:
            improved = False
            for i in roles['verification']:
                x, y = inspect(i, before), inspect(i, after)
                if x['conflicts'] or y['conflicts']:
                    return 'reference_conflict'
                old_def, new_def = ({(k, d['path']) for k, ds in item['defects'].items() for d in ds}
                                    for item in (x, y))
                if new_def - old_def:
                    return 'new_defect'
                shared = set(active) & set(x['boundary_known']) & set(y['boundary_known'])
                improved |= any(k in shared for k, _ in old_def - new_def)
            if not improved:
                return 'unconfirmed_tied_route'
    return 'verified_benefit'


def audit():
    selected, report = OUT / 'boundary_labels.json', OUT / 'boundary_supervision.json'
    if selected.exists() or report.exists():
        raise ValueError('Frozen comparison already exists')
    src = OUT / 'supply_screen.json'
    replay = V17 / 'historical_label_selection.json'
    tasks = {t['id']: t for t in read(TASKS) if t['split'] == 'train'}
    roles = validate_roles(tasks.values())
    v8.configure(ROOT)
    supplies = {r['task_id']: r for r in read(src)['records']}
    history = {r['task_id']: r['states'] for r in read(replay)['records']}
    records = []
    for tid, task in tasks.items():
        ids = roles[tid]
        supply = supplies[tid]
        rules = {k: supply['candidates'][k] for k in supply['rep_pass']}
        discover = inspector(task, set(ids['proposal']))
        proposal = contrasts(ids['proposal'], rules, discover)
        calibrate = inspector(task, set(ids['calibration']))
        calibration = contrasts(ids['calibration'], rules, calibrate) if proposal else {}
        accepted = sorted(proposal.keys() & calibration.keys())
        active = sorted({k for k, _, _ in accepted})
        label = inspector(task, set(ids['label']))
        rows = [dict(id=r['id'], **paired_labels(r['routes'], active, label, ids['label']))
                for r in history.get(tid, [])]
        records.append(dict(task_id=tid, active=active, proposed_pairs=len(proposal),
                            pairs=[dict(kind=k, old=a, new=b, proposal=proposal[(k,a,b)],
                                        calibration=calibration[(k,a,b)]) for k,a,b in accepted], rows=rows))
    files = [src, replay, TASKS, Path(__file__), Path(__file__).with_name('realweb18_evidence.py')]
    write_once(selected, dict(scope='historical natural states; unchanged original menu; no training',
                              inputs={p.name: sha256(p.read_bytes()).hexdigest() for p in files}, records=records))
    counts, common, benefits, outcomes = Counter(), set(), set(), []
    for case in read(selected)['records']:
        tid = case['task_id']
        ins = inspector(tasks[tid], set(roles[tid]['verification']))
        for r in case['rows']:
            status = verify_pair(roles[tid], r, case['active'], ins)
            if r['A'] and r['B']:
                common.add(tid)
                counts['shared'] += 1
            counts[status] += 1
            if status not in ('unchanged', 'unpaired'):
                outcomes.append(dict(task_id=tid, state_id=r['id'], status=status))
            if status == 'verified_benefit':
                benefits.add(tid)
    result = dict(status='HISTORICAL_DIAGNOSTIC_ONLY', label_sha256=sha256(selected.read_bytes()).hexdigest(),
                  counts=dict(counts), calibrated=[r['task_id'] for r in records if r['active']],
                  common_clusters=len(common), verified_beneficial_clusters=sorted(benefits), changes=outcomes,
                  minimums=dict(states=MIN_ROWS, clusters=MIN_CLUSTERS, benefit_clusters=MIN_BENEFIT),
                  api_calls=0, optimizer_updates=0, gpu_seconds=0)
    write_once(report, result)
    print(result, flush=True)


if __name__ == '__main__':
    audit()
