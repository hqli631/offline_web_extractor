"""Bounded full-action route distillation with a fixed old-OPD anchor."""
import gc
import hashlib
import json
import math
import random
import time
import traceback
from collections import Counter
from pathlib import Path

from tools import realweb10_protocol as protocol
from tools import realweb7_grpo as memory
from tools.realweb12_runtime import safe_metrics

ROOT=Path(__file__).resolve().parents[1]
EXP=ROOT/'experiment21'
RUN=ROOT/'run21'


def read(p):return json.loads(Path(p).read_bytes())


def write(p,x):
    p.parent.mkdir(parents=True,exist_ok=True)
    p.write_text(json.dumps(x,ensure_ascii=True,indent=2),encoding='utf-8')


def emit(p,x):
    with p.open('a',encoding='utf-8') as f:f.write(json.dumps(x,ensure_ascii=True)+'\n');f.flush()


class FixedPolicy(memory.MemoryPolicy):
    def __init__(self,m,t,name):super().__init__(m,t);self.name=name
    def distribution(self,state,opts,temp=1.):
        self.model.set_adapter(self.name)
        return super().distribution(state,opts,temp)


def backward(p,model,row,anchor,batch_size,weight=1.):
    import torch
    model.set_adapter('reference')
    with torch.no_grad():ref=p.distribution(row['state'],row['options']).exp().detach()
    model.set_adapter('policy')
    lp=p.distribution(row['state'],row['options'])
    q=torch.tensor(row['probabilities'],device=lp.device,dtype=lp.dtype)
    ce=-(q*lp).sum();kl=(ref*(ref.clamp_min(1e-30).log()-lp)).sum()
    loss=(ce+anchor*kl)*weight/batch_size
    if not torch.isfinite(loss):raise ValueError('Nonfinite soft distillation objective')
    loss.backward()
    return dict(loss=float(loss.detach()),teacher_ce=float(ce.detach()),anchor_kl=float(kl.detach()))


def smoke(w,model,tok,rows,config):
    import torch
    row=next(r for r in rows if r['kind']=='initial' and max(r['probabilities'])>.5)
    model.set_adapter('policy')
    original={n:v.detach().cpu().clone() for n,v in model.named_parameters() if '.policy.' in n}
    reference={n:v.detach().cpu().clone() for n,v in model.named_parameters() if '.reference.' in n}
    params=[v for v in model.parameters() if v.requires_grad]
    p=memory.MemoryPolicy(model,tok)
    optimizer=torch.optim.AdamW(params,lr=config['lr'])
    optimizer.zero_grad(set_to_none=True)
    value=backward(p,model,row,config['anchor_weight'],1)
    norm=float(torch.nn.utils.clip_grad_norm_(params,1.,error_if_nonfinite=True))
    if norm<=0:raise ValueError('No smoke gradient')
    optimizer.step()
    delta=sum(float((v.detach().cpu().float()-original[n].float()).abs().sum())
              for n,v in model.named_parameters() if n in original)
    refdelta=sum(float((v.detach().cpu().float()-reference[n].float()).abs().sum())
                 for n,v in model.named_parameters() if n in reference)
    if delta<=0 or refdelta:raise ValueError('Invalid smoke adapter update')
    with torch.no_grad():expected=p.distribution(row['state'],row['options']).detach().cpu()
    model.save_pretrained(RUN/'smoke-checkpoint',selected_adapters=['policy'])
    model.load_adapter(RUN/'smoke-checkpoint/policy',adapter_name='smokecheck',is_trainable=False)
    model.set_adapter('smokecheck')
    with torch.no_grad():actual=p.distribution(row['state'],row['options']).detach().cpu()
    err=float((actual-expected).abs().max())
    if err>1e-4:raise ValueError('Smoke reload distribution mismatch')
    model.delete_adapter('smokecheck');model.set_adapter('policy')
    with torch.no_grad():
        for n,v in model.named_parameters():
            if n in original:v.copy_(original[n].to(v.device,dtype=v.dtype))
    for n,v in model.named_parameters():v.requires_grad_('.policy.' in n and 'lora_' in n)
    write(RUN/'smoke.json',dict(passed=True,gradient_norm=norm,parameter_delta=delta,
        reference_delta=refdelta,reload_max_error=err,update_restored_before_formal=True,**value))
    del optimizer,p,params;gc.collect();torch.cuda.empty_cache()
    print(json.dumps(dict(stage='SMOKE_PASSED',gradient_norm=norm,delta=delta,reload_error=err)),flush=True)


def main():
    started=time.monotonic();RUN.mkdir(exist_ok=False)
    config=read(EXP/'config.json')
    for rel,expected in read(EXP/'bundle_inputs.json').items():
        if hashlib.sha256((ROOT/rel).read_bytes()).hexdigest()!=expected:
            raise ValueError('Frozen source/input mismatch: '+rel)
    tasks=read(EXP/'tasks.json');checked=0
    for t in tasks:
        for page in t['pages']:
            page['local_path']=str(ROOT/'html'/page['source_path'].rsplit('/',1)[-1])
            if hashlib.sha256(Path(page['local_path']).read_bytes()).hexdigest()!=page['sha256']:
                raise ValueError('Remote page mismatch')
            checked+=1
    w=protocol.configure(ROOT);w.EXP=EXP;w.RUN=RUN;memory.w=w;w.seed(config['seed'])
    train_ids={t['id'] for t in tasks if t['split']=='train'}
    dev=[t for t in tasks if t['split']=='validation']
    rows=[json.loads(s) for s in (EXP/'soft_targets.jsonl').read_text(encoding='utf-8').splitlines()]
    for row in rows:
        if row['task_id'] not in train_ids or row['options']!=w.menu(row['state']):
            raise ValueError('Nontraining or inconsistent action supervision')
        if abs(sum(row['probabilities'])-1)>1e-8:raise ValueError('Invalid teacher probabilities')
    import torch
    gpu_started=time.monotonic();deadline=gpu_started+config['gpu_seconds_cap']
    base,tok,model=memory.load_policy(config['base_opd_path'])
    original=FixedPolicy(model,tok,'reference');original.deadline=deadline-300
    accepted=[];quarantined=[]
    for row in rows:
        try:original.encode(row['state'],row['options']);accepted.append(row)
        except ValueError:quarantined.append(row['id'])
    rows=accepted
    if len(rows)<config['minimum_states'] or len({r['task_id'] for r in rows})<config['minimum_clusters']:
        raise ValueError('Insufficient in-context supervision')
    write(RUN/'input_audit.json',dict(states=len(rows),clusters=len({r['task_id'] for r in rows}),
        quarantined_overlength=quarantined,checked_page_hashes=checked,no_test_labels=True))
    smoke(w,model,tok,rows,config)
    baseline=w.evaluate(dev,original,'OPD old',RUN/'development-old.jsonl')
    write(RUN/'baseline.json',baseline)
    expected=config['expected_baseline']
    if abs(baseline['score100']-expected['score100'])>.02 or abs(baseline['mean_steps']-expected['mean_steps'])>1e-12:
        raise ValueError('Original OPD did not reproduce')
    print(json.dumps(dict(stage='BASELINE_VERIFIED',quality=baseline['score100'],steps=baseline['mean_steps'])),flush=True)
    p=memory.MemoryPolicy(model,tok);p.deadline=deadline-240
    evaluated=FixedPolicy(model,tok,'policy');evaluated.deadline=deadline-240
    model.set_adapter('policy')
    params=[v for v in model.parameters() if v.requires_grad]
    initial={n:v.detach().cpu().clone() for n,v in model.named_parameters() if '.policy.' in n}
    reference={n:v.detach().cpu().clone() for n,v in model.named_parameters() if '.reference.' in n}
    optimizer=torch.optim.AdamW(params,lr=config['lr'])
    counts=Counter(r['kind'] for r in rows)
    weights={k:len(rows)/(len(counts)*v) for k,v in counts.items()}
    train_start=time.monotonic();checks=[];step=0;best=None;bestpath=None;seen=set();stop='epochs_complete'
    def evaluate():
        nonlocal best,bestpath
        stats=w.evaluate(dev,evaluated,'OPD new step '+str(step),RUN/f'development-step-{step}.jsonl')
        stats.update(step=step,safe=safe_metrics(stats,baseline));checks.append(stats)
        write(RUN/'checks.json',checks)
        if stats['safe'] and (best is None or (stats['mean_steps'],-stats['score100'])<(best['mean_steps'],-best['score100'])):
            best=dict(stats);path=RUN/f'checkpoint-{step}'
            model.set_adapter('policy');model.save_pretrained(path,selected_adapters=['policy'])
            tok.save_pretrained(path/'policy');bestpath=str(path/'policy')
        print(json.dumps(dict(stage='DEVELOPMENT',**stats)),flush=True)
        emergency=(stats['score100']<baseline['score100']-config['emergency_gate']['quality_drop']
            or stats['page_coverage']<baseline['page_coverage']-config['emergency_gate']['coverage_drop']
            or stats['unsafe_publications']>baseline['unsafe_publications'])
        return emergency
    for epoch in range(config['epochs']):
        order=w.epoch_order(rows,config['seed'],epoch)
        for pos in range(0,len(order),config['batch_size']):
            if step>=config['max_updates'] or time.monotonic()>min(deadline-600,train_start+config['training_seconds_cap']):
                stop='step_or_time_cap';break
            batch=[rows[i] for i in order[pos:pos+config['batch_size']]]
            model.set_adapter('policy')
            optimizer.zero_grad(set_to_none=True);values=[]
            for row in batch:
                values.append(backward(p,model,row,config['anchor_weight'],len(batch),weights[row['kind']]))
                seen.add(row['id'])
            norm=float(torch.nn.utils.clip_grad_norm_(params,1.,error_if_nonfinite=True))
            optimizer.step();step+=1
            emit(RUN/'loss.jsonl',dict(step=step,epoch=epoch,loss=sum(x['loss'] for x in values),
                teacher_ce=sum(x['teacher_ce'] for x in values)/len(values),
                anchor_kl=sum(x['anchor_kl'] for x in values)/len(values),grad_norm=norm,
                seconds=time.monotonic()-train_start,states=[r['id'] for r in batch]))
            if step%config['eval_every']==0 and evaluate():stop='emergency_quality_guard';break
        if stop!='epochs_complete':break
        if not checks or checks[-1]['step']!=step:
            if evaluate():stop='emergency_quality_guard';break
    if step and (not checks or checks[-1]['step']!=step):evaluate()
    model.set_adapter('policy');model.save_pretrained(RUN/'last',selected_adapters=['policy'])
    tok.save_pretrained(RUN/'last/policy')
    last=checks[-1] if checks else None
    candidate_path=bestpath or str(RUN/'last/policy')
    candidate=best or last
    delta=sum(float((v.detach().cpu().float()-initial[n].float()).abs().sum())
              for n,v in model.named_parameters() if n in initial)
    refdelta=sum(float((v.detach().cpu().float()-reference[n].float()).abs().sum())
                 for n,v in model.named_parameters() if n in reference)
    if not step or delta<=0 or refdelta:raise ValueError('Ineffective update or reference drift')
    write(RUN/'training_receipt.json',dict(optimizer_updates=step,stop=stop,unique_states_seen=len(seen),
        dataset_states=len(rows),parameter_delta=delta,reference_parameter_delta=refdelta,
        training_seconds=time.monotonic()-train_start,peak_memory_bytes=torch.cuda.max_memory_allocated(),
        model_input_tokens=p.inputs,model_forward_calls=p.calls,candidate_adapter=candidate_path,
        selection='best safety-qualified candidate; if none, last shown as unqualified, not rollback',
        kind_weights=weights,checks=checks))
    # Drop every policy/optimizer owner before an independent checkpoint load.
    del p,evaluated,original,optimizer,params,model,base
    gc.collect();torch.cuda.empty_cache()
    from peft import PeftModel
    base,tok=w.load();model=PeftModel.from_pretrained(base,candidate_path);model.eval()
    final_policy=memory.MemoryPolicy(model,tok);final_policy.deadline=deadline-10
    final=w.evaluate(dev,final_policy,'OPD new reloaded',RUN/'development-new.jsonl')
    final['safe']=safe_metrics(final,baseline)
    if abs(final['score100']-candidate['score100'])>1e-6 or abs(final['mean_steps']-candidate['mean_steps'])>1e-12:
        raise ValueError('Final reload metrics differ')
    result=dict(status='TRAINING_ENDED',baseline=baseline,new_opd=final,candidate_path=candidate_path,
        selected_step=candidate['step'],stop=stop,optimizer_updates=step,
        recommend=bool(final['safe'] and final['mean_steps']<=baseline['mean_steps']*.9),
        development_only=True,api_calls=0,api_cost_cny=0,checked_page_hashes=checked,
        gpu_seconds=time.monotonic()-gpu_started,total_seconds=time.monotonic()-started,
        server_cost='user-provided rented resource; rent amount not supplied')
    write(RUN/'result.json',result)
    print(json.dumps(result),flush=True)


if __name__=='__main__':
    try:main()
    except Exception as e:
        traceback.print_exc()
        write(RUN/'error.json',dict(error_type=type(e).__name__,message=str(e),training_completed=False))
        raise
