"""Memory-aware OPD, full data coverage, frozen original policy and behavior probes."""
import time,json,gc,traceback,math
from pathlib import Path
from copy import deepcopy
from tools import realweb13_protocol as protocol
from tools import realweb7_grpo as memory
from tools.realweb12_runtime import safe_metrics
from tools.realweb4_env import dump
ROOT=Path(__file__).resolve().parents[1];RUN=ROOT/'run13';EXP=ROOT/'experiment13'
def main():
    import torch
    started=time.time();RUN.mkdir(exist_ok=True);c=json.loads((EXP/'config.json').read_bytes());deadline=time.monotonic()+c['gpu_cap_seconds']
    w=protocol.configure(ROOT);w.EXP=EXP;w.RUN=RUN;memory.w=w;w.seed(c['seed']);tasks=w.tasks();dev=[t for t in tasks if t['split']=='validation']
    try:
        b,t,m=memory.load_policy(c['opd_path']);p=memory.MemoryPolicy(m,t);p.deadline=deadline-300
        m.set_adapter('reference');baseline=w.evaluate(dev,p,'OPD with failure memory',RUN/'development-original-memory.jsonl');dump(RUN/'baseline.json',baseline)
        rows=json.loads((EXP/'rows.json').read_bytes());counts={k:sum(r['bucket']==k for r in rows) for k in {r['bucket'] for r in rows}}
        weights={k:len(rows)/(len(counts)*v) for k,v in counts.items()}
        # Reference probabilities on every training state, with identical visible input.
        refs={};probe_before=[]
        m.set_adapter('reference')
        with torch.no_grad():
            for r in rows:
                opts=w.menu(r['state']);lp=p.distribution(r['state'],opts).detach().cpu();indices=[i for i,a in enumerate(opts) if a in r['targets']]
                if not indices:raise ValueError('Illegal target')
                refs[r['id']]=lp;probe_before.append(dict(id=r['id'],target_probability=float(lp[indices].exp().sum()),greedy_target=int(lp.argmax()) in indices))
        dump(RUN/'behavior-before.json',probe_before)
        m.set_adapter('policy')
        for n,v in m.named_parameters():v.requires_grad_('.policy.' in n and 'lora_' in n)
        initial={n:v.detach().cpu().clone() for n,v in m.named_parameters() if v.requires_grad}
        frozen={n:v.detach().cpu().clone() for n,v in m.named_parameters() if '.reference.' in n}
        params=[v for v in m.parameters() if v.requires_grad];opt=torch.optim.AdamW(params,lr=c['lr']);checks=[];best=None;steps=0;stop='epoch_cap';seen=set()
        for epoch in range(c['epochs']):
            order=w.epoch_order(rows,c['seed'],epoch);epoch_seen=set()
            for cursor in range(0,len(order),c['accumulation']):
                if time.monotonic()>deadline-900:stop='time_cap';break
                m.set_adapter('policy');opt.zero_grad();batch=order[cursor:cursor+c['accumulation']];value=0.;kls=[]
                for idx in batch:
                    r=rows[idx];opts=w.menu(r['state']);indices=[i for i,a in enumerate(opts) if a in r['targets']]
                    lp=p.distribution(r['state'],opts);ref=refs[r['id']].to(lp.device);kl=(lp.exp()*(lp-ref)).sum()
                    loss=(-torch.logsumexp(lp[indices],0)*weights[r['bucket']]+c['kl']*kl)/len(batch)
                    if not torch.isfinite(loss):raise ValueError('Nonfinite loss')
                    loss.backward();value+=float(loss.detach());kls.append(float(kl.detach()));seen.add(r['id']);epoch_seen.add(r['id'])
                norm=float(torch.nn.utils.clip_grad_norm_(params,1));opt.step();steps+=1
                w.emit(RUN/'loss.jsonl',dict(step=steps,epoch=epoch+1,loss=value,grad_norm=norm,mean_kl=sum(kls)/len(kls),unique_samples=len(seen),epoch_samples=len(epoch_seen)))
                if steps%10==0:print(json.dumps(dict(stage='training',epoch=epoch+1,step=steps,epoch_coverage=len(epoch_seen)/len(rows))),flush=True)
            m.set_adapter('policy');probe=[]
            with torch.no_grad():
                for r in rows:
                    opts=w.menu(r['state']);lp=p.distribution(r['state'],opts);indices=[i for i,a in enumerate(opts) if a in r['targets']]
                    probe.append(dict(id=r['id'],target_probability=float(lp[indices].exp().sum()),greedy_target=int(lp.argmax()) in indices,
                        greedy_changed=int(lp.argmax())!=int(refs[r['id']].argmax())))
            dump(RUN/f'behavior-epoch-{epoch+1}.json',probe)
            stats=w.evaluate(dev,p,'OPD efficiency epoch '+str(epoch+1),RUN/f'development-epoch-{epoch+1}.jsonl')
            cp=RUN/f'epoch-{epoch+1}';m.save_pretrained(cp,selected_adapters=['policy']);t.save_pretrained(cp/'policy')
            stats.update(path=str(cp/'policy'),epoch=epoch+1,step=steps,safe=safe_metrics(stats,baseline),
                epoch_coverage=len(epoch_seen)/len(rows),target_probability=sum(v['target_probability'] for v in probe)/len(probe),
                target_greedy_rate=sum(v['greedy_target'] for v in probe)/len(probe),greedy_changed=sum(v['greedy_changed'] for v in probe))
            checks.append(stats);dump(RUN/'checks.json',checks);print(json.dumps(dict(stage='development',metrics=stats)),flush=True)
            if stats['safe'] and (best is None or (stats['mean_steps'],-stats['score100'])<(best['mean_steps'],-best['score100'])):best=deepcopy(stats)
            if not stats['safe']:stop='quality_guard';break
            if stop=='time_cap':break
            if stats['mean_steps']<=baseline['mean_steps']*.9:stop='efficiency_target';break
        delta=sum(float((v.detach().cpu().float()-initial[n].float()).abs().sum()) for n,v in m.named_parameters() if n in initial)
        refdelta=sum(float((v.detach().cpu().float()-frozen[n].float()).abs().sum()) for n,v in m.named_parameters() if n in frozen)
        if refdelta or delta<=0:raise ValueError('Parameter integrity failure')
        receipt=dict(steps=steps,unique_samples=len(seen),total_samples=len(rows),checks=checks,best=best,stop=stop,parameter_delta=delta,reference_delta=refdelta,
            before_target_probability=sum(v['target_probability'] for v in probe_before)/len(rows),before_target_greedy_rate=sum(v['greedy_target'] for v in probe_before)/len(rows),
            peak_memory_bytes=torch.cuda.max_memory_allocated(),input_scoring_tokens=p.inputs)
        dump(RUN/'training_receipt.json',receipt)
        loss=lp=ref=kl=None;del p,m,b,opt;gc.collect();torch.cuda.empty_cache();actual=None
        if best:
            from peft import PeftModel
            b,t=w.load();m=PeftModel.from_pretrained(b,best['path']);m.eval();p=w.Policy(m,t);p.deadline=deadline
            actual=w.evaluate(dev,p,'OPD efficiency reloaded',RUN/'development-selected.jsonl')
            if abs(actual['score100']-best['score100'])>1e-6 or actual['mean_steps']!=best['mean_steps']:raise ValueError('Reload mismatch')
        recommend=bool(actual and safe_metrics(actual,baseline) and actual['mean_steps']<=baseline['mean_steps']*.9)
        dump(RUN/'results.json',dict(status='TRAINING_ENDED',baseline=baseline,refined=actual,selected=best,recommend_update=recommend,
            training=receipt,seconds=time.time()-started,api_calls=0,development_only=True,protocol='v13 visible failure memory'))
    except Exception as ex:
        traceback.print_exc();dump(RUN/'error.json',dict(error_type=type(ex).__name__,seconds=time.time()-started));raise
if __name__=='__main__':main()
