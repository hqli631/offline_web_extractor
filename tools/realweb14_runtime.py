"""Repair-only route ranking with held-site behavior gate and immutable old policy."""
import time,json,gc,math,traceback,random
from pathlib import Path
from copy import deepcopy
from tools import realweb14_protocol as protocol
from tools import realweb7_grpo as memory
from tools.realweb12_runtime import safe_metrics
from tools.realweb4_env import dump
ROOT=Path(__file__).resolve().parents[1];RUN=ROOT/'run14';EXP=ROOT/'experiment14'

class Policy(memory.MemoryPolicy):
    mode='routed'
    def distribution(self,state,opts,temp=1.):
        repair=protocol.repair_state(state,opts)
        self.repair_input=repair and self.mode!='original'
        self.model.set_adapter('reference' if self.mode in ('reference','original') or not repair else 'policy')
        return super().distribution(state,opts,temp)
    def encode(self,state,opts):
        messages=protocol.repair_prompt(state,opts) if self.repair_input else protocol.original_prompt(protocol.stripped(state),opts)
        ids=self.tok.apply_chat_template(messages,tokenize=True,add_generation_prompt=True,enable_thinking=False)
        if len(ids)>4096:raise ValueError('Context overflow; no truncation')
        return ids

def summary(probes):
    return {part:dict(n=len(xs),probability=sum(x['probability'] for x in xs)/len(xs),greedy=sum(x['greedy'] for x in xs)/len(xs))
        for part in ('update','probe') if (xs:=[x for x in probes if x['partition']==part])}

def main():
    import torch
    started=time.time();RUN.mkdir(exist_ok=True);c=json.loads((EXP/'config.json').read_bytes());deadline=time.monotonic()+c['gpu_cap_seconds']
    w=protocol.configure(ROOT);w.EXP=EXP;w.RUN=RUN;memory.w=w;w.seed(c['seed'])
    audit=json.loads((EXP/'data_audit.json').read_bytes())
    if not audit['ready']:raise ValueError('Data gate not ready')
    rows=json.loads((EXP/'rows.json').read_bytes());tasks=w.tasks();dev=[t for t in tasks if t['split']=='validation']
    try:
        b,t,m=memory.load_policy(c['opd_path']);p=Policy(m,t);p.deadline=deadline-180;refs={};before=[]
        p.mode='original';baseline=w.evaluate(dev,p,'Original OPD',RUN/'development-original.jsonl');dump(RUN/'baseline.json',baseline)
        expected=json.loads((EXP/'original.json').read_bytes())
        if abs(baseline['score100']-expected['quality_score'])>1e-6 or baseline['mean_steps']!=expected['mean_steps'] or baseline['unsafe_publications']!=expected['unsafe_publications']:
            raise ValueError('Protected original behavior mismatch')
        p.mode='reference'
        with torch.no_grad():
            for r in rows:
                opts=w.menu(r['state']);lp=p.distribution(r['state'],opts).detach().cpu();ii=[i for i,a in enumerate(opts) if a in r['targets']]
                if not ii:raise ValueError('No legal positive')
                refs[r['id']]=lp;before.append(dict(id=r['id'],partition=r['partition'],probability=float(lp[ii].exp().sum()),greedy=int(lp.argmax()) in ii))
        dump(RUN/'behavior-before.json',before);before_summary=summary(before);dump(RUN/'behavior-before-summary.json',before_summary)
        p.mode='routed'
        # The routed policy changes only failed-feedback branch; normal inputs remain old.
        interface=w.evaluate(dev,p,'Original OPD plus routed summary',RUN/'development-interface.jsonl');dump(RUN/'interface.json',interface)
        m.set_adapter('policy')
        for n,v in m.named_parameters():v.requires_grad_('.policy.' in n and 'lora_' in n)
        initial={n:v.detach().cpu().clone() for n,v in m.named_parameters() if v.requires_grad}
        frozen={n:v.detach().cpu().clone() for n,v in m.named_parameters() if '.reference.' in n}
        params=[v for v in m.parameters() if v.requires_grad];opt=torch.optim.AdamW(params,lr=c['lr']);checks=[];seen=set();best=None;step=0
        updates=[r for r in rows if r['partition']=='update'];stop='epoch_cap';epoch=0;pilot_done=False
        def inspect(tag):
            nonlocal best
            probe=[]
            with torch.no_grad():
                for r in rows:
                    opts=w.menu(r['state']);lp=p.distribution(r['state'],opts);ii=[i for i,a in enumerate(opts) if a in r['targets']]
                    probe.append(dict(id=r['id'],partition=r['partition'],probability=float(lp[ii].exp().sum()),greedy=int(lp.argmax()) in ii))
            dump(RUN/('behavior-'+tag+'.json'),probe);s=summary(probe)
            stats=w.evaluate(dev,p,'OPD repair '+tag,RUN/('development-'+tag+'.jsonl'))
            cp=RUN/tag;m.save_pretrained(cp,selected_adapters=['policy']);t.save_pretrained(cp/'policy')
            stats.update(step=step,path=str(cp/'policy'),tag=tag,safe=safe_metrics(stats,baseline),behavior=s,unique_samples=len(seen))
            checks.append(stats);dump(RUN/'checks.json',checks);print(json.dumps(dict(stage='evaluation',metrics=stats)),flush=True)
            if stats['safe'] and (best is None or (stats['mean_steps'],-stats['score100'])<(best['mean_steps'],-best['score100'])):best=deepcopy(stats)
            return stats
        for epoch in range(c['epochs']):
            order=w.epoch_order(updates,c['seed'],epoch)
            for cursor in range(0,len(order),c['accumulation']):
                if time.monotonic()>deadline-1200 or step>=c['max_updates']:stop='time_or_update_cap';break
                opt.zero_grad();batch=order[cursor:cursor+c['accumulation']];value=0.;pairs=[]
                for idx in batch:
                    r=updates[idx];opts=w.menu(r['state']);ii=[i for i,a in enumerate(opts) if a in r['targets']];jj=[i for i,a in enumerate(opts) if a in r['negatives']]
                    if not protocol.repair_state(r['state'],opts) or not jj:raise ValueError('Invalid route pair')
                    lp=p.distribution(r['state'],opts);ref=refs[r['id']].to(lp.device)
                    positive=torch.logsumexp(lp[ii],0);negative=torch.logsumexp(lp[jj],0)
                    pair=torch.nn.functional.softplus(c['pair_margin']+negative-positive)
                    kl=(lp.exp()*(lp-ref)).sum();loss=(-positive+c['pair_weight']*pair+c['kl']*kl)/len(batch)
                    if not torch.isfinite(loss):raise ValueError('Nonfinite loss')
                    loss.backward();value+=float(loss.detach());pairs.append(float(pair.detach()));seen.add(r['id'])
                norm=float(torch.nn.utils.clip_grad_norm_(params,1));opt.step();step+=1
                w.emit(RUN/'loss.jsonl',dict(step=step,epoch=epoch+1,loss=value,pair_loss=sum(pairs)/len(pairs),grad_norm=norm,unique_samples=len(seen)))
                if step%10==0:print(json.dumps(dict(stage='training',step=step,unique_samples=len(seen))),flush=True)
                if step==min(c['pilot_updates'],math.ceil(len(updates)/c['accumulation'])):
                    stats=inspect('pilot');pilot_done=True;hs=stats['behavior']['probe'];bs=before_summary['probe']
                    gate=hs['probability']>bs['probability'] and hs['greedy']>=bs['greedy']+.05 and stats['safe']
                    dump(RUN/'pilot_gate.json',dict(passed=gate,behavior_before=before_summary,behavior_after=stats['behavior'],quality_safe=stats['safe']))
                    if not gate:stop='pilot_gate_failed';break
            if stop!='epoch_cap':break
            stats=inspect('epoch-'+str(epoch+1))
            if not stats['safe']:stop='quality_guard';break
            if stats['mean_steps']<=baseline['mean_steps']*.9:stop='efficiency_target';break
        delta=sum(float((v.detach().cpu().float()-initial[n].float()).abs().sum()) for n,v in m.named_parameters() if n in initial)
        refdelta=sum(float((v.detach().cpu().float()-frozen[n].float()).abs().sum()) for n,v in m.named_parameters() if n in frozen)
        if refdelta or delta<=0:raise ValueError('Parameter integrity')
        receipt=dict(steps=step,total_update_samples=len(updates),unique_samples=len(seen),probe_samples=len(rows)-len(updates),
            stop=stop,checks=checks,best=best,parameter_delta=delta,reference_delta=refdelta,peak_memory_bytes=torch.cuda.max_memory_allocated(),
            input_scoring_tokens=p.inputs,pilot_done=pilot_done)
        dump(RUN/'training_receipt.json',receipt)
        # Reload the actual last adapter, even if rejected, to verify delivery integrity.
        last=checks[-1];loss=lp=ref=kl=positive=negative=pair=None;del p,m,b,opt;gc.collect();torch.cuda.empty_cache()
        from peft import PeftModel
        b,t=w.load();m=PeftModel.from_pretrained(b,last['path'],adapter_name='policy');m.load_adapter(c['opd_path'],adapter_name='reference');memory.prepare_training(m)
        p=Policy(m,t);p.deadline=deadline
        actual=w.evaluate(dev,p,'OPD repair reloaded',RUN/'development-reloaded.jsonl')
        if abs(actual['score100']-last['score100'])>1e-6 or actual['mean_steps']!=last['mean_steps']:raise ValueError('Reload mismatch')
        recommend=bool(best and best['safe'] and best['mean_steps']<=baseline['mean_steps']*.9)
        dump(RUN/'results.json',dict(status='TRAINING_ENDED',baseline=baseline,interface=interface,last=actual,selected=best,recommend_update=recommend,
            training=receipt,seconds=time.time()-started,api_calls=0,development_only=True))
    except Exception as ex:
        traceback.print_exc();dump(RUN/'error.json',dict(error_type=type(ex).__name__,seconds=time.time()-started));raise
if __name__=='__main__':main()
