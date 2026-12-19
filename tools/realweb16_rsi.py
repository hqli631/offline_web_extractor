"""Shared OPD experiment: replay real visits before permitting an Actor update."""
import argparse
import json
from collections import Counter, defaultdict
from copy import deepcopy
from hashlib import sha256
from pathlib import Path

from tools import realweb10_protocol as protocol, realweb11_plan as planner
from tools import realweb8_protocol as v8
from tools.realweb4_env import action, dump, rulekey
from tools.realweb5_common import digest
from tools.realweb12_repair_policy import branch_for
from tools.realweb16_evidence import KINDS, PageEvidence

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'outputs/realweb_training.v16'
TASKS = ROOT / 'outputs/realweb_training.v11/tasks.json'
VISITS = ROOT / 'outputs/realweb_training.v12.run/downloaded/run12/student-training-episodes.jsonl'
MIN_ROWS, MIN_CLUSTERS, MIN_BENEFIT = 40, 8, 2


def read(path):
    return json.loads(path.read_bytes())


def stable_order(values, key):
    return sorted(values, key=lambda item: digest(['v16', key(item)]))


def prepare_task(task):
    """Keep representative feedback identical; split other pages before reading outcomes."""
    reps = task['reference_indices']
    remainder = stable_order([i for i in range(len(task['pages'])) if i not in reps],
                             lambda i: task['pages'][i]['sha256'])
    if len(remainder) < 10:
        return None
    calibration, discovery = remainder[:4], remainder[4:8]
    update = [i for i in range(len(task['pages'])) if i not in calibration]
    source = dict(task, pages=[task['pages'][i] for i in update],
                  reference_indices=[update.index(i) for i in reps])
    source.pop('quality8', None)
    source.pop('_cache8', None)
    return source, calibration, discovery, [i for i in update if i not in discovery]


def replay_visit(w, task, logged):
    episode = w.Episode(task)
    visits = []
    for item in logged['trace']:
        if episode.done or item['state'] != episode.state:
            raise ValueError('state drift')
        opts = w.menu(episode.state)
        if item['action'] not in opts:
            raise ValueError('logged action is not legal')
        if branch_for(episode.state, opts) == 'repair':
            visits.append((deepcopy(episode), item['action']))
        episode.step(item['action'], item['output_tokens'])
        if item['error'] != episode.trace[-1]['error']:
            raise ValueError('execution drift')
    if not episode.done:
        raise ValueError('incomplete replay')
    result = episode.result()
    if (any(result[k] != logged[k] for k in ('rule', 'published', 'search_steps', 'success')) or
            abs(result['quality']['score100'] - logged['quality']['score100']) > 1e-8):
        raise ValueError('terminal drift')
    return visits


def candidate_routes(w, episode):
    """Execute bounded counterfactual continuations, including a real longer first try."""
    candidates = stable_order(episode.task['candidates'], rulekey)
    opts = w.menu(episode.state)
    direct = [r for rule in candidates if (r := planner.continuation(episode, rule))]
    good = [r for r in direct if r['result']['success']]
    if not good:
        return []
    routes = [(p['rows'][0]['targets'][0], p['result']) for p in good]
    for first in opts:
        if first['action'] != 'revise_rule' or first in [a for a, _ in routes]:
            continue
        probe = deepcopy(episode)
        for move in (first, action('run_rule', tool='execute_reference'), action('inspect_feedback')):
            if probe.done or move not in w.menu(probe.state):
                break
            probe.step(move)
            if probe.trace[-1]['error']:
                break
        else:
            if not probe.done and not probe.state['feedback']['passed']:
                for target in {rulekey(p['result']['rule']): p['result']['rule'] for p in good}.values():
                    following = planner.continuation(probe, target)
                    if following and following['result']['success']:
                        routes.append((first, following['result']))
    return [dict(first=a, rule=r['rule'], steps=r['search_steps'], score=r['quality']['score100'],
                 severe=r['quality']['severe_rate'], suffix=[x['action'] for x in r['trace'][len(episode.trace):]])
            for a, r in routes if r['quality_observed'] and not r['invalid_actions']]


class Inspector:
    def __init__(self, task):
        self.task, self.pages, self.cache = task, {}, {}

    def inspect(self, i, rule):
        k = i, rulekey(rule)
        if k not in self.cache:
            page = self.task['pages'][i]
            if i not in self.pages:
                raw = Path(page['local_path']).read_bytes()
                if sha256(raw).hexdigest() != page['sha256']:
                    raise ValueError('HTML hash mismatch')
                self.pages[i] = raw, PageEvidence(raw)
            raw, evidence = self.pages[i]
            output, _, status = v8.env.execute(raw, rule)
            self.cache[k] = evidence.inspect(rule, output if status == 'ok' else None, page['silver'])
        return self.cache[k]


def make_rubric(cluster, discovery, calibration, inspect, routes):
    """A positive and a contrast must be on separate untouched calibration pages."""
    rules = {rulekey(r['rule']): r['rule'] for r in routes}
    proposal, accepted = {}, {}
    for kind in KINDS:
        positives = defaultdict(list)
        for i in discovery:
            for r in rules.values():
                x = inspect(i, r)
                if not x['conflicts']:
                    positives[i].extend(x['defects'].get(kind, []))
        positives = {i: v for i, v in positives.items() if v}
        if not positives:
            continue
        proposal[kind] = positives
        hits, controls = {}, set()
        for i in calibration:
            for r in rules.values():
                x = inspect(i, r)
                if x['conflicts'] or kind not in x['applicable']:
                    continue
                if x['defects'].get(kind):
                    hits[i] = x['defects'][kind]
                else:
                    controls.add(i)
        if any(h != c for h in hits for c in controls):
            accepted[kind] = dict(positive=hits, control=sorted(controls))
    return dict(cluster=cluster, proposed=proposal, accepted=accepted)


def pick(routes, predicate=lambda route: True):
    pool = [r for r in routes if predicate(r)]
    if not pool:
        return None
    severity = min(r['severe'] for r in pool)
    pool = [r for r in pool if r['severe'] <= severity + 1e-12]
    best = max(r['score'] for r in pool)
    pool = [r for r in pool if r['score'] >= best - .25 - 1e-12]
    steps = min(r['steps'] for r in pool)
    targets = [r for r in pool if r['steps'] == steps]
    actions = {digest(r['first']): r['first'] for r in targets}
    negatives = {digest(r['first']): r['first'] for r in pool if r['steps'] > steps
                 and digest(r['first']) not in actions}
    return dict(targets=list(actions.values()), negatives=list(negatives.values()),
                selected=min(targets, key=lambda r: (-r['score'], digest(r))))


def adjudicate(task, group, previous=None, already_seen=()):
    split = prepare_task(task)
    if split is None:
        return None
    train, cal, discovery, check = split
    inspect = Inspector(task).inspect
    records, unique = [], set()
    for state, observed in group:
        ident = digest([task['id'], state.state])
        if ident in unique or ident in already_seen:
            continue
        unique.add(ident)
        state.task = train
        routes = candidate_routes(protocol.prior.legacy.worker, state)
        records.append(dict(id=ident, state=state.state, observed_action=observed, routes=routes))
    all_routes = [r for row in records for r in row['routes']]
    rubric = make_rubric(task['id'], discovery, cal, inspect, all_routes)
    prior = (previous or {}).get('active', [])
    rubric['active'] = sorted(set(prior) | set(rubric['accepted']))
    changed_rule = set(rubric['active']) - set(prior)
    rubric['new'] = sorted(changed_rule)
    def checks(route, indices):
        xs = [inspect(i, route['rule']) for i in indices]
        return dict(defects={k: [loc for x in xs for loc in x['defects'].get(k, [])] for k in KINDS},
                    conflict=any(x['conflicts'] for x in xs),
                    unknown=[k for k in KINDS if not any(k in x['applicable'] for x in xs)])
    for record in records:
        clean = []
        for r in record['routes']:
            r['source_check'] = checks(r, discovery + check)
            if not r['source_check']['conflict']:
                clean.append(r)
        r0 = pick(clean)
        parent = pick(clean, lambda r: not any(r['source_check']['defects'][k] for k in prior))
        r1 = pick(clean, lambda r: not any(r['source_check']['defects'][k] for k in rubric['active']))
        record.update(A=r0, B=r1, parent=parent, benefit=False)
        if r0 and r1 and parent and r1['targets'] != parent['targets']:
            old, new = (checks(x['selected'], check) for x in (parent, r1))
            record['benefit'] = (not new['conflict'] and not old['conflict'] and
                any(old['defects'][k] and not new['defects'][k] and k not in new['unknown'] for k in changed_rule)
                and all(len(new['defects'][k]) <= len(old['defects'][k]) for k in KINDS))
    return dict(cluster=task['id'], site=task['site_id'], rubric=rubric,
                discovery=[task['pages'][i]['sha256'] for i in discovery],
                calibration=[task['pages'][i]['sha256'] for i in cal], states=records)


def run_replay(tasks, episodes, w, previous=None, already_seen=()):
    train = {t['id']: t for t in tasks if t['split'] == 'train'}
    groups, quarantine = defaultdict(list), []
    for epi in episodes:
        t = train.get(epi['task_id'])
        if t is None or epi.get('exploration'):
            raise ValueError('Nontraining or forced trajectory in natural-rollout input')
        try:
            groups[t['id']].extend(replay_visit(w, t, epi))
        except ValueError as exc:
            quarantine.append(dict(cluster=t['id'], reason=str(exc)))
    clusters, rows, counts, benefit = [], [], Counter(), set()
    for k in sorted(groups):
        item = adjudicate(train[k], groups[k], (previous or {}).get(k), already_seen)
        if item is None:
            continue
        clusters.append(item)
        for row in item['states']:
            counts['repair_states'] += 1
            if not row['routes']:
                counts['no_qualified_route'] += 1
            if row['routes'] and not row['A']:
                counts['reference_conflict_or_no_usable_route'] += 1
            if row['A'] and not row['B']:
                counts['all_routes_filtered'] += 1
            if row['A'] and row['B']:
                if row['A']['targets'] != row['B']['targets']:
                    counts['changed_label'] += 1
                if row['benefit']:
                    benefit.add(k)
                    counts['verified_beneficial_changes'] += 1
                rows.append(dict(id=row['id'], task_id=k, state=row['state'], rubric=digest(item['rubric']),
                                 **{arm: {j: row[arm][j] for j in ('targets', 'negatives')} for arm in ('A','B')}))
    represented = len({r['task_id'] for r in rows})
    gate = len(benefit) >= MIN_BENEFIT and len(rows) >= MIN_ROWS and represented >= MIN_CLUSTERS
    return dict(status='READY_TO_TRAIN' if gate else 'OFFLINE_GATE_NOT_PASSED',
                counts=dict(counts), logged_episodes=len(episodes), quarantine=quarantine,
                shared_rows=len(rows), shared_clusters=represented, benefit_clusters=sorted(benefit),
                minimums=dict(rows=MIN_ROWS, clusters=MIN_CLUSTERS, benefit_clusters=MIN_BENEFIT),
                clusters=clusters, rows=rows)


def replay(out):
    path = out / 'replay.json'
    if path.exists():
        raise ValueError('Refusing to overwrite frozen replay')
    w = protocol.configure(ROOT)
    tasks = read(TASKS)
    episodes = [json.loads(line) for line in VISITS.read_text(encoding='utf8').splitlines() if line]
    data = run_replay(tasks, episodes, w)
    data['sha256'] = {k: sha256(p.read_bytes()).hexdigest() for k,p in
                      [('tasks', TASKS), ('visits', VISITS), ('runner', Path(__file__)),
                       ('evidence', Path(__file__).with_name('realweb16_evidence.py'))]}
    dump(path, data)
    return data


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('stage', choices=['replay', 'train', 'evaluate', 'report'])
    p.add_argument('--out', type=Path, default=OUT)
    args = p.parse_args()
    if args.stage == 'replay':
        result = replay(args.out)
    elif args.stage == 'report':
        result = read(args.out / 'replay.json')
    else:
        result = read(args.out / 'replay.json')
        if result['status'] == 'READY_TO_TRAIN':
            from tools.realweb16_execution import gated_stage
            gated_stage(args.stage, args.out, result)
    print(json.dumps({k: v for k,v in result.items() if k not in ('clusters', 'rows', 'quarantine')},
                     ensure_ascii=True, indent=2))


if __name__ == '__main__':
    main()
