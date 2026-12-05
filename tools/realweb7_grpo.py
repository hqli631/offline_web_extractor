"""Bounded categorical GRPO, exact full-distribution KL and safe rollback."""
import math,time,json,random
from copy import deepcopy
from tools import realweb5_worker as w
from tools.realweb5_common import Episode,menu
from tools.realweb4_env import quality,dump

def prepare_training(model):
    model.enable_input_require_grads()
    model.gradient_checkpointing_enable(gradient_checkpointing_kwargs={'use_reentrant':False})
    model.config.use_cache=False
    # Ratios compare deterministic policies; train mode is needed for checkpointing.
    for module in model.modules():
        if hasattr(module,'lora_dropout'):
            for dropout in module.lora_dropout.values():
                if hasattr(dropout,'p'):dropout.p=0.0
    model.eval()
    return model

class MemoryPolicy(w.Policy):
    def distribution(self,state,opts,temp=1.):
        import torch
        self.model.train(torch.is_grad_enabled())
        return super().distribution(state,opts,temp)

def load_policy(path):
    from peft import PeftModel
    base,tok=w.load()
    model=PeftModel.from_pretrained(base,path,is_trainable=True,adapter_name='policy')
    model.load_adapter(path,adapter_name='reference',is_trainable=False)
    model.set_adapter('policy');prepare_training(model)
    for n,p in model.named_parameters():
        p.requires_grad_('.policy.' in n and 'lora_' in n)
    return base,tok,model
def train(sft,baseline,tasks,deadline):
    import torch
    from peft import PeftModel
    w.seed(47);rng=random.Random(47);out=w.RUN/'grpo';out.mkdir(exist_ok=True)
    base,tok,model=load_policy(sft['path'])
    policy=MemoryPolicy(model,tok);policy.deadline=deadline-300
    opt=torch.optim.AdamW([p for p in model.parameters() if p.requires_grad],lr=2e-6)
    initial={n:p.detach().cpu().clone() for n,p in model.named_parameters() if p.requires_grad}
    reference_initial={n:p.detach().cpu().clone() for n,p in model.named_parameters() if '.reference.' in n}
    dev=[t for t in tasks if t['split']=='validation'];train=[t for t in tasks if t['split']=='train'];before=sft;best=sft;bestpath=sft['path'];start=time.monotonic();updates=0;groups=0;flat=0;stop='max_groups';checks=[]
    ranked=[]
    for t in train:
        qs=[quality(t,r,t['reference_indices']) for r in t['candidates']];ranked.append((sum(not q['success'] for q in qs)/len(qs),t,qs))
    ranked.sort(key=lambda x:(x[0],x[1]['id']));seen_tasks=set()
    try:
        for group in range(32):
            if time.monotonic()>deadline-300:raise TimeoutError('Reserve final eval')
            kind=('hard','repair','easy','hard','repair')[group%5]
            allowed=ranked[len(ranked)//2:] if kind=='hard' else ranked[:max(1,len(ranked)//2)] if kind=='easy' else ranked
            available=[x for x in allowed if x[1]['id'] not in seen_tasks]
            if not available:seen_tasks.clear();available=allowed
            _,t,qs=rng.choice(available);seen_tasks.add(t['id']);bad=[r for r,q in zip(t['candidates'],qs) if not q['success']];initial_rule=rng.choice(bad) if kind=='repair' and bad else None
            members=[]
            for _ in range(4):
                result,decisions=w.rollout(t,policy,initial_rule,True,efficiency=group>=8 and best['score100']>=sft['score100'] and best['successes']>=sft['successes'])
                members.append(dict(result=result,decisions=decisions))
            rv=torch.tensor([m['result']['reward']['value'] for m in members],dtype=torch.float64);span=float(rv.max()-rv.min());adv=(rv-rv.mean())/(rv.std(unbiased=False)+1e-6);lossvalue=0.;norm=0.;kls=[]
            if all(m['result']['success'] for m in members):adv*=.25
            if span>=.15:
                flat=0;model.set_adapter('reference')
                with torch.no_grad():
                    for m in members:
                        for d in m['decisions']:d['reference_logps']=policy.distribution(d['state'],d['options'],.6).detach().cpu().tolist()
                model.set_adapter('policy');opt.zero_grad();count=sum(len(m['decisions']) for m in members)
                for m,a in zip(members,adv.tolist()):
                    for d in m['decisions']:
                        lp=policy.distribution(d['state'],d['options'],.6);ref=torch.tensor(d['reference_logps'],device='cuda');kl=(lp.exp()*(lp-ref)).sum();ratio=(lp[d['index']]-d['old_logp']).exp()
                        loss=(-torch.minimum(ratio*a,ratio.clamp(.8,1.2)*a)+.04*kl)/count
                        if not torch.isfinite(loss):raise ValueError('Nonfinite GRPO')
                        loss.backward();lossvalue+=float(loss.detach());kls.append(float(kl.detach()))
                norm=float(torch.nn.utils.clip_grad_norm_([p for p in model.parameters() if p.requires_grad],1));opt.step();updates+=1
            else:flat+=1
            groups+=1;rec=dict(group=groups,kind=kind,task_id=t['id'],rewards=rv.tolist(),advantages=adv.tolist(),span=span,updated=span>=.15,loss=lossvalue,grad_norm=norm,mean_kl=sum(kls)/max(1,len(kls)),members=members,seconds=time.monotonic()-start)
            w.emit(out/'rollouts.jsonl',rec);print(json.dumps({k:v for k,v in rec.items() if k!='members'}),flush=True)
            if groups==4 or groups%8==0:
                stats=w.evaluate(dev,policy,'GRPO-'+str(groups),out/('development-'+str(groups)+'.jsonl'));checks.append(stats)
                cp=out/('group-'+str(groups));model.save_pretrained(cp,selected_adapters=['policy']);tok.save_pretrained(cp/'policy');torch.save(dict(optimizer=opt.state_dict(),group=groups,rng_python=rng.getstate(),rng_torch=torch.get_rng_state(),rng_cuda=torch.cuda.get_rng_state_all()),cp/'training_state.pt')
                if stats['unsafe_publications']>sft['unsafe_publications'] or stats['success_rate']+.05<sft['success_rate'] or stats['score100']+3<sft['score100']:stop='regression';break
                if w.better(stats)>w.better(best) and stats['successes']>=sft['successes']:best=stats;bestpath=str(cp/'policy')
                if len(checks)>=2 and w.better(checks[-1])<=w.better(checks[-2]):stop='no_improvement';break
            if flat>=8:stop='no_effective_variance';break
    except TimeoutError:stop='time_limit'
    delta=sum(float((p.detach().cpu().float()-initial[n].float()).abs().sum()) for n,p in model.named_parameters() if n in initial)
    reference_delta=sum(float((p.detach().cpu().float()-reference_initial[n].float()).abs().sum()) for n,p in model.named_parameters() if n in reference_initial)
    if reference_delta:raise ValueError('Reference adapter changed')
    peak=torch.cuda.max_memory_allocated()
    model.set_adapter('policy');model.save_pretrained(out/'last',selected_adapters=['policy']);tok.save_pretrained(out/'last/policy')
    # Always reload the actual delivery adapter. Do not label rollback as improvement.
    # Policy and the final differentiable tensors also own GPU storage.
    # Drop them before loading the selected model on a 24GB device.
    loss=lp=ref=ratio=kl=None
    train_tokens=dict(input_tokens=policy.inputs,action_tokens=policy.outputs,forward_calls=policy.calls)
    del policy,model,base,opt;__import__('gc').collect();torch.cuda.empty_cache();base,tok=w.load();model=PeftModel.from_pretrained(base,bestpath);model.eval();p=w.Policy(model,tok);p.deadline=deadline
    selected=w.evaluate(dev,p,'SFT+GRPO selected',out/'development-selected.jsonl')
    dump(out/'receipt.json',dict(groups=groups,updates=updates,parameter_absolute_delta=delta,reference_parameter_delta=reference_delta,peak_memory_bytes=peak,stop=stop,selected_adapter=bestpath,selected=selected,sft=sft,checks=checks,seconds=time.monotonic()-start,rolled_back_to_sft=bestpath==sft['path'],tokens=train_tokens))
    dump(w.RUN/'decision.json',dict(status='TRAINING_ENDED',grpo_started=True,baseline=baseline,sft=sft,grpo=selected,selected_adapter=bestpath,stop=stop))
