"""Reload every delivered cluster adapter and reproduce held-page greedy behavior."""
import json,time,gc
from pathlib import Path
from copy import deepcopy
from tools import realweb15_runtime as rt
from tools import realweb10_protocol as protocol
from tools import realweb8_protocol as score
from tools import realweb4_env as env
from tools import realweb7_grpo as memory
from tools.realweb4_env import dump
ROOT=Path(__file__).resolve().parents[1];RUN=ROOT/'run15'
def main():
    import torch
    from peft import get_peft_model,LoraConfig,set_peft_model_state_dict
    from safetensors.torch import load_file
    started=time.time();w=protocol.configure(ROOT);score.quality=rt.quality;env.quality=rt.quality;w.quality=rt.quality
    tasks={t['id']:t for t in json.loads((ROOT/'experiment15/tasks.json').read_bytes())};results=json.loads((RUN/'results.json').read_bytes());base,tok=w.load()
    m=get_peft_model(base,LoraConfig(r=16,lora_alpha=32,lora_dropout=0.,target_modules=['q_proj','k_proj','v_proj','o_proj'],task_type='CAUSAL_LM'));memory.prepare_training(m);p=rt.Policy(m,tok);p.deadline=time.monotonic()+3600
    checks=json.loads((RUN/'reload_checks.json').read_bytes())['checks'] if (RUN/'reload_checks.json').exists() else []
    done={(x['cluster_id'],x['method']) for x in checks if x['matched']}
    for record in results['results']:
        test=rt.view(tasks[record['cluster_id']],'test')
        for name in ('sft','grpo','opd'):
            if name not in record['methods']:continue
            if (record['cluster_id'],name) in done:continue
            path=RUN/record['cluster_id']/name/'adapter/adapter_model.safetensors';tensors=load_file(str(path));status=set_peft_model_state_dict(m,tensors,adapter_name='default')
            # Non-adapter base missing keys are expected; every LoRA key must load.
            missing=[k for k in status.missing_keys if 'lora_' in k]
            assert not missing and not status.unexpected_keys
            actual,_=rt.infer(w,test,p);expected=record['methods'][name]
            ok=actual['rule']==expected['rule'] and actual['search_steps']==expected['search_steps'] and abs(actual['quality']['score100']-expected['quality']['score100'])<1e-6
            checks.append(dict(cluster_id=record['cluster_id'],method=name,matched=ok));dump(RUN/'reload_checks.json',dict(passed=all(x['matched'] for x in checks),checks=checks,seconds=time.time()-started))
            if not ok:raise ValueError('Adapter behavior reload mismatch')
    print(json.dumps(dict(passed=True,checks=len(checks),seconds=time.time()-started)),flush=True)
if __name__=='__main__':main()
