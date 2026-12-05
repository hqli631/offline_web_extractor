"""Bounded repair-only OPD, actual student visits and executable continuations."""
import json,time,gc,random,traceback
from pathlib import Path
from copy import deepcopy
from tools import realweb10_protocol as protocol
from tools import realweb11_plan as teacher
from tools import realweb7_grpo as memory
from tools.realweb12_repair_policy import branch_for
from tools.realweb4_env import dump
from tools.realweb5_common import digest
ROOT=Path(__file__).resolve().parents[1];RUN=ROOT/'run12';EXP=ROOT/'experiment12'

class RoutedPolicy(memory.MemoryPolicy):
    def distribution(self,state,opts,temp=1.):
        branch=branch_for(state,opts)
        self.routes[branch]=self.routes.get(branch,0)+1
        self.model.set_adapter('policy' if branch=='repair' else 'reference')
        return super().distribution(state,opts,temp)
    def __init__(self,model,tok):
        super().__init__(model,tok);self.routes={}

def safe_result(r,base):
    return (r['quality_observed'] and not r['unsafe_publication']
        and r['quality']['score100']>=base['quality']['score100']-.25
        and r['quality']['severe_rate']<=base['quality']['severe_rate']+1e-12
        and (not base['published'] or r['published']))

def safe_metrics(s,b):
    return (s['score100']>=b['score100']-.25 and s['severe_rate']<=b['severe_rate']+1e-12
        and s['unsafe_publications']<=b['unsafe_publications'] and s['page_coverage']>=b['page_coverage']-.01)

def qualified(rows):
    return dict(rows=len(rows),clusters=len({r['task_id'] for r in rows}),
        publish_rows=sum(r['planned_qualified_publish'] for r in rows),
        strictly_shorter_rows=sum(r['planned_total_steps']<r['original_total_steps'] for r in rows),
        strictly_shorter_clusters=len({r['task_id'] for r in rows if r['planned_total_steps']<r['original_total_steps']}))

def sufficient(rows):
    n=qualified(rows);return n['strictly_shorter_rows']>=80 and n['strictly_shorter_clusters']>=25 and n['publish_rows']>=20

def make_data(w,tasks,p,c,deadline):
    rows=[];seen=set();episodes=0;eligible=0;rejected=0
    # Fresh trajectories avoid trusting the two historical replay mismatches.
    train=[t for t in tasks if t['split']=='train']
    for round_no in range(c['sampling_rounds']):
        order=train[:];random.Random(c['seed']+round_no).shuffle(order)
        for task in order:
            if time.monotonic()>deadline-2400:return rows,dict(stop='data_time_limit',episodes=episodes,**qualified(rows))
            e=w.Episode(task);visited=[];before=(p.inputs,p.outputs,p.calls);started=time.monotonic()
            while not e.done:
                opts=w.menu(e.state)
                if branch_for(e.state,opts)=='repair':visited.append(deepcopy(e))
                a,_=p.pick(e.state,sample=round_no>0);e.step(a,1)
            base=e.result();base.update(input_tokens=p.inputs-before[0],action_tokens=p.outputs-before[1],
                model_forward_calls=p.calls-before[2],elapsed_seconds=time.monotonic()-started,sampling_round=round_no)
            w.emit(RUN/'student-training-episodes.jsonl',base);episodes+=1
            for state in visited:
                ident=digest([task['id'],state.state])
                if ident in seen:continue
                eligible+=1
                targets=task['candidates'][:]
                if state.state['rule'] not in targets:targets.append(state.state['rule'])
                plans=[x for t in targets if (x:=teacher.continuation(state,t)) is not None]
                plans=[x for x in plans if safe_result(x['result'],base) and x['result']['search_steps']<base['search_steps']]
                if not plans:rejected+=1;continue
                plan=min(plans,key=lambda x:(x['result']['search_steps'],-x['result']['quality']['score100']))
                r=plan['result'];target=plan['rows'][0]['targets']
                if target[0] not in w.menu(state.state):raise ValueError('Illegal continuation target')
                seen.add(ident);rows.append(dict(id=ident,task_id=task['id'],site_id=task['site_id'],state=deepcopy(state.state),targets=target,
                    original_total_steps=base['search_steps'],planned_total_steps=r['search_steps'],
                    original_quality=base['quality']['score100'],planned_quality=r['quality']['score100'],
                    planned_qualified_publish=bool(r['success']),sampling_round=round_no,
                    source='actual original-OPD train visit; executable safe shorter continuation; existing per-page Teacher silver'))
                w.emit(RUN/'accepted_continuations.jsonl',dict(id=ident,baseline=base,continuation=r))
            dump(RUN/'distillation_rows.json',rows)
            audit=dict(round=round_no,episodes=episodes,eligible_states=eligible,rejected_states=rejected,**qualified(rows))
            dump(RUN/'data_audit.json',audit);print(json.dumps(dict(stage='sampling',**audit)),flush=True)
        if sufficient(rows):return rows,dict(stop='data_gate_passed',episodes=episodes,**qualified(rows))
    return rows,dict(stop='sampling_cap',episodes=episodes,**qualified(rows))

def train(w,rows,dev,m,t,c,baseline,deadline):
    import torch
    p=memory.MemoryPolicy(m,t);p.deadline=deadline-180
    routed=RoutedPolicy(m,t);routed.deadline=deadline-180
    m.set_adapter('policy')
    for n,v in m.named_parameters():v.requires_grad_('.policy.' in n and 'lora_' in n)
    initial={n:v.detach().cpu().clone() for n,v in m.named_parameters() if v.requires_grad}
    frozen={n:v.detach().cpu().clone() for n,v in m.named_parameters() if '.reference.' in n}
    params=[v for v in m.parameters() if v.requires_grad];opt=torch.optim.AdamW(params,lr=c['lr'])
    checks=[];best=None;step=0;seen=set();stop='max_updates';norm=0.
    # A shared-input boundary probe verifies nonrepair routing before updates.
    probe=w.Episode(dev[0]).state;opts=w.menu(probe);m.set_adapter('reference')
    with torch.no_grad():before=p.distribution(probe,opts).detach().cpu()
    counts={v:sum(r['planned_qualified_publish']==v for r in rows) for v in (True,False)}
    weights={k:len(rows)/(2*max(1,v)) for k,v in counts.items()}
    for epoch in range(5):
        order=w.epoch_order(rows,c['seed'],epoch)
        for cursor in range(0,len(order),4):
            if step>=c['max_steps'] or time.monotonic()>deadline-600:stop='step_or_time_cap';break
            batch=order[cursor:cursor+4];opt.zero_grad();value=0.;kls=[]
            for idx in batch:
                row=rows[idx];opts=w.menu(row['state'])
                if branch_for(row['state'],opts)!='repair':raise ValueError('Nonrepair supervision')
                indices=[j for j,a in enumerate(opts) if a in row['targets']]
                m.set_adapter('reference')
                with torch.no_grad():ref=p.distribution(row['state'],opts).detach()
                m.set_adapter('policy');lp=p.distribution(row['state'],opts);kl=(lp.exp()*(lp-ref)).sum()
                loss=(-torch.logsumexp(lp[indices],0)*weights[row['planned_qualified_publish']]+c['kl']*kl)/len(batch)
                if not torch.isfinite(loss):raise ValueError('Nonfinite loss')
                loss.backward();value+=float(loss.detach());kls.append(float(kl.detach()));seen.add(row['id'])
            norm=float(torch.nn.utils.clip_grad_norm_(params,1));opt.step();step+=1
            w.emit(RUN/'loss.jsonl',dict(step=step,epoch=epoch,loss=value,grad_norm=norm,mean_kl=sum(kls)/len(kls)))
            if step%c['eval_every']==0:
                delta=sum(float((v.detach().cpu().float()-initial[n].float()).abs().sum()) for n,v in m.named_parameters() if n in initial)
                if not delta>0 or not norm>0:raise ValueError('No actual update')
                with torch.no_grad():after=routed.distribution(probe,w.menu(probe)).detach().cpu()
                if not torch.equal(before,after):raise ValueError('Nonrepair boundary changed')
                stats=w.evaluate(dev,routed,'OPD repair-only '+str(step),RUN/('development-step-'+str(step)+'.jsonl'))
                cp=RUN/('step-'+str(step));m.save_pretrained(cp,selected_adapters=['policy']);t.save_pretrained(cp/'policy')
                stats.update(path=str(cp/'policy'),safe=safe_metrics(stats,baseline),step=step,routes=deepcopy(routed.routes));checks.append(stats)
                if stats['safe'] and (best is None or (stats['mean_steps'],-stats['score100'])<(best['mean_steps'],-best['score100'])):best=deepcopy(stats)
                dump(RUN/'checks.json',checks);dump(RUN/'update_smoke.json',dict(passed=True,step=step,parameter_delta=delta,nonrepair_probe_equal=True,grad_norm=norm))
                print(json.dumps(dict(stage='development',metrics=stats)),flush=True)
                if not stats['safe']:stop='quality_guard';break
        if stop!='max_updates' or step>=c['max_steps']:break
    delta=sum(float((v.detach().cpu().float()-initial[n].float()).abs().sum()) for n,v in m.named_parameters() if n in initial)
    refdelta=sum(float((v.detach().cpu().float()-frozen[n].float()).abs().sum()) for n,v in m.named_parameters() if n in frozen)
    if refdelta:raise ValueError('Reference changed')
    rec=dict(stop=stop,steps=step,parameter_delta=delta,reference_delta=refdelta,unique_samples=len(seen),checks=checks,best=best,
        input_scoring_tokens=p.inputs,training_forward_calls=p.calls,evaluation_scoring_tokens=routed.inputs,
        peak_memory_bytes=torch.cuda.max_memory_allocated(),nonrepair_probe_equal=True)
    dump(RUN/'training_receipt.json',rec)
    loss=lp=ref=kl=None;del p,routed,opt;return rec

def main():
    import torch
    started=time.time();RUN.mkdir(exist_ok=True);c=json.loads((EXP/'config.json').read_bytes());deadline=time.monotonic()+c['gpu_cap_seconds']
    w=protocol.configure(ROOT);w.EXP=EXP;w.RUN=RUN;w.seed(c['seed']);memory.w=w
    tasks=w.tasks();dev=[t for t in tasks if t['split']=='validation']
    try:
        b,t,m=memory.load_policy(c['opd_path']);m.set_adapter('reference');p=memory.MemoryPolicy(m,t);p.deadline=deadline-1200
        baseline=w.evaluate(dev,p,'OPD-original-newtools',RUN/'development-original.jsonl');dump(RUN/'baseline.json',baseline)
        expected=c['baseline_expected']
        if abs(baseline['score100']-expected['score100'])>1e-6 or baseline['mean_steps']!=expected['mean_steps']:raise ValueError('Baseline reproduction mismatch')
        rows,audit=make_data(w,tasks,p,c,deadline);audit['gate_passed']=sufficient(rows);dump(RUN/'data_audit.json',audit)
        if not audit['gate_passed']:
            dump(RUN/'results.json',dict(status='DATA_GATE_NOT_PASSED',baseline=baseline,data=audit,training=None,seconds=time.time()-started,api_calls=0,recommend_update=False));return
        receipt=train(w,rows,dev,m,t,c,baseline,deadline);chosen=receipt['best']
        del p,m,b;gc.collect();torch.cuda.empty_cache();actual=None
        if chosen:
            from peft import PeftModel
            b,t=w.load();m=PeftModel.from_pretrained(b,chosen['path'],adapter_name='policy');m.load_adapter(c['opd_path'],adapter_name='reference')
            memory.prepare_training(m);p=RoutedPolicy(m,t);p.deadline=deadline
            actual=w.evaluate(dev,p,'OPD-repair-only-reloaded',RUN/'development-selected.jsonl')
            if abs(actual['score100']-chosen['score100'])>1e-6 or actual['mean_steps']!=chosen['mean_steps']:raise ValueError('Reload mismatch')
        recommend=bool(actual and safe_metrics(actual,baseline) and actual['mean_steps']<=baseline['mean_steps']*.9)
        dump(RUN/'results.json',dict(status='TRAINING_ENDED',baseline=baseline,refined=actual,selected=chosen,recommend_update=recommend,
            data=audit,training=receipt,seconds=time.time()-started,api_calls=0,development_only=True))
    except Exception as exc:
        traceback.print_exc();dump(RUN/'error.json',dict(error_type=type(exc).__name__,seconds=time.time()-started));raise
if __name__=='__main__':main()
