"""Single bounded run: smoke, same-tool controls, GRPO, actual adapter reload."""
import time,json,gc,traceback
from pathlib import Path
from tools import realweb10_protocol as protocol
from tools import realweb10_train as training
from tools.realweb4_env import dump
ROOT=Path(__file__).resolve().parents[1];RUN=ROOT/'run10';EXP=ROOT/'experiment10'
def free():
    import torch
    gc.collect();torch.cuda.empty_cache()
def evaluate(w,dev,path,name,deadline):
    from peft import PeftModel
    b,t=w.load();m=PeftModel.from_pretrained(b,path) if path else b;m.eval();p=w.Policy(m,t);p.deadline=deadline
    stats=w.evaluate(dev,p,name,RUN/('development-'+name+'.jsonl'));del b,t,m,p;free();return stats
def main():
    started=time.time();RUN.mkdir(exist_ok=True);c=json.loads((EXP/'config.json').read_bytes());deadline=time.monotonic()+c['gpu_cap_seconds']
    w=protocol.configure(ROOT);w.RUN=RUN;w.EXP=EXP;ts=w.tasks();dev=[t for t in ts if t['split']=='validation']
    try:
        from tools import realweb7_runtime as smoke
        smoke.RUN=RUN;smoke.smoke(w,dict(path=c['sft_path']),min(deadline,time.monotonic()+900))
        base=evaluate(w,dev,None,'base',deadline);dump(RUN/'baseline.json',base)
        sft=evaluate(w,dev,c['sft_path'],'SFT',deadline);dump(RUN/'sft.json',sft)
        receipt=training.train(w,ts,sft,c,deadline-600,RUN/'grpo')
        selected=receipt['best'] or (receipt['checks'][-1] if receipt['checks'] else None)
        actual=evaluate(w,dev,selected['path'],'GRPO',deadline) if selected else None
        dump(RUN/'results.json',dict(status='TRAINING_ENDED',base=base,sft=sft,grpo=actual,
            selected=selected,safe_trained_checkpoint=receipt['best'] is not None,development_only=True,
            training=receipt,seconds=time.time()-started,api_calls=0))
    except Exception as exc:
        traceback.print_exc();dump(RUN/'error.json',dict(error_type=type(exc).__name__,seconds=time.time()-started));raise
if __name__=='__main__':main()
