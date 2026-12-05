"""Bounded SFT/GRPO worker. Real HTML execution, local cached base weights."""
import os,json,time,random,math,sys
from copy import deepcopy
from pathlib import Path
from tools.realweb4_env import *
BASE='/data/project3-stage5/model';HIST='/data/project3-stage5/curriculum.v2/training.v1/adapter'
ROOT=Path(__file__).resolve().parents[1];EXP=ROOT/'experiment';RUN=ROOT/'run'
def read(p):return json.loads(Path(p).read_bytes())
def emit(p,r):
    with Path(p).open('a',encoding='utf8') as f:f.write(json.dumps(r,ensure_ascii=False)+chr(10));f.flush()
def load_tasks():
    tasks=read(EXP/'tasks.json')
    for t in tasks:
        for p in t['pages']:p['local_path']=str(ROOT/'html'/p['source_path'].rsplit('/',1)[-1])
    return tasks
def compact(state):
    s=deepcopy(state)
    # Tried rule strings duplicate long candidate exclusions; indexes preserve information.
    s['tried']=[i for i,r in enumerate(s['candidates']) if rulekey(r) in s['tried']]
    for field in ('execution','feedback'):
        if s[field] and 'dimensions' in s[field]:s[field]['dimensions']={k:round(v,3) for k,v in s[field]['dimensions'].items()}
    return s
class Policy:
    def __init__(self,model,tok):self.model=model;self.tok=tok;self.inputs=0;self.outputs=0;self.calls=0;self.deadline=float('inf')
    def encode(self,state,a):
        prefix=self.tok.apply_chat_template(messages(compact(state)),tokenize=False,add_generation_prompt=True,enable_thinking=False)
        answer=json.dumps(a,sort_keys=True,separators=(',',':'));p=self.tok(prefix,add_special_tokens=False)['input_ids'];ids=self.tok(prefix+answer,add_special_tokens=False)['input_ids']
        if ids[:len(p)]!=p:raise ValueError('token boundary')
        if len(ids)>4096:raise ValueError('context overflow')
        return ids,len(p)
    def score(self,state,a):
        import torch
        if time.monotonic()>self.deadline:raise TimeoutError('GPU time cap')
        ids,start=self.encode(state,a);self.inputs+=start;self.outputs+=len(ids)-start;self.calls+=1
        # Only action tokens enter the score/loss. Avoid materializing vocabulary
        # logits for the long, masked DOM prefix; the transformer context is intact.
        x=torch.tensor([ids],device='cuda');logits=self.model(input_ids=x,use_cache=False,logits_to_keep=len(ids)-start+1).logits[:,:-1].float()
        return torch.log_softmax(logits,-1).gather(-1,x[:,start:,None]).squeeze(-1).mean()
    def distribution(self,s,opts,temp=.6):
        import torch
        if not torch.is_grad_enabled():
            # A distribution shares exactly one prompt. Reuse its KV prefix;
            # suffixes are independent and the cache is cropped after each one.
            if time.monotonic()>self.deadline:raise TimeoutError('GPU time cap')
            encoded=[self.encode(s,a) for a in opts];prefix=encoded[0][0][:encoded[0][1]]
            if any(ids[:start]!=prefix for ids,start in encoded):raise ValueError('Unequal shared prefix')
            x=torch.tensor([prefix],device='cuda')
            first=self.model(input_ids=x,use_cache=True,logits_to_keep=1)
            cache=first.past_key_values;values=[]
            for ids,start in encoded:
                if time.monotonic()>self.deadline:raise TimeoutError('GPU time cap')
                suffix=ids[start:];self.inputs+=start;self.outputs+=len(suffix);self.calls+=1
                z=first.logits[:,-1:].float()
                if len(suffix)>1:
                    rest=self.model(input_ids=torch.tensor([suffix[:-1]],device='cuda'),past_key_values=cache,use_cache=True).logits.float()
                    z=torch.cat([z,rest],dim=1);cache.crop(len(prefix))
                target=torch.tensor([suffix],device='cuda')
                values.append(torch.log_softmax(z,-1).gather(-1,target[:,:,None]).squeeze(-1).mean())
            return torch.log_softmax(torch.stack(values)/temp,0)
        return torch.log_softmax(torch.stack([self.score(s,a) for a in opts])/temp,0)
    def pick(self,s,sample=False):
        import torch
        opts=proposals(s)
        with torch.no_grad():lp=self.distribution(s,opts)
        i=int(torch.multinomial(lp.exp(),1)) if sample else int(lp.argmax())
        ids,start=self.encode(s,opts[i]);return opts[i],dict(options=opts,index=i,old_logp=float(lp[i]),prompt_tokens=start,output_tokens=len(ids)-start)
def rollout(task,policy,initial=None):
    e=Episode(task,initial)
    while not e.done:
        a,m=policy.pick(e.state);e.step(a,m['output_tokens'])
    return e.result()
def summary(rows):
    n=len(rows);ok=[r for r in rows if r['success']]
    return dict(episodes=n,success_rate=sum(r['success'] for r in rows)/max(1,n),unsafe_publications=sum(r['unsafe_publication'] for r in rows),mean_steps=sum(r['search_steps'] for r in rows)/max(1,n),successful_mean_steps=sum(r['search_steps'] for r in ok)/len(ok) if ok else None,mean_quality=sum(sum(r['quality']['dimensions'].values())/5 for r in rows)/max(1,n),invalid_actions=sum(r['invalid_actions'] for r in rows))
def evaluate(tasks,policy,out):
    rows=[]
    for t in tasks:
        r=rollout(t,policy);rows.append(r);emit(out,r)
    stats=summary(rows)
    manifest=read(EXP/'manifest.json')
    full=manifest.get('fixed_development_clusters',len(rows))
    if full<len(rows):raise ValueError('Development denominator smaller than scored cohort')
    stats['scored_episodes']=len(rows);stats['fixed_development_clusters']=full
    stats['development_scoring_coverage']=len(rows)/max(1,full)
    stats['scored_success_rate']=stats['success_rate']
    stats['success_rate']=sum(r['success'] for r in rows)/max(1,full)
    stats['unscored_cluster_ids']=manifest.get('development_unscored_ids',[])
    stats['success_denominator']='full expanded cohort; unscored is not demonstrated success'
    # Missing silver is unknown semantic quality, not a fabricated zero score.
    if 'score100' in stats:
        stats['scored_quality_score100']=stats['score100']
        stats['coverage_adjusted_score100']=stats['score100']*len(rows)/max(1,full)
    return stats
def load_base():
    import torch
    from transformers import AutoTokenizer,AutoModelForCausalLM
    tok=AutoTokenizer.from_pretrained(BASE,local_files_only=True);tok.pad_token=tok.eos_token
    model=AutoModelForCausalLM.from_pretrained(BASE,local_files_only=True,torch_dtype=torch.bfloat16,attn_implementation='sdpa').cuda();model.config.use_cache=False
    return model,tok
def sft():
    import torch
    from peft import LoraConfig,get_peft_model
    from transformers import set_seed
    set_seed(17);random.seed(17);RUN.mkdir(exist_ok=True);out=RUN/'sft'
    if out.exists():raise ValueError('SFT output exists')
    out.mkdir();tasks=load_tasks();dev=[t for t in tasks if t['split']=='validation'];train=[json.loads(x) for x in (EXP/'train.jsonl').read_text(encoding='utf8').splitlines()]
    job_start=time.monotonic();model,tok=load_base();model.eval()
    base_policy=Policy(model,tok)
    base_stats=evaluate(dev,base_policy,out/'development-base.jsonl')
    dump(out/'base_summary.json',dict(summary=base_stats,seconds=time.monotonic()-job_start,input_tokens_scored=base_policy.inputs,output_tokens_scored=base_policy.outputs))
    model=get_peft_model(model,LoraConfig(r=16,lora_alpha=32,lora_dropout=.05,target_modules=['q_proj','k_proj','v_proj','o_proj'],task_type='CAUSAL_LM'))
    model.enable_input_require_grads();model.gradient_checkpointing_enable(gradient_checkpointing_kwargs={'use_reentrant':False});policy=Policy(model,tok)
    # Inputs are compacted identically in training and inference.
    encoded=[];quarantine=[]
    for row in train:
        state=json.loads(row['messages'][1]['content']);a=json.loads(row['messages'][-1]['content'])
        try:ids,start=policy.encode(state,a);encoded.append((ids,start))
        except ValueError:quarantine.append(dict(task_id=row['task_id'],reason='overlength'))
    dump(out/'encoding.json',dict(accepted=len(encoded),quarantine=quarantine))
    if len(encoded)<800:raise ValueError('Fewer than 800 encodable SFT samples')
    opt=torch.optim.AdamW([p for p in model.parameters() if p.requires_grad],lr=2e-4)
    initial={n:p.detach().cpu().clone() for n,p in model.named_parameters() if p.requires_grad}
    start=time.monotonic();deadline=start+3600;best=None;history=[];step=0;smoke=[]
    # Three steps are part of the 200-step allowance and logged as smoke.
    for next_step in range(1,201):
        # Reserve enough time for one full fixed-cohort validation and safe saving.
        if time.monotonic()>=deadline-600:break
        step=next_step
        model.train();opt.zero_grad();lossval=0.
        for _ in range(4):
            ids,n=random.choice(encoded);x=torch.tensor([ids],device='cuda');labels=x.clone();labels[:,:n]=-100
            loss=model(input_ids=x,labels=labels,use_cache=False).loss/4
            if not torch.isfinite(loss):raise RuntimeError('nonfinite SFT loss')
            loss.backward();lossval+=float(loss.detach())
        norm=float(torch.nn.utils.clip_grad_norm_(model.parameters(),1));opt.step()
        rec=dict(step=step,loss=lossval,grad_norm=norm,elapsed_seconds=time.monotonic()-start)
        emit(out/'loss.jsonl',rec)
        if step<=3:smoke.append(rec)
        if step%25==0:print(json.dumps(dict(stage='sft',**rec)),flush=True)
        if step%100==0 or step==200:
            cp=out/('checkpoint-'+str(step));model.save_pretrained(cp);tok.save_pretrained(cp);model.eval()
            # Full fixed development cohort, never quality-filtered for checkpoint selection.
            stats=evaluate(dev,policy,out/('development-'+str(step)+'.jsonl'));stats.update(step=step,path=str(cp));history.append(stats)
            key=(-stats['unsafe_publications'],stats['success_rate'],-(stats['successful_mean_steps'] or 100))
            if best is None or key>best[0]:best=(key,stats)
            print(json.dumps(dict(stage='sft_development',**stats)),flush=True)
    if best is None or history[-1]['step']!=step:
        cp=out/('checkpoint-'+str(step));model.save_pretrained(cp);tok.save_pretrained(cp);model.eval();stats=evaluate(dev,policy,out/'development-final.jsonl');stats.update(step=step,path=str(cp));history.append(stats)
        key=(-stats['unsafe_publications'],stats['success_rate'],-(stats['successful_mean_steps'] or 100))
        if best is None or key>best[0]:best=(key,stats)
    delta=sum(float((p.detach().cpu().float()-initial[n].float()).abs().sum()) for n,p in model.named_parameters() if n in initial)
    dump(out/'receipt.json',dict(actual_steps=step,wall_seconds=time.monotonic()-start,parameter_absolute_delta=delta,real_parameter_update=delta>0,best=best[1],history=history,smoke=smoke,encoded_samples=len(encoded),api_calls=0,input_tokens_scored=policy.inputs,output_tokens_scored=policy.outputs))
def grpo():
    import torch
    from transformers import set_seed
    from peft import PeftModel
    set_seed(47);rng=random.Random(47);out=RUN/'grpo'
    if out.exists():raise ValueError('GRPO output exists')
    out.mkdir();assert read(EXP/'reward_audit.json')['passed'];tasks=load_tasks();train=[t for t in tasks if t['split']=='train'];dev=[t for t in tasks if t['split']=='validation']
    cp=read(RUN/'sft/receipt.json')['best']['path'];base,tok=load_base();model=PeftModel.from_pretrained(base,cp,is_trainable=True,adapter_name='policy',local_files_only=True);model.load_adapter(cp,adapter_name='reference',is_trainable=False,local_files_only=True);model.set_adapter('policy');model.eval();model.enable_input_require_grads();model.gradient_checkpointing_enable(gradient_checkpointing_kwargs={'use_reentrant':False})
    policy=Policy(model,tok);initial={n:p.detach().cpu().clone() for n,p in model.named_parameters() if p.requires_grad};opt=torch.optim.AdamW([p for p in model.parameters() if p.requires_grad],lr=5e-6)
    start=time.monotonic();before=evaluate(dev,policy,out/'development-before.jsonl');policy.deadline=start+3600;safe=out/'safe';model.save_pretrained(safe,selected_adapters=['policy']);groups=0;updates=0;nondeg=0;stop='max_groups';last=before;bestpath=str(safe/'policy')
    try:
        for group in range(16):
            curriculum=('hard','repair','easy','hard','repair')[group%5]
            # Training-only mining. Hidden metrics choose tasks/starts, never Actor inputs.
            ranked=[]
            for task0 in train:
                qs=[quality(task0,r,task0['reference_indices']) for r in task0['candidates']]
                if not any(q['success'] for q in qs):continue
                hardness=sum(not q['success'] for q in qs)/max(1,len(qs))
                ranked.append((hardness,task0,qs))
            if not ranked:stop='no_publishable_training_tasks';break
            ranked.sort(key=lambda x:(x[0],x[1]['id']))
            eligible=ranked[len(ranked)//2:] if curriculum=='hard' else ranked[:max(1,len(ranked)//2)] if curriculum=='easy' else ranked
            _,task,taskqs=rng.choice(eligible);members=[]
            bad=[r for r,q in zip(task['candidates'],taskqs) if not q['success']]
            # Group members must start from the SAME task and SAME initial rule.
            initial_rule=rng.choice(bad) if curriculum=='repair' and bad else None
            for _ in range(4):
                e=Episode(task,deepcopy(initial_rule));decisions=[]
                while not e.done:
                    a,m=policy.pick(e.state,True);decisions.append(dict(state=deepcopy(e.state),**m));e.step(a,m['output_tokens'])
                members.append(dict(result=e.result(),decisions=decisions))
            rv=torch.tensor([m['result']['reward']['value'] for m in members],dtype=torch.float64);sd=float(rv.std(unbiased=False));adv=(rv-rv.mean())/(sd+1e-6)
            all_correct=all(m['result']['success'] for m in members)
            if all_correct:adv=adv*.25
            model.set_adapter('reference')
            with torch.no_grad():
                for m in members:
                    for d in m['decisions']:d['reference_logp']=float(policy.distribution(d['state'],d['options'])[d['index']])
            model.set_adapter('policy');losses=[]
            if float(rv.max()-rv.min())>=.15:
                nondeg+=1;count=sum(len(m['decisions']) for m in members)
                for _ in range(1):
                    opt.zero_grad();total=0.
                    for m,a in zip(members,adv.tolist()):
                        for d in m['decisions']:
                            # Exact categorical normalization; options scored serially for 24GB VRAM.
                            # Exact two-pass categorical gradient. Retain one model graph at a time.
                            with torch.no_grad():scores=torch.stack([policy.score(d['state'],a) for a in d['options']])
                            leaves=scores.detach().requires_grad_(True)
                            lp=torch.log_softmax(leaves/.6,0)[d['index']];ratio=(lp-d['old_logp']).exp();diff=d['reference_logp']-lp;kl=diff.exp()-diff-1
                            loss=(-torch.minimum(ratio*a,ratio.clamp(.8,1.2)*a)+.04*kl)/count
                            if not torch.isfinite(loss):raise RuntimeError('nonfinite GRPO loss')
                            coefficients=torch.autograd.grad(loss,leaves)[0].detach()
                            for option,coefficient in zip(d['options'],coefficients):
                                if float(coefficient)!=0:(policy.score(d['state'],option)*coefficient).backward()
                            total+=float(loss.detach())
                    norm=float(torch.nn.utils.clip_grad_norm_([p for p in model.parameters() if p.requires_grad],1));opt.step();updates+=1;losses.append(dict(loss=total,grad_norm=norm))
            groups+=1;record=dict(group=groups,curriculum=curriculum,task_id=task['id'],rewards=rv.tolist(),advantages=adv.tolist(),degenerate=float(rv.max()-rv.min())<.15,losses=losses,elapsed_seconds=time.monotonic()-start,members=members);emit(out/'rollouts.jsonl',record);print(json.dumps({k:v for k,v in record.items() if k!='members'}),flush=True)
            if groups%4==0:
                stats=evaluate(dev,policy,out/('development-'+str(groups)+'.jsonl'));last=stats
                if stats['unsafe_publications']>before['unsafe_publications'] or stats['success_rate']+0.05<before['success_rate'] or stats.get('score100',0)+5<before.get('score100',0):stop='regression_stop';break
                safe=out/('safe-'+str(groups));model.save_pretrained(safe,selected_adapters=['policy']);tok.save_pretrained(safe/'policy');bestpath=str(safe/'policy')
                if groups==16 and nondeg==0:stop='no_reward_variance';break
    except TimeoutError:stop='time_cap'
    delta=sum(float((p.detach().cpu().float()-initial[n].float()).abs().sum()) for n,p in model.named_parameters() if n in initial)
    model.save_pretrained(out/'last',selected_adapters=['policy']);tok.save_pretrained(out/'last/policy')
    dump(out/'receipt.json',dict(groups=groups,optimizer_steps=updates,nondegenerate_groups=nondeg,parameter_absolute_delta=delta,real_parameter_update=delta>0,wall_seconds=time.monotonic()-start,before=before,last_development=last,selected_adapter=bestpath,stop_reason=stop,input_tokens_scored=policy.inputs,output_tokens_scored=policy.outputs,api_calls=0,policy='categorical likelihood of bounded JSON proposals',reward='programmatic silver; not human-calibrated semantic reward'))
if __name__=='__main__':
    globals()[sys.argv[1]]()
