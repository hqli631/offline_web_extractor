"""Isolated v6 memory recovery. No new API/data/reward changes."""
import json,time,gc,traceback
from pathlib import Path
from tools import realweb6_runtime as runtime
from tools import realweb7_grpo as grpo
from tools.realweb4_env import dump
ROOT=Path(__file__).resolve().parents[1]
RUN=ROOT/'run7'

def smoke(w,sft,deadline):
    import torch
    from peft import PeftModel
    grpo.w=w;grpo.quality=w.quality
    w.seed(47);base,tok,model=grpo.load_policy(sft['path']);p=grpo.MemoryPolicy(model,tok);p.deadline=deadline
    opt=torch.optim.AdamW([x for x in model.parameters() if x.requires_grad],lr=2e-6)
    initial={n:x.detach().cpu().clone() for n,x in model.named_parameters() if x.requires_grad}
    frozen={n:x.detach().cpu().clone() for n,x in model.named_parameters() if '.reference.' in n}
    ts=[t for t in w.tasks() if t['split']=='train'];members=[]
    for _ in range(4):
        r,d=w.rollout(ts[0],p,sample=True);members.append(dict(result=r,decisions=d))
    # Stress longest actual training state as well as a complete rollout group.
    rows=[json.loads(x) for x in (w.EXP/'train.jsonl').read_text().splitlines()]
    row=max((r for r in rows if len(w.menu(r['state']))>1),key=lambda r:len(p.encode(r['state'],w.menu(r['state']))))
    state=row['state'];opts=w.menu(state);length=len(p.encode(state,opts))
    model.set_adapter('reference')
    with torch.no_grad():ref=p.distribution(state,opts,.6).detach();reference=ref.cpu().clone()
    model.set_adapter('policy')
    with torch.no_grad():old=p.distribution(state,opts,.6).detach()
    mode_gap=float((old-ref).abs().max());opt.zero_grad();lp=p.distribution(state,opts,.6)
    target=next(i for i,a in enumerate(opts) if a in row['targets'])
    ratio=(lp[target]-old[target]).exp();kl=(lp.exp()*(lp-ref)).sum()
    loss=-torch.minimum(ratio,ratio.clamp(.8,1.2))+.04*kl
    loss.backward();norm=float(torch.nn.utils.clip_grad_norm_(model.parameters(),1));opt.step()
    delta=sum(float((x.detach().cpu().float()-initial[n].float()).abs().sum()) for n,x in model.named_parameters() if n in initial)
    frozen_delta=sum(float((x.detach().cpu().float()-frozen[n].float()).abs().sum()) for n,x in model.named_parameters() if n in frozen)
    model.eval()
    with torch.no_grad():before=p.distribution(state,opts,.6).cpu()
    cp=RUN/'smoke-adapter';model.save_pretrained(cp,selected_adapters=['policy']);tok.save_pretrained(cp/'policy')
    peak=torch.cuda.max_memory_allocated();reserved=torch.cuda.max_memory_reserved();free,total=torch.cuda.mem_get_info()
    del lp,ref,old,ratio,kl,loss,p,model,base,opt;gc.collect();torch.cuda.empty_cache()
    base,tok=w.load();model=PeftModel.from_pretrained(base,cp/'policy');model.eval();p=w.Policy(model,tok)
    with torch.no_grad():after=p.distribution(state,opts,.6).cpu()
    error=float((before-after).abs().max())
    passed=delta>0 and norm>0 and frozen_delta==0 and error<.02 and mode_gap<.02 and peak<total-1024**3
    receipt=dict(passed=passed,rollouts=len(members),longest_input_tokens=length,grad_norm=norm,parameter_delta=delta,reference_delta=frozen_delta,reload_max_error=error,initial_policy_reference_gap=mode_gap,peak_memory_bytes=peak,peak_reserved_bytes=reserved,total_memory_bytes=total,api_calls=0,rollout_results=[m['result'] for m in members])
    dump(RUN/'smoke.json',receipt);print(json.dumps({k:v for k,v in receipt.items() if k!='rollout_results'}),flush=True)
    if not passed:raise ValueError('Complete update smoke failed')
    del p,model,base;gc.collect();torch.cuda.empty_cache()

def main():
    started=time.time();deadline=time.monotonic()+2370;RUN.mkdir(exist_ok=True)
    w=runtime.configure(ROOT);w.RUN=RUN;grpo.w=w;grpo.quality=w.quality
    sft=w.read(ROOT/'run6/sft/receipt.json')['best'];baseline=w.read(ROOT/'run6/baseline.json')['metrics']
    try:
        smoke(w,sft,min(deadline-600,time.monotonic()+900))
        grpo.train(sft,baseline,w.tasks(),deadline)
    except Exception as exc:
        traceback.print_exc();dump(RUN/'interruption.json',dict(error_type=type(exc).__name__,elapsed_seconds=time.time()-started))
    finally:dump(RUN/'job_time.json',dict(started_at=started,elapsed_seconds=time.time()-started,cap_seconds=2400))
if __name__=='__main__':main()
