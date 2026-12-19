"""Full legal-action soft targets from executable, training-only continuations."""
import math
from copy import deepcopy

from tools.realweb4_env import action, rulekey
from tools.realweb5_common import digest


def clone(episode):
    # Share immutable HTML/silver and the CPU quality cache, preserve rollback state.
    return deepcopy(episode, {id(episode.task): episode.task})


def finish(w, episode, target):
    e = clone(episode)
    while not e.done:
        s = e.state
        opts = w.menu(s)
        if s['validation'] is not None:
            good = all(s['validation'].values()) and w.quality(e.task, s['rule'])['success']
            a = action('stop_and_publish', decision='publish' if good else 'reject')
        elif s['execution'] is None:
            a = action('run_rule', tool='execute_reference')
        elif s['feedback'] is None:
            a = action('inspect_feedback')
        elif s['feedback']['passed']:
            a = action('run_rule', tool='registry_validation')
        else:
            revise = action('revise_rule', rule=target)
            edits = [x for x in opts if x['action'] == 'remove_exclusion']
            if revise in opts:
                a = revise
            elif edits and s['rule']['container_xpath'] == target['container_xpath']:
                a = edits[0]
            else:
                a = action('stop_and_publish', decision='reject')
        if a not in opts:
            a = action('stop_and_publish', decision='reject')
        if a not in opts:
            return None
        e.step(a)
        if e.trace[-1]['error']:
            return None
    return e


def summary(e, start):
    r = e.result()
    q = r['quality']
    return dict(steps=len(e.trace)-start, quality=q['score100'], coverage=q['coverage_rate'],
        severe=q['severe_rate'], success=r['success'], published=r['published'],
        unsafe=r['unsafe_publication'], invalid=r['invalid_actions'], observed=r['quality_observed'])


def rank_route(r):
    # Quality and safety precede efficiency, including for safe rejection routes.
    return (not r['unsafe'] and not r['invalid'] and r['observed'], r['success'],
            -r['severe'], r['quality'], r['coverage'], -r['steps'])


def probabilities(summaries, tolerance=.25, temperature=.7):
    valid = [i for i, r in enumerate(summaries) if r is not None and r['observed']
             and not r['unsafe'] and not r['invalid']]
    if not valid:
        return None
    publishable = [i for i in valid if summaries[i]['success']]
    pool = publishable or valid
    severe = min(summaries[i]['severe'] for i in pool)
    pool = [i for i in pool if summaries[i]['severe'] <= severe+1e-12]
    quality = max(summaries[i]['quality'] for i in pool)
    pool = [i for i in pool if summaries[i]['quality'] >= quality-tolerance]
    coverage = max(summaries[i]['coverage'] for i in pool)
    pool = [i for i in pool if summaries[i]['coverage'] >= coverage-.01]
    best_steps = min(summaries[i]['steps'] for i in pool)
    weights = [math.exp(-(summaries[i]['steps']-best_steps)/temperature) if i in pool else 0.
               for i in range(len(summaries))]
    total = sum(weights)
    return [v/total for v in weights]


def teach(w, episode):
    options = w.menu(episode.state)
    if len(options) < 2:
        return None, None
    start = len(episode.trace)
    targets = list(episode.task['candidates'])
    current = episode.state['rule']
    if current and all(rulekey(current) != rulekey(t) for t in targets):
        targets.append(current)
    bests, best_episodes = [], []
    for first in options:
        branch = clone(episode)
        branch.step(first)
        if branch.trace[-1]['error']:
            bests.append(None); best_episodes.append(None)
            continue
        outcomes = [branch] if branch.done else [finish(w, branch, target) for target in targets]
        outcomes = [e for e in outcomes if e is not None]
        if not outcomes:
            bests.append(None); best_episodes.append(None)
            continue
        summaries = [summary(e, start) for e in outcomes]
        eligible = [i for i,r in enumerate(summaries) if r['observed'] and not r['unsafe'] and not r['invalid']]
        good = [i for i in eligible if summaries[i]['success']]
        pool = good or eligible
        if not pool:
            bests.append(None); best_episodes.append(None)
            continue
        min_severe = min(summaries[i]['severe'] for i in pool)
        pool = [i for i in pool if summaries[i]['severe'] <= min_severe+1e-12]
        max_q = max(summaries[i]['quality'] for i in pool)
        pool = [i for i in pool if summaries[i]['quality'] >= max_q-.25]
        j = min(pool, key=lambda i:(summaries[i]['steps'], -summaries[i]['quality']))
        bests.append(summaries[j]); best_episodes.append(outcomes[j])
    probs = probabilities(bests)
    if probs is None:
        return None, None
    chosen = max(range(len(probs)), key=lambda i:probs[i])
    s = deepcopy(episode.state)
    kind = ('initial' if s['rule'] is None else 'stop' if s['validation'] is not None
            or (s['feedback'] and s['feedback']['passed']) else 'repair')
    row = dict(id=digest([episode.task['id'], s]), task_id=episode.task['id'],
        site_id=episode.task['site_id'], state=s, options=options, probabilities=probs,
        kind=kind, outcomes=bests, teacher='executed route soft distribution; existing page silver',
        target_success=bool(bests[chosen]['success']))
    return row, best_episodes[chosen]
