"""Independent cluster adapters; held-page selection, real rollouts, local Teacher bridge."""
import json,time,random,math,gc,traceback,hashlib
from pathlib import Path
from copy import deepcopy
from tools import realweb10_protocol as protocol
from tools import realweb8_protocol as score
from tools import realweb7_grpo as memory
from tools import realweb5_common as common
from tools.realweb4_env import dump,action,rulekey
ROOT=Path(__file__).resolve().parents[1];EXP=ROOT/'experiment15';RUN=ROOT/'run15'
original_quality=score.quality
class Policy(memory.MemoryPolicy):
    def distribution(self,state,opts,temp=1.):
        import torch
        if len(opts)==1:return torch.zeros(1,device=next(self.model.parameters()).device)
        return super().distribution(state,opts,temp)

def quality(t,r,indices=None):return original_quality(t,r,t.get('evaluation_indices') if indices is None else indices)
def view(t,kind):
    p=t['adaptation_partition'];refs=p['representatives'];chosen=p['adapt'] if kind=='adapt' else refs+p[kind]
    out={k:deepcopy(v) for k,v in t.items() if k not in ('pages','quality8','quality_precomputed','_cache8','adaptation_partition')}
    out['pages']=[deepcopy(t['pages'][i]) for i in chosen];out['reference_indices']=list(range(len(refs)))
    out['evaluation_indices']=list(range(len(chosen))) if kind=='adapt' else list(range(len(refs),len(chosen)))
    for page in out['pages']:page['local_path']=str(ROOT/'html'/page['source_path'].rsplit('/',1)[-1])
    return out

def teacher_action(e):
    s=e.state;opts=common.menu(s)
    if s['validation'] is not None:return next((a for a in opts if a==action('stop_and_publish',decision='publish')),action('stop_and_publish',decision='reject'))
    edits=[a for a in opts if a['action']=='revise_rule']
    if edits:
        # Adaptation pages only. This answer is supervision, never Actor input.
        return max(edits,key=lambda a:(-quality(e.task,a['params']['rule'])['severe_rate'],quality(e.task,a['params']['rule'])['score100']))
    return next((a for a in opts if a['action']!='stop_and_publish'),action('stop_and_publish',decision='reject'))

def supervision(w,t):
    rows=[];seen=set()
    starts=[None]+t['candidates'][:3]
    for start in starts:
        e=w.Episode(t,deepcopy(start))
        while not e.done:
            s=deepcopy(e.state);opts=w.menu(s);a=teacher_action(e)
            ident=hashlib.sha256(common.key(s).encode()).hexdigest()
            if len(opts)>1 and ident not in seen:rows.append(dict(id=ident,state=s,targets=[a]));seen.add(ident)
            e.step(a,1)
    return rows

def rank(r):return (-r['quality']['severe_rate'],r['quality']['score100'],-r['search_steps'])
def snapshot(m):return {n:v.detach().cpu().clone() for n,v in m.named_parameters() if '.default.' in n and 'lora_' in n}
def restore(m,x):
    import torch
    m.set_adapter('default')
    with torch.no_grad():
        for n,v in m.named_parameters():
            if n in x:v.copy_(x[n].to(v.device))
    for n,v in m.named_parameters():v.requires_grad_(n in x)
def delta(m,x):return sum(float((v.detach().float().cpu()-x[n].float()).abs().sum()) for n,v in m.named_parameters() if n in x)
def set_reference(m,x):
    import torch
    with torch.no_grad():
        for n,v in m.named_parameters():
            key=n.replace('.reference.','.default.')
            if '.reference.' in n and key in x:v.copy_(x[key].to(v.device))
def activate(m,name):
    m.set_adapter(name)
    for n,v in m.named_parameters():v.requires_grad_(name=='default' and '.default.' in n and 'lora_' in n)
def infer(w,t,p):
    import torch
    with torch.no_grad():r,ds=w.rollout(t,p)
    return r,ds

def supervised(w,m,p,rows,c,out,reference=None):
    import torch
    if not rows:return dict(updates=0,parameter_delta=0,reason='no_accepted_labels')
    initial=snapshot(m);params=[v for v in m.parameters() if v.requires_grad];opt=torch.optim.AdamW(params,lr=c['lr']);updates=0;seen=set()
    for epoch in range(c['epochs']):
        order=list(range(len(rows)));random.Random(117+epoch).shuffle(order)
        for pos in range(0,len(order),c['accumulation']):
            if updates>=c.get('max_updates',c.get('max_updates_per_round',999)):break
            if time.monotonic()>p.deadline-120:raise TimeoutError('GPU time budget')
            opt.zero_grad();batch=order[pos:pos+c['accumulation']];lossvalue=0
            for i in batch:
                row=rows[i];opts=w.menu(row['state']);idx=[j for j,a in enumerate(opts) if a in row['targets']]
                if not idx:raise ValueError('Illegal supervised action')
                ref=None
                if reference is not None:
                    activate(m,'reference')
                    with torch.no_grad():ref=p.distribution(row['state'],opts).detach()
                    activate(m,'default')
                lp=p.distribution(row['state'],opts);loss=-torch.logsumexp(lp[idx],0)
                if ref is not None:loss=loss+.04*(lp.exp()*(lp-ref)).sum()
                loss=loss/len(batch)
                if not torch.isfinite(loss):raise ValueError('Nonfinite supervised loss')
                loss.backward();lossvalue+=float(loss.detach());seen.add(row['id'])
            norm=float(torch.nn.utils.clip_grad_norm_(params,1));opt.step();updates+=1
            w.emit(out/'loss.jsonl',dict(step=updates,epoch=epoch+1,loss=lossvalue,grad_norm=norm,unique_states=len(seen)))
        if updates>=c.get('max_updates',c.get('max_updates_per_round',999)):break
    receipt=dict(updates=updates,parameter_delta=delta(m,initial),unique_states=len(seen),total_states=len(rows));dump(out/'receipt.json',receipt)
    del opt;gc.collect();torch.cuda.empty_cache();return receipt

def grpo(w,m,p,t,c,out):
    import torch
    initial=snapshot(m);set_reference(m,initial);activate(m,'default');params=[v for v in m.parameters() if v.requires_grad];opt=torch.optim.AdamW(params,lr=c['lr']);updates=0
    for group in range(c['groups']):
        members=[];rollout_cache={}
        for _ in range(c['group_size']):
            e=w.Episode(t);ds=[]
            while not e.done:
                state=deepcopy(e.state);opts=w.menu(state)
                key=common.key([state,opts])
                with torch.no_grad():
                    if key not in rollout_cache:rollout_cache[key]=p.distribution(state,opts,c['temperature'])
                    lp=rollout_cache[key]
                i=int(torch.multinomial(lp.exp(),1));p.outputs+=1;ds.append(dict(state=state,options=opts,index=i,old_logp=float(lp[i])));e.step(opts[i],1)
            members.append(dict(result=e.result(),decisions=ds))
        rv=torch.tensor([x['result']['reward']['value'] for x in members],dtype=torch.float64);span=float(rv.max()-rv.min());adv=(rv-rv.mean())/(rv.std(unbiased=False)+1e-6);lossvalue=0.;norm=0.;kls=[]
        if span>1e-5:
            grouped={}
            for member,a in zip(members,adv.tolist()):
                for d in member['decisions']:
                    if len(d['options'])>1:
                        key=common.key([d['state'],d['options']]);grouped.setdefault(key,[]).append((d,a))
            activate(m,'reference');refs={}
            with torch.no_grad():
                for key,items in grouped.items():
                    d=items[0][0];refs[key]=p.distribution(d['state'],d['options'],c['temperature']).detach()
            activate(m,'default');opt.zero_grad();count=sum(len(x['decisions']) for x in members)
            for key,items in grouped.items():
                d=items[0][0];lp=p.distribution(d['state'],d['options'],c['temperature']);ref=refs[key];kl=(lp.exp()*(lp-ref)).sum();loss=0.
                for d,a in items:
                    ratio=(lp[d['index']]-d['old_logp']).exp()
                    loss=loss+(-torch.minimum(ratio*a,ratio.clamp(1-c['clip'],1+c['clip'])*a)+c['kl']*kl)/count
                if not torch.isfinite(loss):raise ValueError('Nonfinite GRPO')
                loss.backward();lossvalue+=float(loss.detach());kls.extend([float(kl.detach())]*len(items))
            norm=float(torch.nn.utils.clip_grad_norm_(params,1));opt.step();updates+=1
        w.emit(out/'rollouts.jsonl',dict(group=group+1,updated=span>1e-5,rewards=rv.tolist(),advantages=adv.tolist(),span=span,loss=lossvalue,grad_norm=norm,mean_kl=sum(kls)/max(1,len(kls)),members=members))
    receipt=dict(groups=c['groups'],updates=updates,parameter_delta=delta(m,initial),no_effective_update=updates==0);dump(out/'receipt.json',receipt);del opt;gc.collect();torch.cuda.empty_cache();return receipt

def teacher_bridge(w,t,ds,round_no,c,out):
    eligible=[d for d in ds if len(d['options'])>1];rows=[];seen=set()
    for d in eligible:
        sid=hashlib.sha256(common.key(d['state']).encode()).hexdigest()
        if sid in seen:continue
        seen.add(sid);rows.append(dict(state_id=sid,task_id=t['id'],site_id=t['site_id'],state=d['state'],options=d['options'],bucket='on_policy'))
        if len(rows)>=c['max_states_per_round']:break
    req=dict(cluster_id=t['id'],round=round_no,rows=rows);dump(out/'teacher_request.json',req)
    response=out/'teacher_response.json'
    while not response.exists():
        if time.monotonic()>w._deadline-120:raise TimeoutError('Teacher bridge deadline')
        time.sleep(2)
    x=json.loads(response.read_bytes());dump(out/'teacher_labels.json',x)
    return x.get('labels',[])

def evaluate_saved(w,m,p,weights,t,out,name):
    restore(m,weights);r,_=infer(w,t,p);r['method']=name;dump(out,r);return r

def main():
    import torch
    from peft import LoraConfig,get_peft_model,PeftModel
    RUN.mkdir(exist_ok=True);c=json.loads((EXP/'config.json').read_bytes())
    resource_amendment=EXP/'resource_amendment.json'
    if resource_amendment.exists():c['gpu_cap_seconds']=json.loads(resource_amendment.read_bytes())['wall_cap_seconds']
    started=json.loads((RUN/'start.json').read_bytes())['started'] if (RUN/'start.json').exists() else time.time()
    deadline=time.monotonic()+max(0,c['gpu_cap_seconds']-(time.time()-started))
    w=protocol.configure(ROOT);score.quality=quality;w.quality=quality
    from tools import realweb4_env as env
    env.quality=quality
    w.ROOT=ROOT;w.EXP=EXP;w.RUN=RUN;w._deadline=deadline;w.seed(c['seed']);tasks=json.loads((EXP/'tasks.json').read_bytes())
    base,tok=w.load();config=LoraConfig(r=16,lora_alpha=32,lora_dropout=0.,target_modules=['q_proj','k_proj','v_proj','o_proj'],task_type='CAUSAL_LM')
    model=get_peft_model(base,config);model.add_adapter('reference',deepcopy(config));activate(model,'default');memory.prepare_training(model);p=Policy(model,tok);p.deadline=deadline-90
    init=snapshot(model);initial_sha=hashlib.sha256(b''.join(v.float().numpy().tobytes() for v in init.values())).hexdigest()
    if (RUN/'start.json').exists():assert json.loads((RUN/'start.json').read_bytes())['initial_sha256']==initial_sha
    else:dump(RUN/'start.json',dict(started=started,clusters=len(tasks),gpu=torch.cuda.get_device_name(),initial_sha256=initial_sha))
    results=[]
    for index,task in enumerate(tasks):
        if (ROOT/'stop_at_boundary').exists():return
        out=RUN/task['id'];out.mkdir(exist_ok=True)
        if (out/'complete.json').exists():results.append(json.loads((out/'complete.json').read_bytes()));continue
        if time.monotonic()>deadline-600:break
        cluster_start=time.time();p0=(p.inputs,p.outputs,p.calls);adapt=view(task,'adapt');select=view(task,'select');test=view(task,'test');record=dict(cluster_id=task['id'],historical_split=task['split'],methods={},training={})
        try:
            restore(model,init);r,_=infer(w,test,p);record['methods']['base']=r;dump(out/'test-base.json',r)
            rows=supervision(w,adapt);dump(out/'sft_rows.json',rows)
            sftout=out/'sft';sftout.mkdir(exist_ok=True);restore(model,init)
            record['training']['sft']=supervised(w,model,p,rows,c['sft'],sftout);sft=snapshot(model)
            sr,_=infer(w,select,p);dump(sftout/'selection.json',sr);model.save_pretrained(sftout/'adapter',selected_adapters=['default'])
            record['methods']['sft']=evaluate_saved(w,model,p,sft,test,out/'test-sft.json','SFT')
            # Complete update smoke before the rest of the run; finite gradient and real delta.
            if index==0 and (record['training']['sft']['updates']==0 or record['training']['sft']['parameter_delta']<=0):raise ValueError('SFT update smoke failed')
            gout=out/'grpo';gout.mkdir(exist_ok=True);restore(model,sft);record['training']['grpo']=grpo(w,model,p,adapt,c['grpo'],gout);gweights=snapshot(model)
            gr,_=infer(w,select,p);dump(gout/'selection.json',gr);model.save_pretrained(gout/'adapter',selected_adapters=['default'])
            # Deliver trained candidate, plus explicit recommendation based only on selection pages.
            record['training']['grpo']['recommend_over_sft']=rank(gr)>=rank(sr)
            record['methods']['grpo']=evaluate_saved(w,model,p,gweights,test,out/'test-grpo.json','SFT+GRPO')
            if index==0:dump(RUN/'update_smoke.json',dict(sft=record['training']['sft'],grpo=record['training']['grpo'],passed=record['training']['sft']['parameter_delta']>0,peak_memory_bytes=torch.cuda.max_memory_allocated()))
            restore(model,init);best=None;bestweights=None;opd_updates=0
            for rnd in range(1,c['opd']['rounds']+1):
                oo=out/('opd-round-'+str(rnd));oo.mkdir(exist_ok=True);_,ds=infer(w,adapt,p)
                labels=teacher_bridge(w,adapt,ds,rnd,c['opd'],oo);set_reference(model,snapshot(model));activate(model,'default')
                receipt=supervised(w,model,p,labels,c['opd'],oo,reference=True);opd_updates+=receipt['updates']
                rr,_=infer(w,select,p);dump(oo/'selection.json',rr)
                if receipt['updates'] and (best is None or rank(rr)>rank(best)):best=deepcopy(rr);bestweights=snapshot(model)
            if bestweights is not None:
                restore(model,bestweights);op=out/'opd';op.mkdir(exist_ok=True);model.save_pretrained(op/'adapter',selected_adapters=['default']);record['methods']['opd']=evaluate_saved(w,model,p,bestweights,test,out/'test-opd.json','OPD')
                record['training']['opd']=dict(updates=opd_updates,selection=best,parameter_delta=delta(model,init))
            else:record['training']['opd']=dict(updates=0,status='unavailable_no_teacher_labels')
            # Checkpoint tensors reload without another base-model GPU allocation.
            from safetensors.torch import load_file
            checks={}
            for name in ('sft','grpo','opd'):
                f=out/name/'adapter/adapter_model.safetensors'
                if f.exists():
                    tensors=load_file(str(f));checks[name]=dict(finite=all(bool(torch.isfinite(v).all()) for v in tensors.values()),tensors=len(tensors));assert checks[name]['finite']
            record.update(seconds=time.time()-cluster_start,input_scoring_tokens=p.inputs-p0[0],action_tokens=p.outputs-p0[1],forward_calls=p.calls-p0[2],checkpoint_tensor_reload=checks)
            dump(out/'complete.json',record);results.append(record)
            print(json.dumps(dict(stage='cluster_complete',completed=len(results),total=len(tasks),cluster_id=task['id'],seconds=record['seconds'],metrics={k:dict(quality=v['quality']['score100'],steps=v['search_steps']) for k,v in record['methods'].items()})),flush=True)
        except Exception as ex:
            traceback.print_exc();dump(out/'error.json',dict(error_type=type(ex).__name__,seconds=time.time()-cluster_start));record['error_type']=type(ex).__name__;dump(out/'partial.json',record)
            if isinstance(ex,(torch.cuda.OutOfMemoryError,TimeoutError)):break
            restore(model,init)
        dump(RUN/'progress.json',dict(completed=len(results),total=len(tasks),seconds=time.time()-started))
    dump(RUN/'results.json',dict(status='TRAINING_ENDED',completed=len(results),expected=len(tasks),seconds=time.time()-started,results=results,peak_memory_bytes=torch.cuda.max_memory_allocated(),api_credentials_on_gpu=False))
if __name__=='__main__':main()
