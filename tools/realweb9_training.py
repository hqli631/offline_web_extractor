"""Next-run training functions. Importing this module never starts GPU work."""
import gc, math, time, random
from copy import deepcopy
from tools import realweb9_objective as objective

def run_sft(w,rows,dev,baseline,config,deadline,out):
    import torch
    from tools import realweb7_grpo as memory
    from tools.realweb5_common import epoch_order
    from tools.realweb4_env import dump
    out.mkdir(parents=True,exist_ok=True)
    c=config['sft'];w.seed(c['seed']);base,tok=w.load();model=w.adapter(base)
    memory.prepare_training(model)
    for module in model.modules():
        if hasattr(module,'lora_dropout'):
            for dropout in module.lora_dropout.values():
                if hasattr(dropout,'p'):dropout.p=c['dropout']
    policy=memory.MemoryPolicy(model,tok);policy.deadline=deadline-300
    weights=objective.sft_bucket_weights(rows)
    parameters=[v for v in model.parameters() if v.requires_grad]
    initial={n:v.detach().cpu().clone() for n,v in model.named_parameters() if v.requires_grad}
    opt=torch.optim.AdamW(parameters,lr=c['lr'])
    steps=0;checks=[];best=None;stop='epoch_cap'
    total=min(c['optimizer_steps_cap'],c['max_epochs']*math.ceil(len(rows)/c['gradient_accumulation']))
    warmup=max(1,math.ceil(.05*total))
    def checkpoint():
        nonlocal best
        stats=w.evaluate(dev,policy,'v9 SFT '+str(steps),out/('development-'+str(steps)+'.jsonl'))
        cp=out/('step-'+str(steps));w.save(model,tok,None,cp,dict(step=steps));stats['path']=str(cp);checks.append(stats)
        if objective.sft_checkpoint_eligible(stats,baseline):
            # All-task steps use every task, no selected winning subset.
            if best is None or (stats['mean_steps'],-stats['score100'])<(best['mean_steps'],-best['score100']):best=stats
    for epoch in range(c['max_epochs']):
        order=epoch_order(rows,c['seed'],epoch)
        for start in range(0,len(order),c['gradient_accumulation']):
            if steps>=total:stop='step_cap';break
            if time.monotonic()>deadline-600:stop='time_cap';break
            batch=[rows[i] for i in order[start:start+c['gradient_accumulation']]]
            # Fixed expected scale; do not cancel rare-state weights within a batch.
            factor=min((steps+1)/warmup,.5*(1+math.cos(math.pi*max(0,steps-warmup)/max(1,total-warmup))))
            for group in opt.param_groups:group['lr']=c['lr']*factor
            opt.zero_grad();lossvalue=0.
            for row in batch:
                loss=w.target_loss(policy,row)*weights[row['bucket']]/len(batch)
                if not torch.isfinite(loss):raise ValueError('Nonfinite SFT loss')
                loss.backward();lossvalue+=float(loss.detach())
            norm=float(torch.nn.utils.clip_grad_norm_(parameters,1));opt.step();steps+=1
            w.emit(out/'loss.jsonl',dict(step=steps,epoch=epoch,loss=lossvalue,grad_norm=norm,lr=opt.param_groups[0]['lr']))
            if steps%c['eval_every_steps']==0:checkpoint()
        if steps and (not checks or checks[-1]['method']!='v9 SFT '+str(steps)):checkpoint()
        if stop!='epoch_cap':break
    delta=sum(float((v.detach().cpu().float()-initial[n].float()).abs().sum()) for n,v in model.named_parameters() if n in initial)
    receipt=dict(steps=steps,checks=checks,best=best,stop=stop,parameter_delta=delta,
        bucket_loss_weights=weights,api_calls=0,eligible=best is not None)
    dump(out/'receipt.json',receipt)
    loss=None;del policy,model,base,opt;gc.collect();torch.cuda.empty_cache()
    return receipt

def run_grpo(w,sft,tasks,anchors,config,deadline,out,lr,max_effective):
    import torch
    from tools import realweb7_grpo as memory
    from tools import realweb8_protocol as protocol
    from tools.realweb4_env import dump
    out.mkdir(parents=True,exist_ok=True)
    c=config['grpo'];w.seed(47);rng=random.Random(47)
    memory.w=w;base,tok,model=memory.load_policy(sft['path']);policy=memory.MemoryPolicy(model,tok);policy.deadline=deadline-300
    params=[v for v in model.parameters() if v.requires_grad];opt=torch.optim.AdamW(params,lr=lr)
    frozen={n:v.detach().cpu().clone() for n,v in model.named_parameters() if '.reference.' in n}
    initial={n:v.detach().cpu().clone() for n,v in model.named_parameters() if v.requires_grad}
    train=[t for t in tasks if t['split']=='train'];dev=[t for t in tasks if t['split']=='validation']
    if set(anchors)!={t['id'] for t in train}:raise ValueError('Missing same-task fixed SFT training anchors')
    schedule=train[:];rng.shuffle(schedule);effective=updates=0;checks=[];seen=set();stop='attempt_cap'
    for attempt in range(c['max_attempt_groups']):
        if time.monotonic()>deadline-600:stop='time_cap';break
        if effective>=max_effective:stop='effective_cap';break
        if attempt and attempt%len(schedule)==0:rng.shuffle(schedule)
        task=deepcopy(schedule[attempt%len(schedule)]);seen.add(task['id']);kind=attempt%10
        if kind<6:initial_rule=None;prefix=None;mode='fresh'
        else:
            qs=[protocol.quality(task,r,task['reference_indices']) for r in task['candidates']]
            pairs=sorted(zip(task['candidates'],qs),key=lambda x:x[1]['score100'])
            initial_rule=pairs[len(pairs)//2][0] if kind<9 else pairs[-1][0]
            prefix=None if kind<9 else 'execute_inspect';mode='repair' if kind<9 else 'stop_continue'
        members=[]
        for _ in range(c['group_size']):
            e=w.Episode(task,deepcopy(initial_rule));ds=[]
            if prefix:
                # Same real tool prefix for the four members, included in step counts.
                from tools.realweb4_env import action
                e.step(action('run_rule',tool='execute_reference'));e.step(action('inspect_feedback'))
            while not e.done:
                state=deepcopy(e.state);opts=w.menu(state)
                with torch.no_grad():lp=policy.distribution(state,opts,c['temperature'])
                index=int(torch.multinomial(lp.exp(),1));policy.outputs+=1
                ds.append(dict(state=state,options=opts,index=index,old_logp=float(lp[index])))
                e.step(opts[index],1)
            members.append(dict(result=e.result(),decisions=ds))
        credit=objective.group_credit([m['result'] for m in members],[anchors[task['id']]]*len(members))
        # Never normalize loss by single-option workflow decisions.
        actual_terms=[]
        for i,m in enumerate(members):
            terms={}
            for kind,key in [('quality','quality_advantages'),('efficiency','efficiency_advantages')]:
                for j,weight in objective.decision_weights(m['decisions'],kind).items():
                    terms[j]=terms.get(j,0.)+credit[key][i]*weight
            actual_terms.append({j:a for j,a in terms.items() if abs(a)>1e-9})
        updated=credit['update'] and any(actual_terms);lossvalue=0.;kls=[];norm=0.
        probes=[]
        if updated:
            with torch.no_grad():
                for m,terms in zip(members,actual_terms):
                    for j in terms:
                        d=m['decisions'][j];before=policy.distribution(d['state'],d['options'],1.)
                        probes.append((d,int(before.argmax()),float(before.exp().max())))
            model.set_adapter('reference')
            with torch.no_grad():
                for m,terms in zip(members,actual_terms):
                    for j in terms:
                        d=m['decisions'][j];d['reference_logps']=policy.distribution(d['state'],d['options'],c['temperature']).cpu().tolist()
            model.set_adapter('policy')
            for _ in range(c['updates_per_group']):
                opt.zero_grad()
                for m,terms in zip(members,actual_terms):
                    for j,a in terms.items():
                        d=m['decisions'][j];lp=policy.distribution(d['state'],d['options'],c['temperature'])
                        ref=torch.tensor(d['reference_logps'],device=lp.device);kl=(lp.exp()*(lp-ref)).sum()
                        ratio=(lp[d['index']]-d['old_logp']).exp()
                        loss=(-torch.minimum(ratio*a,ratio.clamp(1-c['clip'],1+c['clip'])*a)
                            +c['kl']*kl/max(1,len(terms)))/len(members)
                        if not torch.isfinite(loss):raise ValueError('Nonfinite GRPO loss')
                        loss.backward();lossvalue+=float(loss.detach());kls.append(float(kl.detach()))
                norm=float(torch.nn.utils.clip_grad_norm_(params,c['max_grad_norm']));opt.step();updates+=1
            effective+=1
        changed=0;probability_deltas=[]
        with torch.no_grad():
            for d,index,probability in probes:
                after=policy.distribution(d['state'],d['options'],1.)
                changed+=int(int(after.argmax())!=index);probability_deltas.append(float(after[index].exp())-probability)
        w.emit(out/'rollouts.jsonl',dict(attempt=attempt+1,effective_groups=effective,updated=bool(updated),mode=mode,
            task_id=task['id'],credit=credit,grad_norm=norm,loss=lossvalue,mean_kl=sum(kls)/max(1,len(kls)),
            action_probes=len(probes),greedy_action_changes=changed,chosen_probability_deltas=probability_deltas,members=members))
        if updated and (effective%c['eval_every_effective_groups']==0 or effective==max_effective):
            stats=w.evaluate(dev,policy,'v9 GRPO '+str(effective),out/('development-'+str(effective)+'.jsonl'))
            cp=out/('group-'+str(effective));model.save_pretrained(cp,selected_adapters=['policy']);tok.save_pretrained(cp/'policy')
            stats['path']=str(cp/'policy');checks.append(stats)
            if stats['score100']<sft['score100']-1 or stats['severe_rate']>sft['severe_rate']+.02 or stats['unsafe_publications']>sft['unsafe_publications']:
                stop='quality_regression';break
            if len(seen)==len(train) and effective>=32 and len(checks)>=3 and max(x['score100'] for x in checks[-2:])<=checks[-3]['score100']:
                stop='plateau_after_coverage';break
    reference_delta=sum(float((v.detach().cpu().float()-frozen[n].float()).abs().sum()) for n,v in model.named_parameters() if n in frozen)
    if reference_delta:raise ValueError('Reference changed')
    delta=sum(float((v.detach().cpu().float()-initial[n].float()).abs().sum()) for n,v in model.named_parameters() if n in initial)
    model.save_pretrained(out/'last',selected_adapters=['policy']);tok.save_pretrained(out/'last/policy')
    result=dict(effective_groups=effective,optimizer_updates=updates,unique_training_clusters=len(seen),checks=checks,stop=stop,
        parameter_delta=delta,reference_delta=reference_delta,api_calls=0)
    dump(out/'receipt.json',result)
    loss=lp=ref=kl=ratio=None;del policy,model,base,opt;gc.collect();torch.cuda.empty_cache()
    return result
