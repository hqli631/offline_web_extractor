"""Recompute historical natural repair routes with isolated label and verification pages."""
import json
from collections import Counter, defaultdict
from hashlib import sha256
from pathlib import Path

from tools import realweb10_protocol as protocol
from tools import realweb8_protocol as v8
from tools.realweb4_env import rulekey
from tools.realweb5_common import digest
from tools.realweb16_rsi import (MIN_BENEFIT, MIN_CLUSTERS, MIN_ROWS, ROOT, TASKS, VISITS,
                                 candidate_routes, read, replay_visit)
from tools.realweb17_candidates import OUT, raw_page, write_once
from tools.realweb17_labels import SourceOracle, assign, calibrate, validate_roles, verify_change


def label_task(task, roles):
    indices = (*roles['representative'], *roles['label'])
    result = {k: v for k, v in task.items() if k not in ('pages', 'quality8', 'quality_precomputed', '_cache8')}
    result.update(pages=[task['pages'][i] for i in indices],
                  reference_indices=list(range(len(roles['representative']))))
    return result


def inspector(task, allowed):
    cache, oracles, raws = {}, {}, {}

    def inspect(i, rule):
        if i not in allowed:
            raise ValueError('Evidence page accessed outside its assigned role')
        key = i, rulekey(rule)
        if key not in cache:
            page = task['pages'][i]
            if i not in raws:
                raws[i] = raw_page(page)
                oracles[i] = SourceOracle(raws[i])
            output, _, status = v8.env.execute(raws[i], rule)
            cache[key] = oracles[i].compare(output if status == 'ok' else None, page['silver'])
        return cache[key]

    return inspect


def qualify_task(task, roles, w, visits):
    train = label_task(task, roles)
    n_reps = len(roles['representative'])
    # Keep Actor feedback byte-for-byte equivalent to the original environment.
    # Terminal label qualification uses label pages only, not the representatives.
    train['quality8'] = [dict(row, indices=list(range(n_reps))) for row in task['quality8']
                         if row['indices'] == list(roles['representative'])]
    cache = {}
    rows, seen = [], set()
    for episode, observed in visits:
        ident = digest([task['id'], episode.state])
        if ident in seen:
            continue
        seen.add(ident)
        episode.task = train
        routes = candidate_routes(w, episode)
        qualified = []
        for route in routes:
            key = rulekey(route['rule'])
            if key not in cache:
                q = v8.quality(train, route['rule'], list(range(n_reps, len(train['pages']))))
                cache[key] = q
            q = cache[key]
            if q['success']:
                qualified.append(dict(route, score=q['score100'], severe=q['severe_rate']))
        rows.append(dict(id=ident, state=episode.state, observed_action=observed,
                         routes=qualified))
    rules = {rulekey(r['rule']): r['rule'] for row in rows for r in row['routes']}
    rubric = calibrate(roles, list(rules.values()), inspector(task, {*roles['proposal'], *roles['calibration']}))
    active = tuple(sorted(rubric['accepted']))
    label = inspector(task, set(roles['label']))
    for row in rows:
        row.update(assign(roles, row['routes'], active, label))
    return dict(task_id=task['id'], rubric=rubric, states=rows,
                role_hashes={k: [task['pages'][i]['sha256'] for i in ids] for k, ids in roles.items()})


def replay():
    frozen = OUT / 'historical_label_selection.json'
    path = OUT / 'historical_replay.json'
    if frozen.exists() or path.exists():
        raise ValueError('Replay artifacts already exist')
    tasks = {t['id']: t for t in read(TASKS) if t['split'] == 'train'}
    roles = validate_roles(tasks.values())
    w = protocol.configure(ROOT)
    groups, quarantine = defaultdict(list), []
    episodes = [json.loads(line) for line in VISITS.read_text(encoding='utf8').splitlines() if line]
    for j, logged in enumerate(episodes):
        ident = logged['task_id']
        if ident not in tasks or logged.get('exploration'):
            raise ValueError('Expected original training trajectories only')
        try:
            groups[ident].extend(replay_visit(w, tasks[ident], logged))
        except ValueError as exc:
            quarantine.append(dict(episode=j, task_id=ident, reason=str(exc)))
    records = []
    for ident in sorted(groups.keys() & roles.keys()):
        record = qualify_task(tasks[ident], roles[ident], w, groups[ident])
        records.append(record)
        print(json.dumps(dict(task=ident, states=len(record['states']),
                             common=sum(bool(r['A'] and r['B']) for r in record['states']),
                             accepted=list(record['rubric']['accepted']))), flush=True)
    inputs = {'tasks': TASKS, 'visits': VISITS, 'runner': Path(__file__),
              'labeler': Path(__file__).with_name('realweb17_labels.py')}
    write_once(frozen, dict(scope='original menu and historical trajectories, diagnostic only',
                            sha256={k: sha256(p.read_bytes()).hexdigest() for k, p in inputs.items()},
                            records=records))
    # Verification cannot remove or relabel individual rows. Only the run gate can change.
    counts, verified, common, outcomes = Counter(), set(), set(), []
    for c in read(frozen)['records']:
        tid = c['task_id']
        inspect = inspector(tasks[tid], set(roles[tid]['verification']))
        for row in c['states']:
            counts['repair_states'] += 1
            counts['no_route'] += not row['routes']
            if not row['A'] or not row['B']:
                continue
            counts['shared_states'] += 1
            common.add(tid)
            if {digest(a) for a in row['A']['targets']} == {digest(a) for a in row['B']['targets']}:
                continue
            counts['changed_states'] += 1
            outcome = verify_change(roles[tid], row, c['rubric']['accepted'], inspect)
            outcomes.append(dict(task_id=tid, state_id=row['id'], **outcome))
            if outcome['status'] == 'verified_benefit':
                verified.add(tid)
    gate = (counts['shared_states'] >= MIN_ROWS and len(common) >= MIN_CLUSTERS and
            len(verified) >= MIN_BENEFIT and all(o['status'] == 'verified_benefit' for o in outcomes))
    result = dict(status='HISTORICAL_GATE_SIGNAL' if gate else 'OFFLINE_GATE_NOT_PASSED',
                  selection_sha256=sha256(frozen.read_bytes()).hexdigest(), logged=len(episodes),
                  reproduced=len(episodes) - len(quarantine), quarantine=quarantine,
                  counts={k: counts[k] for k in ('repair_states', 'no_route', 'shared_states', 'changed_states')},
                  shared_clusters=len(common), verified_clusters=sorted(verified), verification=outcomes,
                  minimums=dict(shared_states=MIN_ROWS, shared_clusters=MIN_CLUSTERS,
                                verified_clusters=MIN_BENEFIT), api_calls=0, optimizer_updates=0)
    write_once(path, result)
    print(json.dumps(result), flush=True)


if __name__ == '__main__':
    replay()
