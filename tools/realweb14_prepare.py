"""Actual same-state short and long qualified routes; train-only supervision."""
import json,random,hashlib
from pathlib import Path
from copy import deepcopy
from tools import realweb14_protocol as protocol
from tools import realweb11_plan as planner
from tools.realweb4_env import action,dump,rulekey
from tools.realweb5_common import digest
ROOT=Path(__file__).resolve().parents[1];OUT=ROOT/'outputs/realweb_training.v14'

def finish_long(w,state,first,target):
    e=deepcopy(state);start=len(e.trace)
    for a in (first,action('run_rule',tool='execute_reference'),action('inspect_feedback')):
        if a not in w.menu(e.state) or e.done:return None
        e.step(a)
        if e.trace[-1]['error']:return None
    if e.state['feedback']['passed']:return None
    plan=planner.continuation(e,target)
    if not plan:return None
    r=plan['result']
    return dict(first_action=first,result=r,extra_steps=r['search_steps']-start)

def main():
    if (OUT/'data_audit.json').exists():raise ValueError('Completed preparation exists')
    OUT.mkdir(exist_ok=True);w=protocol.configure(ROOT)
    tasks=json.loads((ROOT/'outputs/realweb_training.v13/tasks.json').read_bytes())
    train=[t for t in tasks if t['split']=='train'];rows=[];routes=[];seen=set()
    for task in train:
        states=[]
        for initial in task['candidates']:
            # Normal candidate, plus legal single-removal states before execution.
            variants=[None]+list(initial['exclude_xpaths'])[:3]
            for xp in variants:
                e=w.Episode(task);e.step(action('revise_rule',rule=initial))
                if xp:e.step(action('remove_exclusion',xpath=xp))
                e.step(action('run_rule',tool='execute_reference'));e.step(action('inspect_feedback'))
                if protocol.repair_state(e.state,w.menu(e.state)):states.append(e)
        for e in states:
            ident=digest([task['id'],e.state])
            if ident in seen:continue
            seen.add(ident);opts=w.menu(e.state)
            plans=[p for target in task['candidates'] if (p:=planner.continuation(e,target)) is not None]
            good=[p for p in plans if p['result']['success']]
            if not good:continue
            best=max(good,key=lambda p:p['result']['quality']['score100'])['result']['quality']
            good=[p for p in good if protocol.acceptable(p['result']['quality'],best)]
            minimum=min(p['result']['search_steps'] for p in good)
            good=[p for p in good if p['result']['search_steps']==minimum]
            targets=[p['rows'][0]['targets'][0] for p in good]
            targets=list({json.dumps(a,sort_keys=True):a for a in targets}.values())
            if any(a not in opts for a in targets):raise ValueError('Illegal target')
            # Every negative is actually executed from the identical state.
            longs=[]
            for a in opts:
                if a in targets or a['action']!='revise_rule':continue
                p=finish_long(w,e,a,good[0]['result']['rule'])
                if p and protocol.acceptable(p['result']['quality'],best) and p['result']['search_steps']>minimum:
                    longs.append(p)
            if not longs:continue
            rows.append(dict(id=ident,task_id=task['id'],site_id=task['site_id'],state=deepcopy(e.state),targets=targets,
                negatives=[p['first_action'] for p in longs],short_steps=minimum,
                long_steps=min(p['result']['search_steps'] for p in longs),quality=best['score100'],
                source='executed same-state qualified short vs qualified long; existing page Teacher silver'))
            routes.append(dict(id=ident,short=[p['result'] for p in good],long=[p['result'] for p in longs]))
        dump(OUT/'preparation_progress.json',dict(rows=rows,routes=routes,last_task=task['id']))
        print(json.dumps(dict(stage='prepare',clusters=len({r['task_id'] for r in rows}),rows=len(rows),last_task=task['id'])),flush=True)
    sites=sorted({r['site_id'] for r in rows},key=lambda s:hashlib.sha256(('repair14:'+s).encode()).hexdigest())
    held=set(sites[:max(2,round(.2*len(sites)))])
    for r in rows:r['partition']='probe' if r['site_id'] in held else 'update'
    counts={k:sum(r['partition']==k for r in rows) for k in ('update','probe')}
    clusters={k:len({r['task_id'] for r in rows if r['partition']==k}) for k in counts}
    ready=counts['update']>=40 and counts['probe']>=10 and clusters['update']>=8 and clusters['probe']>=2
    for task in tasks:
        for k in list(task):
            if k.startswith('_cache'):task.pop(k)
    dump(OUT/'rows.json',rows);dump(OUT/'routes.json',routes);dump(OUT/'tasks.json',tasks)
    (OUT/'manifest.json').write_bytes((ROOT/'outputs/realweb_training.v13/manifest.json').read_bytes())
    dump(OUT/'data_audit.json',dict(ready=ready,rows=len(rows),partition_rows=counts,partition_clusters=clusters,
        held_sites=sorted(held),all_routes_qualified=True,strict_shorter=True,api_calls=0))
    dump(OUT/'config.json',dict(opd_path='/data/project3-realweb-v9/run9/opd/round-3/adapter',seed=97,lr=1e-5,kl=.05,
        pair_weight=.5,pair_margin=.5,accumulation=4,epochs=3,max_updates=180,pilot_updates=20,
        gpu_cap_seconds=10800,api_calls=0,gate='probe greedy +5pp, probability increases; original quality safety; >=10% step reduction for replacement'))
    print(json.dumps(json.loads((OUT/'data_audit.json').read_bytes()),ensure_ascii=False))
if __name__=='__main__':main()
