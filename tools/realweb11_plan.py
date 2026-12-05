"""Executable training-only continuation teacher using existing per-page silver."""
from copy import deepcopy
from tools import realweb8_protocol as quality
from tools.realweb4_env import action,rulekey
from tools.realweb5_common import menu,digest

def continuation(episode,target):
    e=deepcopy(episode);rows=[]
    while not e.done:
        s=deepcopy(e.state);opts=menu(s);a=None
        if s['validation'] is not None:
            a=action('stop_and_publish',decision='publish' if all(s['validation'].values()) and quality.quality(e.task,s['rule'])['success'] else 'reject')
        elif s['rule']==target:
            if s['execution'] is None:a=action('run_rule',tool='execute_reference')
            elif s['feedback'] is None:a=action('inspect_feedback')
            elif s['feedback']['passed']:a=action('run_rule',tool='registry_validation')
            else:a=action('stop_and_publish',decision='reject')
        else:
            proposed=action('revise_rule',rule=target)
            if proposed in opts:a=proposed
            elif s['execution'] is None:
                edits=[x for x in opts if x['action'] in ('add_exclusion','remove_exclusion')]
                def distance(x):
                    r=deepcopy(s['rule']);xp=x['params']['xpath']
                    if x['action']=='add_exclusion':r['exclude_xpaths'].append(xp)
                    else:r['exclude_xpaths'].remove(xp)
                    return len(set(r['exclude_xpaths'])^set(target['exclude_xpaths'])) if r['container_xpath']==target['container_xpath'] else 100
                improving=[x for x in edits if distance(x)<len(set(s['rule']['exclude_xpaths'])^set(target['exclude_xpaths'])) and distance(x)<100]
                a=min(improving,key=distance) if improving else action('run_rule',tool='execute_reference')
            elif s['feedback'] is None:a=action('inspect_feedback')
            elif s['feedback']['passed']:a=action('run_rule',tool='registry_validation')
            else:a=action('stop_and_publish',decision='reject')
        if a not in opts:a=action('stop_and_publish',decision='reject')
        if a not in opts:return None
        rows.append(dict(state=s,targets=[a]));e.step(a)
        if e.trace[-1]['error']:return None
    r=e.result()
    if not r['quality_observed'] or r['unsafe_publication'] or r['invalid_actions']:return None
    return dict(rows=rows,result=r,extra_steps=len(rows))

def teach(episode):
    targets=episode.task['candidates'][:]
    if episode.state['rule'] and episode.state['rule'] not in targets:targets.append(episode.state['rule'])
    plans=[p for target in targets if (p:=continuation(episode,target)) is not None]
    if not plans:return None
    good=[p for p in plans if p['result']['success']]
    pool=good or plans
    severe=min(p['result']['quality']['severe_rate'] for p in pool)
    pool=[p for p in pool if p['result']['quality']['severe_rate']<=severe+1e-9]
    best=max(p['result']['quality']['score100'] for p in pool)
    pool=[p for p in pool if p['result']['quality']['score100']>=best-.5]
    return min(pool,key=lambda p:(p['extra_steps'],-p['result']['quality']['score100']))

def add_rows(destination,seen,task,plan,source):
    for row in plan['rows']:
        s=row['state'];opts=menu(s)
        if len(opts)<2:continue
        ident=digest([task['id'],s]);bucket='stop' if s['validation'] is not None else 'correction' if s['rule'] is not None else 'selection'
        if ident in seen:continue
        seen.add(ident);destination.append(dict(row,id=ident,task_id=task['id'],site_id=task['site_id'],bucket=bucket,source=source,
            teacher='executable continuation planner with training-only existing Teacher silver',
            target_quality=plan['result']['quality']['score100'],target_total_steps=plan['result']['search_steps']))
