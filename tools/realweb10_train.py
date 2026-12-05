"""Bounded on-policy categorical GRPO with independent publication credit."""
import gc,time,random,math
from copy import deepcopy
from tools import realweb10_objective as objective
from tools import realweb8_protocol as quality
from tools.realweb4_env import dump,action

def schedule(tasks,c):
    rng=random.Random(c['grpo']['seed']);good=[t for t in tasks if t['id'] in c['train_search_ids']]
    boundary=[t for t in tasks if t['id'] in c['boundary_ids']];rng.shuffle(good);rng.shuffle(boundary)
    # One visit to each original cluster; ordering interleaves task difficulty.
    out=[]
    while good or boundary:
        if good:out.append((good.pop(),'search'))
        if boundary:out.append((boundary.pop(),'boundary'))
    return out

def train(w,tasks,sft,c,deadline,out):
    import torch
    from tools import realweb7_grpo as mem
    out.mkdir(parents=True,exist_ok=True);g=c['grpo'];w.seed(g['seed']);mem.w=w
    base,tok,model=mem.load_policy(c['sft_path']);p=mem.MemoryPolicy(model,tok);p.deadline=deadline-180
    parameters=[v for v in model.parameters() if v.requires_grad];opt=torch.optim.AdamW(parameters,lr=g['lr'])
    initial={n:v.detach().cpu().clone() for n,v in model.named_parameters() if v.requires_grad}
    frozen={n:v.detach().cpu().clone() for n,v in model.named_parameters() if '.reference.' in n}
    anchors={};dev=[t for t in tasks if t['split']=='validation'];train_tasks=[t for t in tasks if t['split']=='train']
    for t in train_tasks:anchors[t['id']]=w.rollout(t,p)[0]
    dump(out/'anchors.json',anchors);checks=[];best=None;effective=0;seen=set();stop='attempt_cap';kl_skips=0
    for attempt,(t,role) in enumerate(schedule(train_tasks,c)[:g['max_attempts']],1):
        if time.monotonic()>deadline-600:stop='time_cap';break
        if effective>=g['max_effective']:stop='effective_cap';break
        seen.add(t['id']);members=[]
        # Equal start within a group. Every third task starts at an actually
        # executed/inspected reference rule to expose stopping decisions.
        initial_rule=None
        if attempt%3==0:
            qs=[quality.quality(t,r,t['reference_indices']) for r in t['candidates']]
            initial_rule=t['candidates'][max(range(len(qs)),key=lambda i:(-qs[i]['severe_rate'],qs[i]['score100']))]
        for _ in range(4):
            e=w.Episode(t,deepcopy(initial_rule));ds=[]
            if initial_rule:
                e.step(action('run_rule',tool='execute_reference'));e.step(action('inspect_feedback'))
            while not e.done:
                s=deepcopy(e.state);opts=w.menu(s)
                with torch.no_grad():lp=p.distribution(s,opts,g['temperature'])
                index=int(torch.multinomial(lp.exp(),1));p.outputs+=1
                ds.append(dict(state=s,options=opts,index=index,old_logp=float(lp[index])))
                e.step(opts[index],1)
            members.append(dict(result=e.result(),decisions=ds))
        credit=objective.credit([m['result'] for m in members],anchors[t['id']])
        terms=[objective.terms(m['decisions'],credit,i) for i,m in enumerate(members)]
        updated=any(terms);kls=[];norm=lossvalue=0.;kl_before=0.
        if updated:
            model.set_adapter('reference')
            with torch.no_grad():
                for m,ts in zip(members,terms):
                    for j in ts:
                        d=m['decisions'][j];d['reference_logps']=p.distribution(d['state'],d['options'],g['temperature']).cpu().tolist()
            model.set_adapter('policy')
            with torch.no_grad():
                before=[]
                for m,ts in zip(members,terms):
                    for j in ts:
                        d=m['decisions'][j];lp=p.distribution(d['state'],d['options'],g['temperature']);ref=torch.tensor(d['reference_logps'],device=lp.device)
                        before.append(float((lp.exp()*(lp-ref)).sum()))
                kl_before=sum(before)/max(1,len(before))
            if kl_before>g['max_kl']:
                updated=False;kl_skips+=1
            else:
                kl_skips=0;opt.zero_grad()
                for m,ts in zip(members,terms):
                    for j,a in ts.items():
                        d=m['decisions'][j];lp=p.distribution(d['state'],d['options'],g['temperature']);ref=torch.tensor(d['reference_logps'],device=lp.device)
                        kl=(lp.exp()*(lp-ref)).sum();ratio=(lp[d['index']]-d['old_logp']).exp()
                        loss=(-torch.minimum(ratio*a,ratio.clamp(1-g['clip'],1+g['clip'])*a)+g['kl']*kl/max(1,len(ts)))/4
                        if not torch.isfinite(loss):raise ValueError('Nonfinite loss')
                        loss.backward();lossvalue+=float(loss.detach());kls.append(float(kl.detach()))
                norm=float(torch.nn.utils.clip_grad_norm_(parameters,1));opt.step();effective+=1
        w.emit(out/'rollouts.jsonl',dict(attempt=attempt,task_id=t['id'],role=role,effective_groups=effective,updated=bool(updated),
            credit=credit,loss=lossvalue,grad_norm=norm,kl_before=kl_before,mean_kl=sum(kls)/max(1,len(kls)),members=members))
        if updated and effective%g['eval_every']==0:
            stats=w.evaluate(dev,p,'v10 GRPO '+str(effective),out/('development-'+str(effective)+'.jsonl'))
            cp=out/('group-'+str(effective));model.save_pretrained(cp,selected_adapters=['policy']);tok.save_pretrained(cp/'policy');stats['path']=str(cp/'policy');checks.append(stats)
            safe=stats['unsafe_publications']<=sft['unsafe_publications'] and stats['score100']>=sft['score100']-1 and stats['severe_rate']<=sft['severe_rate']+.02
            if safe and (best is None or (stats['score100'],-stats['mean_steps'])>(best['score100'],-best['mean_steps'])):best=stats
            if not safe:stop='quality_regression';break
        if kl_skips>=3:stop='kl_limit';break
    # A real terminal checkpoint even if a small run ends between eval boundaries.
    if effective and (not checks or checks[-1]['method']!='v10 GRPO '+str(effective)):
        stats=w.evaluate(dev,p,'v10 GRPO '+str(effective),out/('development-'+str(effective)+'.jsonl'))
        cp=out/('group-'+str(effective));model.save_pretrained(cp,selected_adapters=['policy']);tok.save_pretrained(cp/'policy');stats['path']=str(cp/'policy');checks.append(stats)
        safe=stats['unsafe_publications']<=sft['unsafe_publications'] and stats['score100']>=sft['score100']-1 and stats['severe_rate']<=sft['severe_rate']+.02
        if safe and (best is None or (stats['score100'],-stats['mean_steps'])>(best['score100'],-best['mean_steps'])):best=stats
    delta=sum(float((v.detach().cpu().float()-initial[n].float()).abs().sum()) for n,v in model.named_parameters() if n in initial)
    refdelta=sum(float((v.detach().cpu().float()-frozen[n].float()).abs().sum()) for n,v in model.named_parameters() if n in frozen)
    if refdelta:raise ValueError('Frozen reference changed')
    receipt=dict(stop=stop,checks=checks,best=best,effective_groups=effective,optimizer_updates=effective,
        unique_clusters=len(seen),parameter_delta=delta,reference_delta=refdelta,api_calls=0,
        input_scoring_tokens=p.inputs,action_tokens=p.outputs,peak_memory_bytes=torch.cuda.max_memory_allocated())
    dump(out/'receipt.json',receipt);loss=lp=ref=kl=ratio=None;del p,model,base,opt;gc.collect();torch.cuda.empty_cache()
    return receipt
