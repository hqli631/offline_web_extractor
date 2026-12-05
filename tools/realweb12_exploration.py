"""Train-only recovery exploration amendment; ordinary evaluation unchanged."""
import json,time,gc,traceback,random
from pathlib import Path
from copy import deepcopy
from tools import realweb12_runtime as rt
from tools.realweb4_env import action,dump
from tools.realweb5_common import digest
ROOT=rt.ROOT;RUN=rt.RUN;EXP=rt.EXP
def main():
    import torch
    c=json.loads((EXP/'config.json').read_bytes());started=time.time()
    # Account for the first process's elapsed allocation; no new 3-hour budget.
    used=json.loads((EXP/'exploration_amendment.json').read_bytes())['prior_seconds']
    deadline=time.monotonic()+max(0,c['gpu_cap_seconds']-used)
    w=rt.protocol.configure(ROOT);w.EXP=EXP;w.RUN=RUN;w.seed(c['seed']);rt.memory.w=w
    tasks=w.tasks();dev=[t for t in tasks if t['split']=='validation'];baseline=json.loads((RUN/'baseline.json').read_bytes())
    try:
        b,t,m=rt.memory.load_policy(c['opd_path']);m.set_adapter('reference');p=rt.memory.MemoryPolicy(m,t);p.deadline=deadline-900
        rows=json.loads((RUN/'distillation_rows.json').read_bytes());seen={r['id'] for r in rows}
        originals=[json.loads(x) for x in (RUN/'student-training-episodes.jsonl').read_text().splitlines()]
        episodes=len(originals);forced=0
        train=[t for t in tasks if t['split']=='train'];random.Random(101).shuffle(train)
        for repeat in range(2):
            for task in train:
                for candidate in task['candidates']:
                    if w.quality(task,candidate,task['reference_indices'])['success']:continue
                    if time.monotonic()>deadline-1800:break
                    e=w.Episode(task);e.step(action('revise_rule',rule=candidate))
                    e.step(action('run_rule',tool='execute_reference'));e.step(action('inspect_feedback'))
                    visited=[]
                    while not e.done:
                        if rt.branch_for(e.state,w.menu(e.state))=='repair':visited.append(deepcopy(e))
                        a,_=p.pick(e.state,sample=repeat>0);e.step(a,1)
                    base=e.result();base['exploration']='forced executed failed initial candidate, original student continuation';base['sampling_repeat']=repeat
                    w.emit(RUN/'exploration-training-episodes.jsonl',base);episodes+=1;forced+=1
                    for state in visited:
                        ident=digest([task['id'],state.state])
                        if ident in seen:continue
                        targets=task['candidates'][:]
                        if state.state['rule'] not in targets:targets.append(state.state['rule'])
                        plans=[x for target in targets if (x:=rt.teacher.continuation(state,target)) is not None]
                        plans=[x for x in plans if rt.safe_result(x['result'],base) and (x['result']['search_steps']<base['search_steps'] or
                            x['result']['success'] and x['result']['search_steps']==base['search_steps'])]
                        if not plans:continue
                        plan=min(plans,key=lambda x:(x['result']['search_steps'],-x['result']['quality']['score100']))
                        r=plan['result'];seen.add(ident);rows.append(dict(id=ident,task_id=task['id'],site_id=task['site_id'],state=deepcopy(state.state),targets=plan['rows'][0]['targets'],
                            original_total_steps=base['search_steps'],planned_total_steps=r['search_steps'],original_quality=base['quality']['score100'],planned_quality=r['quality']['score100'],
                            planned_qualified_publish=bool(r['success']),strictly_shorter=r['search_steps']<base['search_steps'],
                            source='train-only executed failure exploration; executable shorter route or equal-length qualified-route preservation'))
                        w.emit(RUN/'accepted_continuations.jsonl',dict(id=ident,baseline=base,continuation=r))
                    dump(RUN/'distillation_rows.json',rows)
                    audit=dict(episodes=episodes,forced_exploration_episodes=forced,gate_passed=rt.sufficient(rows),**rt.qualified(rows))
                    dump(RUN/'data_audit.json',audit);print(json.dumps(dict(stage='recovery_exploration',**audit)),flush=True)
                    if rt.sufficient(rows):break
                if rt.sufficient(rows) or time.monotonic()>deadline-1800:break
            if rt.sufficient(rows) or time.monotonic()>deadline-1800:break
        if not rt.sufficient(rows):
            dump(RUN/'results.json',dict(status='DATA_GATE_NOT_PASSED',baseline=baseline,data=audit,training=None,seconds=used+time.time()-started,api_calls=0,recommend_update=False));return
        receipt=rt.train(w,rows,dev,m,t,c,baseline,deadline);chosen=receipt['best']
        del p,m,b;gc.collect();torch.cuda.empty_cache();actual=None
        if chosen:
            from peft import PeftModel
            b,t=w.load();m=PeftModel.from_pretrained(b,chosen['path'],adapter_name='policy');m.load_adapter(c['opd_path'],adapter_name='reference')
            rt.memory.prepare_training(m);p=rt.RoutedPolicy(m,t);p.deadline=deadline
            actual=w.evaluate(dev,p,'OPD-repair-only-reloaded',RUN/'development-selected.jsonl')
            if abs(actual['score100']-chosen['score100'])>1e-6 or actual['mean_steps']!=chosen['mean_steps']:raise ValueError('Reload mismatch')
        recommend=bool(actual and rt.safe_metrics(actual,baseline) and actual['mean_steps']<=baseline['mean_steps']*.9)
        dump(RUN/'results.json',dict(status='TRAINING_ENDED',baseline=baseline,refined=actual,selected=chosen,recommend_update=recommend,
            data=audit,training=receipt,seconds=used+time.time()-started,api_calls=0,development_only=True))
    except Exception as exc:
        traceback.print_exc();dump(RUN/'error.json',dict(error_type=type(exc).__name__,seconds=used+time.time()-started));raise
if __name__=='__main__':main()
