"""Qwen3-8B action-ID conditional SFT and categorical GRPO."""
import os,json,time,random,math,sys
from pathlib import Path
from copy import deepcopy
from tools import realweb4_core as old
from tools import realweb4_worker as loader
from tools.realweb5_common import *
from tools.realweb4_env import quality,dump,sha
from tools.realweb4_score import model_score
ROOT=Path(__file__).resolve().parents[1];EXP=ROOT/'experiment5';RUN=ROOT/'run5'
def read(p):return json.loads(Path(p).read_bytes())
def emit(p,r):
    p=Path(p);p.parent.mkdir(exist_ok=True,parents=True)
    with p.open('a',encoding='utf8') as f:f.write(json.dumps(r,ensure_ascii=False)+chr(10));f.flush()
def metrics(name,rs,full):
    ok=[r for r in rs if r['success']];n=max(1,len(rs))
    return dict(method=name,score100=sum(model_score(r) for r in rs)/n,successes=len(ok),fixed_clusters=full,scored_clusters=len(rs),
        success_rate=len(ok)/full,scored_success_rate=len(ok)/n,mean_steps=sum(r['search_steps'] for r in rs)/n,
        successful_mean_steps=sum(r['search_steps'] for r in ok)/len(ok) if ok else None,
        fallback_rate=sum(not r['published'] for r in rs)/n,unsafe_publications=sum(r['unsafe_publication'] for r in rs))
def supervised_action(e,target):
    s=e.state
    if s['validation'] is not None:return action('stop_and_publish',decision='publish' if all(s['validation'].values()) else 'reject')
    if s['rule'] is None:return action('revise_rule',rule=target)
    if s['execution'] is None:
        extra=[x for x in s['rule']['exclude_xpaths'] if x not in target['exclude_xpaths']]
        missing=[x for x in target['exclude_xpaths'] if x not in s['rule']['exclude_xpaths']]
        if s['rule']['container_xpath']==target['container_xpath'] and extra:return action('remove_exclusion',xpath=extra[0])
        if s['rule']['container_xpath']==target['container_xpath'] and missing:return action('add_exclusion',xpath=missing[0])
        return action('run_rule',tool='execute_reference')
    if s['feedback'] is None:return action('inspect_feedback')
    if s['feedback']['passed']:return action('run_rule',tool='registry_validation')
    return action('revise_rule',rule=target) if s['repairs']<2 else action('stop_and_publish',decision='reject')
def tasks():
    ts=read(EXP/'tasks.json')
    for t in ts:
        for p in t['pages']:p['local_path']=str(ROOT/'html'/p['source_path'].rsplit('/',1)[-1])
    return ts
def load():
    loader.ROOT=ROOT
    return loader.load_base()
class Policy:
    def __init__(self,model,tok):
        self.model=model;self.tok=tok;self.inputs=0;self.outputs=0;self.calls=0;self.deadline=float('inf')
        self.labels=[tok.encode(x,add_special_tokens=False) for x in LETTERS]
        if any(len(x)!=1 for x in self.labels) or len({x[0] for x in self.labels})!=len(self.labels):raise ValueError('Nonunique/single token IDs')
    def encode(self,state,opts):
        ids=self.tok.apply_chat_template(prompt(state,opts),tokenize=True,add_generation_prompt=True,enable_thinking=False)
        if len(ids)>4096:raise ValueError('Context overflow; never truncate target')
        return ids
    def distribution(self,state,opts,temp=1.):
        import torch
        if time.monotonic()>self.deadline:raise TimeoutError('GPU allocation expired')
        ids=self.encode(state,opts);self.inputs+=len(ids);self.calls+=1
        z=self.model(input_ids=torch.tensor([ids],device='cuda'),use_cache=False,logits_to_keep=1).logits[0,-1].float()
        indices=torch.tensor([x[0] for x in self.labels[:len(opts)]],device='cuda')
        return torch.log_softmax(z[indices]/temp,0)
    def pick(self,state,sample=False):
        import torch
        opts=menu(state)
        with torch.no_grad():lp=self.distribution(state,opts,.6 if sample else 1.)
        i=int(torch.multinomial(lp.exp(),1)) if sample else int(lp.argmax());self.outputs+=1
        return opts[i],dict(options=opts,index=i,old_logp=float(lp[i]))
def rollout(t,p,initial=None,sample=False,efficiency=False):
    e=Episode(t,deepcopy(initial));e.efficiency_reward=efficiency;ds=[]
    while not e.done:
        a,d=p.pick(e.state,sample);ds.append(dict(state=deepcopy(e.state),**d));e.step(a,1)
    return e.result(),ds
def evaluate(ts,p,name,out):
    rs=[]
    for t in ts:
        r,_=rollout(t,p);rs.append(r);emit(out,r)
    result=metrics(name,rs,read(EXP/'manifest.json')['fixed_development_clusters']);return result
def better(m):return (-m['unsafe_publications'],m['score100'],m['successes'],-(m['successful_mean_steps'] or 100))
def eligible(m,b):return m['unsafe_publications']<=b['unsafe_publications'] and m['score100']+1e-6>=b['score100'] and m['successes']>=b['successes'] and (m['score100']>=b['score100']+2 or m['successes']>=b['successes']+1)
def adapter(base):
    from peft import LoraConfig,get_peft_model
    m=get_peft_model(base,LoraConfig(r=16,lora_alpha=32,lora_dropout=.05,target_modules=['q_proj','k_proj','v_proj','o_proj'],task_type='CAUSAL_LM'))
    m.enable_input_require_grads();m.gradient_checkpointing_enable(gradient_checkpointing_kwargs={'use_reentrant':False});return m
def target_loss(p,r):
    import torch
    opts=menu(r['state']);ii=[i for i,a in enumerate(opts) if a in r['targets']]
    if not ii:raise ValueError('No legal supervised target')
    return -torch.logsumexp(p.distribution(r['state'],opts)[ii],0)
def seed(n):
    from transformers import set_seed
    set_seed(n);random.seed(n)
def save(model,tok,opt,path,extra):
    import torch
    path.mkdir(exist_ok=True,parents=True);model.save_pretrained(path);tok.save_pretrained(path)
    if opt is not None:torch.save(dict(optimizer=opt.state_dict(),rng_python=random.getstate(),rng_torch=torch.get_rng_state(),rng_cuda=torch.cuda.get_rng_state_all(),**extra),path/'training_state.pt')
def smoke():
    import torch
    seed(17);RUN.mkdir(exist_ok=True);base,tok=load();model=adapter(base);p=Policy(model,tok)
    rows=[json.loads(x) for x in (EXP/'train.jsonl').read_text(encoding='utf8').splitlines()]
    valid=[];quarantine=[]
    for r in rows:
        try:p.encode(r['state'],menu(r['state']));valid.append(r)
        except ValueError:quarantine.append(r['id'])
    if quarantine:raise ValueError('Context overflow; compress before training')
    start=time.monotonic();opt=torch.optim.AdamW([v for v in model.parameters() if v.requires_grad],lr=5e-5);initial={n:v.detach().cpu().clone() for n,v in model.named_parameters() if v.requires_grad}
    losses=[];norms=[]
    for step in range(3):
        model.train();opt.zero_grad();loss=target_loss(p,valid[step]);loss.backward();norms.append(float(torch.nn.utils.clip_grad_norm_(model.parameters(),1)));opt.step();losses.append(float(loss.detach()))
    seconds=time.monotonic()-start;delta=sum(float((v.detach().cpu()-initial[n]).abs().sum()) for n,v in model.named_parameters() if n in initial)
    model.eval();fixture=valid[0];before=float(target_loss(p,fixture).detach())
    for i in range(12):
        opt.zero_grad();l=target_loss(p,fixture);l.backward();opt.step()
    after=float(target_loss(p,fixture).detach())
    if not delta>0 or not after<before:raise ValueError('No learnable action ranking')
    dump(RUN/'smoke.json',dict(passed=True,delta=delta,losses=losses,grad_norms=norms,seconds_per_microbatch=seconds/3,accepted=len(valid),quarantine=quarantine,fixture_loss_before=before,fixture_loss_after=after,peak_memory_bytes=torch.cuda.max_memory_allocated(),labels=p.labels,formal_training=False))
    print(read(RUN/'smoke.json'),flush=True)
def run_sft(lr,epochs,name,dev,base_stats,deadline):
    import torch
    seed(17);base,tok=load();model=adapter(base);policy=Policy(model,tok);policy.deadline=deadline;model.eval()
    rows=[json.loads(x) for x in (EXP/'train.jsonl').read_text(encoding='utf8').splitlines()];out=RUN/name;out.mkdir(exist_ok=True)
    if (out/'receipt.json').exists():return read(out/'receipt.json')
    opt=torch.optim.AdamW([v for v in model.parameters() if v.requires_grad],lr=lr)
    initial={n:v.detach().cpu().clone() for n,v in model.named_parameters() if v.requires_grad}
    total=sum(math.ceil((len(rows) if ep+1<=epochs else math.ceil(len(rows)*(epochs-ep)))/4) for ep in range(math.ceil(epochs)))
    warmup=max(1,int(.05*total));history=[];best=None;seen=set();step=0;bad=0;start=time.monotonic();stop='epochs_completed';ep=0;next_cursor=0
    try:
        for ep in range(math.ceil(epochs)):
            order=epoch_order(rows,17,ep);limit=len(order) if ep+1<=epochs else math.ceil(len(order)*(epochs-ep));order=order[:limit]
            for cursor in range(0,len(order),4):
                if time.monotonic()>deadline-150:raise TimeoutError('Reserve eval/save')
                batch=order[cursor:cursor+4];model.train();opt.zero_grad();val=0.
                for j in batch:
                    r=deepcopy(rows[j]);opts=menu(r['state']);loss=target_loss(policy,r)/len(batch)
                    if not torch.isfinite(loss):raise ValueError('Nonfinite SFT')
                    loss.backward();val+=float(loss.detach());seen.add(j)
                scale=min(1.,(step+1)/warmup)*(.5*(1+math.cos(math.pi*max(0,step-warmup)/max(1,total-warmup))))
                for group in opt.param_groups:group['lr']=lr*scale
                norm=float(torch.nn.utils.clip_grad_norm_(model.parameters(),1));opt.step();step+=1
                next_cursor=cursor+len(batch)
                emit(out/'loss.jsonl',dict(step=step,epoch=ep,cursor=cursor+len(batch),loss=val,grad_norm=norm,lr=lr*scale,unique_samples=len(seen),seconds=time.monotonic()-start))
                if step%25==0:print(json.dumps(dict(stage=name,step=step,epoch=ep,loss=val,coverage=len(seen)/len(rows))),flush=True)
            model.eval();stats=evaluate(dev,policy,name,out/('development-'+str(ep+1)+'.jsonl'));cp=out/('epoch-'+str(ep+1));save(model,tok,opt,cp,dict(epoch=ep+1,step=step,scheduler_step=step,sample_cursor=len(order)))
            stats.update(path=str(cp),epoch=ep+1,step=step);history.append(stats)
            if best is None or better(stats)>better(best):best=stats;bad=0
            else:bad+=1
            emit(out/'evaluations.jsonl',stats);print(json.dumps(dict(stage=name,development=stats)),flush=True)
            if stats['unsafe_publications']>base_stats['unsafe_publications'] or bad>=2:stop='regression_or_no_improvement';break
    except TimeoutError:stop='time_limit_partial'
    cp=out/'last';save(model,tok,opt,cp,dict(step=step,epoch=ep,sample_cursor=next_cursor,seen_indices=sorted(seen),scheduler_step=step,total_scheduler_steps=total,lr=lr,partial=stop=='time_limit_partial'))
    delta=sum(float((v.detach().cpu().float()-initial[n].float()).abs().sum()) for n,v in model.named_parameters() if n in initial)
    receipt=dict(name=name,lr=lr,steps=step,unique_samples=len(seen),total_samples=len(rows),history=history,best=best,parameter_absolute_delta=delta,stop=stop,seconds=time.monotonic()-start,input_tokens=policy.inputs,output_tokens=policy.outputs)
    dump(out/'receipt.json',receipt)
    del model,base,opt,policy;__import__('gc').collect();torch.cuda.empty_cache();return receipt
def main():
    import torch
    RUN.mkdir(exist_ok=True);deadline=time.monotonic()+int(os.environ.get('V5_RUN_SECONDS','7200'))
    ts=tasks();dev=[t for t in ts if t['split']=='validation'];seed(17)
    base,tok=load();base.eval();p=Policy(base,tok);p.deadline=deadline;start=time.monotonic()
    baseline=evaluate(dev,p,'Qwen3-8B base',RUN/'development-base.jsonl');dump(RUN/'baseline.json',dict(metrics=baseline,seconds=time.monotonic()-start,tokens=p.inputs))
    # Training-only on-policy mistakes, with executable silver correction labels.
    samples=[json.loads(x) for x in (EXP/'train.jsonl').read_text(encoding='utf8').splitlines()];seen={r['id'] for r in samples};added=0
    for t in [t for t in ts if t['split']=='train']:
        targets=[r for r in t['candidates'] if quality(t,r,t['reference_indices'])['success'] and quality(t,r)['success']]
        if not targets:continue
        _,ds=rollout(t,p)
        for d in ds:
            e=Episode(t);e.state=deepcopy(d['state']);a=supervised_action(e,targets[0]);opts=menu(e.state)
            if a not in opts:continue
            ident=digest([t['id'],e.state])
            if ident not in seen:samples.append(dict(id=ident,task_id=t['id'],site_id=t['site_id'],state=e.state,targets=[a],source='train-only base-policy visited state, executable Teacher-silver correction'));seen.add(ident);added+=1
    (EXP/'train.jsonl').write_text(''.join(json.dumps(r,ensure_ascii=False)+chr(10) for r in samples),encoding='utf8');dump(RUN/'onpolicy_data.json',dict(added=added,total=len(samples),train_only=True,sha256=sha((EXP/'train.jsonl').read_bytes())))
    del base,p;__import__('gc').collect();torch.cuda.empty_cache()
    screens=[]
    for lr in (2e-5,5e-5):screens.append(run_sft(lr,.5,'screen-'+str(lr),dev,baseline,deadline))
    candidates=[r for r in screens if r['best']]
    if not candidates:dump(RUN/'decision.json',dict(status='SFT_SCREEN_INCOMPLETE',grpo_started=False));return
    winner=max(candidates,key=lambda r:better(r['best']))
    if winner['best']['score100']<baseline['score100']-3 or winner['best']['successes']<baseline['successes']-1:
        dump(RUN/'decision.json',dict(status='SFT_SCREEN_REGRESSION',grpo_started=False,baseline=baseline,screens=screens));return
    formal=run_sft(winner['lr'],3.,'sft',dev,baseline,deadline)
    if not formal['best'] or not eligible(formal['best'],baseline):
        dump(RUN/'decision.json',dict(status='SFT_GATE_NOT_PASSED',grpo_started=False,baseline=baseline,sft=formal));return
    from tools.realweb5_grpo import train
    train(formal['best'],baseline,ts,deadline)
if __name__=='__main__':
    if len(sys.argv)>1 and sys.argv[1]=='smoke':smoke()
    else:main()
