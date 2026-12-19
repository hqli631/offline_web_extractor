"""One recorded strength/coverage amendment, still inside the original 90-min cap."""
import gc
import json
import math
import time
from collections import Counter
from pathlib import Path
from copy import deepcopy

from tools import realweb10_protocol as protocol
from tools import realweb7_grpo as memory
from tools.realweb21_runtime import read,write,emit,backward,FixedPolicy
from tools.realweb12_runtime import safe_metrics

ROOT=Path(__file__).resolve().parents[1]
EXP=ROOT/'experiment21'
PRIOR=ROOT/'run21'
RUN=ROOT/'run21-final'


def main():
    import torch
    oldresult=read(PRIOR/'result.json');oldreceipt=read(PRIOR/'training_receipt.json')
    checks=read(PRIOR/'checks.json')
    if oldresult['recommend'] or not all(c['safe'] for c in checks):
        print('NO_STRENGTH_EXTENSION_NEEDED_OR_SAFE');return
    remaining=5400-oldresult['gpu_seconds']
    if remaining<900:print('INSUFFICIENT_REMAINING_ORIGINAL_GPU_BUDGET');return
    RUN.mkdir(exist_ok=False);started=time.monotonic();deadline=started+min(remaining,2100)
    config=read(EXP/'config.json');w=protocol.configure(ROOT);w.EXP=EXP;w.RUN=RUN;memory.w=w;w.seed(227)
    tasks=read(EXP/'tasks.json');dev=[t for t in tasks if t['split']=='validation']
    for t in tasks:
        for p in t['pages']:p['local_path']=str(ROOT/'html'/p['source_path'].rsplit('/',1)[-1])
    rows=[json.loads(x) for x in (EXP/'soft_targets.jsonl').read_text().splitlines()]
    logs=[json.loads(x) for x in (PRIOR/'loss.jsonl').read_text().splitlines()]
    seen={s for log in logs for s in log['states']}
    unseen=[r for r in rows if r['id'] not in seen]
    # One full-data pass first; then a distinct-state curriculum, not copied samples.
    schedule=unseen[:]
    ordered=sorted(rows,key=lambda r:({'initial':0,'repair':1,'stop':2}[r['kind']],r['task_id'],r['id']))
    # Interleave clusters/kinds for the second pass; each state occurs once per pass.
    bins={kind:[r for r in ordered if r['kind']==kind] for kind in ['initial','repair','stop']}
    replay=[]
    while any(bins.values()):
        for kind in bins:
            if bins[kind]:replay.append(bins[kind].pop(0))
    schedule+=replay
    write(RUN/'amendment.json',dict(reason='100 updates preserved quality but no development behavior change; measured throughput leaves first pass incomplete',
        timing='added after phase1 launch; not falsely described as original preregistration',
        original_gpu_cap_seconds=5400,remaining_original_budget_seconds=remaining,
        max_phase_seconds=min(remaining,2100),max_updates=80,lr=2e-6,anchor_weight=.5,
        unseen_states_first=len(unseen),second_pass='distinct states interleaved by decision kind',
        unchanged=['scoring','menus','silver','development role','safety gates'],api_calls=0))
    base,tok,model=memory.load_policy(str(PRIOR/'last/policy'))
    # Anchor to the original OPD, not the phase1 policy being further optimized.
    model.delete_adapter('reference')
    model.load_adapter(config['base_opd_path'],adapter_name='reference',is_trainable=False)
    model.set_adapter('policy');memory.prepare_training(model)
    for n,v in model.named_parameters():v.requires_grad_('.policy.' in n and 'lora_' in n)
    p=memory.MemoryPolicy(model,tok);p.deadline=deadline-180
    evaluator=FixedPolicy(model,tok,'policy');evaluator.deadline=deadline-180
    params=[v for v in model.parameters() if v.requires_grad]
    initial={n:v.detach().cpu().clone() for n,v in model.named_parameters() if '.policy.' in n}
    fixed={n:v.detach().cpu().clone() for n,v in model.named_parameters() if '.reference.' in n}
    opt=torch.optim.AdamW(params,lr=2e-6)
    counts=Counter(r['kind'] for r in rows);weights={k:len(rows)/(len(counts)*v) for k,v in counts.items()}
    baseline=oldresult['baseline'];best=dict(oldresult['new_opd']);bestpath=oldresult['candidate_path']
    beststep=oldresult['selected_step'];newchecks=[];step=0;stop='max_updates'
    def check():
        nonlocal best,bestpath,beststep
        q=w.evaluate(dev,evaluator,'OPD strengthened '+str(step),RUN/f'development-step-{step}.jsonl')
        q.update(step=step,combined_step=oldreceipt['optimizer_updates']+step,safe=safe_metrics(q,baseline))
        newchecks.append(q);write(RUN/'checks.json',newchecks)
        if q['safe'] and (q['mean_steps'],-q['score100'])<(best['mean_steps'],-best['score100']):
            path=RUN/f'checkpoint-{step}';model.set_adapter('policy')
            model.save_pretrained(path,selected_adapters=['policy']);tok.save_pretrained(path/'policy')
            best=dict(q);bestpath=str(path/'policy');beststep=q['combined_step']
        print(json.dumps(dict(stage='STRENGTH_DEVELOPMENT',**q)),flush=True)
        return (q['score100']<baseline['score100']-1 or q['page_coverage']<baseline['page_coverage']-.03
                or q['unsafe_publications']>baseline['unsafe_publications'])
    for pos in range(0,min(len(schedule),80*4),4):
        if time.monotonic()>deadline-420:stop='remaining_original_budget';break
        batch=schedule[pos:pos+4];model.set_adapter('policy');opt.zero_grad(set_to_none=True);values=[]
        for row in batch:
            values.append(backward(p,model,row,.5,len(batch),weights[row['kind']]))
            seen.add(row['id'])
        norm=float(torch.nn.utils.clip_grad_norm_(params,1.,error_if_nonfinite=True));opt.step();step+=1
        emit(RUN/'loss.jsonl',dict(step=step,combined_step=oldreceipt['optimizer_updates']+step,
            loss=sum(x['loss'] for x in values),grad_norm=norm,states=[r['id'] for r in batch],seconds=time.monotonic()-started))
        if step%20==0 and check():stop='emergency_quality_guard';break
    if step and (not newchecks or newchecks[-1]['step']!=step):check()
    model.set_adapter('policy');model.save_pretrained(RUN/'last',selected_adapters=['policy']);tok.save_pretrained(RUN/'last/policy')
    delta=sum(float((v.detach().cpu().float()-initial[n].float()).abs().sum()) for n,v in model.named_parameters() if n in initial)
    refdelta=sum(float((v.detach().cpu().float()-fixed[n].float()).abs().sum()) for n,v in model.named_parameters() if n in fixed)
    if step<=0 or delta<=0 or refdelta:raise ValueError('Invalid strengthened update')
    write(RUN/'strength_receipt.json',dict(updates=step,parameter_delta_from_phase1_last=delta,
        reference_delta=refdelta,stop=stop,unique_states_seen_across_phases=len(seen)))
    receipt=dict(oldreceipt)
    receipt.update(optimizer_updates=oldreceipt['optimizer_updates']+step,unique_states_seen=len(seen),
        training_seconds=oldreceipt['training_seconds']+time.monotonic()-started,
        reference_parameter_delta=refdelta,candidate_adapter=bestpath,stop='phase1:'+oldreceipt['stop']+';phase2:'+stop,
        checks=checks+newchecks,model_input_tokens=oldreceipt['model_input_tokens']+p.inputs,
        model_forward_calls=oldreceipt['model_forward_calls']+p.calls,
        peak_memory_bytes=max(oldreceipt['peak_memory_bytes'],torch.cuda.max_memory_allocated()),
        parameter_delta_note='parameter_delta is phase1 last; strength receipt and selected adapter audit distinguish later changes',
        phase1_updates=oldreceipt['optimizer_updates'],phase2_updates=step)
    write(RUN/'training_receipt.json',receipt)
    del p,evaluator,opt,params,model,base;gc.collect();torch.cuda.empty_cache()
    from peft import PeftModel
    base,tok=w.load();model=PeftModel.from_pretrained(base,bestpath);model.eval()
    finalp=memory.MemoryPolicy(model,tok);finalp.deadline=deadline-10
    final=w.evaluate(dev,finalp,'OPD final selected reloaded',RUN/'development-new.jsonl');final['safe']=safe_metrics(final,baseline)
    if abs(final['score100']-best['score100'])>1e-6 or abs(final['mean_steps']-best['mean_steps'])>1e-12:
        raise ValueError('Strength selected reload mismatch')
    (RUN/'development-old.jsonl').write_bytes((PRIOR/'development-old.jsonl').read_bytes())
    total=oldresult['gpu_seconds']+time.monotonic()-started
    if total>5400:raise ValueError('Original total GPU workflow cap exceeded')
    result=dict(oldresult)
    result.update(new_opd=final,candidate_path=bestpath,selected_step=beststep,
        optimizer_updates=receipt['optimizer_updates'],stop=receipt['stop'],gpu_seconds=total,
        recommend=bool(final['safe'] and final['mean_steps']<=baseline['mean_steps']*.9),
        phases=2,phase2_gpu_seconds=time.monotonic()-started)
    write(RUN/'result.json',result);print(json.dumps(result),flush=True)


if __name__=='__main__':main()
