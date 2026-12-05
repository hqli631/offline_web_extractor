"""Generate train-only action supervision from actual student visits and executed plans."""
import json,random
from pathlib import Path
from copy import deepcopy
from tools import realweb13_protocol as protocol
from tools import realweb11_plan as teacher
from tools.realweb5_common import digest
from tools.realweb4_env import dump
ROOT=Path(__file__).resolve().parents[1];OUT=ROOT/'outputs/realweb_training.v13'
def main():
    if (OUT/'data_audit.json').exists():raise ValueError('Completed experiment directory exists')
    OUT.mkdir(exist_ok=True);w=protocol.configure(ROOT)
    tasks=json.loads((ROOT/'outputs/realweb_training.v11/tasks.json').read_bytes());train={t['id']:t for t in tasks if t['split']=='train'}
    rows=[];seen=set();routes=[];errors=[]
    episodes=[]
    old=ROOT/'outputs/realweb_training.v12.run/downloaded/run12'
    for n in ('student-training-episodes.jsonl','exploration-training-episodes.jsonl'):
        episodes += [json.loads(s) for s in (old/n).read_text(encoding='utf8').splitlines()]
    for old in episodes:
        task=train[old['task_id']];e=w.Episode(task);visited=[]
        try:
            for step in old['trace']:
                if len(w.menu(e.state))>1:visited.append(deepcopy(e))
                e.step(step['action'],step.get('output_tokens',0))
                if e.trace[-1]['error']!=step['error']:raise ValueError('replay error mismatch')
            base=e.result()
            if base['rule']!=old['rule'] or abs(base['quality']['score100']-old['quality']['score100'])>1e-8:raise ValueError('terminal replay mismatch')
        except ValueError as ex:errors.append(dict(task_id=task['id'],reason=str(ex)));continue
        for state in visited:
            opts=w.menu(state.state);plans=[]
            targets=task['candidates'][:]
            if state.state['rule'] and state.state['rule'] not in targets:targets.append(state.state['rule'])
            for t in targets:
                plan=teacher.continuation(state,t)
                if not plan:continue
                r=plan['result'];q=r['quality'];b=base['quality']
                if q['score100']>=b['score100']-.25 and q['severe_rate']<=b['severe_rate']+1e-12 and (not base['published'] or r['published']):plans.append(plan)
            if not plans:continue
            good=[p for p in plans if p['result']['success']]
            pool=good or plans;bestq=max(p['result']['quality']['score100'] for p in pool)
            pool=[p for p in pool if p['result']['quality']['score100']>=bestq-.25]
            plan=min(pool,key=lambda p:(p['result']['search_steps'],-p['result']['quality']['score100']))
            # Initial changes require a qualified publication. Otherwise replay original initial choice.
            if state.state['rule'] is None and not good:
                continue
            else:
                target=plan['rows'][0]['targets'][0]
                bucket=('initial_qualified' if state.state['rule'] is None else 'publish' if state.state['validation'] is not None else
                    'validate' if state.state['feedback'] and state.state['feedback']['passed'] else
                    'fallback' if target['action']=='stop_and_publish' else 'repair')
            ident=digest([task['id'],state.state])
            if ident in seen or target not in opts:continue
            seen.add(ident);rows.append(dict(id=ident,task_id=task['id'],site_id=task['site_id'],state=deepcopy(state.state),targets=[target],bucket=bucket,
                baseline_quality=base['quality']['score100'],target_quality=plan['result']['quality']['score100'],
                baseline_steps=base['search_steps'],planned_steps=plan['result']['search_steps'],
                qualified_publish=plan['result']['success'],source='train-only replayed actual student state; executed continuation comparison'))
            routes.append(dict(id=ident,plans=[dict(steps=p['result']['search_steps'],quality=p['result']['quality']['score100'],success=p['result']['success'],
                first_action=p['rows'][0]['targets'][0]) for p in plans]))
    correct={}
    for ep in episodes:
        if ep['success']:correct.setdefault(ep['task_id'],ep)
    for row in rows:
        old=correct.get(row['task_id'])
        if row['bucket']=='initial_qualified' and old and old['quality']['score100']>=row['target_quality']-.25:
            row['targets']=[old['trace'][0]['action']];row['bucket']='initial_preservation'
    random.Random(83).shuffle(rows)
    if len(rows)<150 or len({r['task_id'] for r in rows})<25:raise ValueError('Insufficient unique training states')
    dump(OUT/'rows.json',rows);dump(OUT/'routes.json',routes)
    for task in tasks:
        for k in list(task):
            if k.startswith('_cache'):task.pop(k)
    dump(OUT/'tasks.json',tasks)
    (OUT/'manifest.json').write_bytes((ROOT/'outputs/realweb_training.v12.run/manifest.json').read_bytes())
    dump(OUT/'data_audit.json',dict(rows=len(rows),clusters=len({r['task_id'] for r in rows}),episodes=len(episodes),
        buckets={k:sum(r['bucket']==k for r in rows) for k in sorted({r['bucket'] for r in rows})},quarantine=errors,
        memory_source='executed reference feedback; no full-cluster quality in prompt',api_calls=0))
    dump(OUT/'config.json',dict(opd_path='/data/project3-realweb-v9/run9/opd/round-3/adapter',lr=3e-6,kl=.1,
        seed=83,epochs=2,accumulation=4,gpu_cap_seconds=10800,api_calls=0,
        goal='preserve quality,>=one complete epoch, measure probability and greedy actions; <=2epochs'))
    print(json.dumps(json.loads((OUT/'data_audit.json').read_bytes()),ensure_ascii=False))
if __name__=='__main__':main()
