"""Verify the rejected trained candidate loads; never perform further updates."""
import json
import time
from pathlib import Path


def main():
    import torch
    from peft import PeftModel
    from tools.realweb20_recovery import read, write, FixedAdapterPolicy, ROOT, RUN, EXP
    from tools import realweb10_protocol as protocol
    started=time.monotonic()
    if (RUN/'candidate_reload.json').exists():
        raise FileExistsError('Candidate already reloaded')
    result=read(RUN/'result.json')
    w=protocol.configure(ROOT)
    w.EXP,w.RUN=EXP,RUN
    tasks=read(EXP/'tasks.json')
    dev=[t for t in tasks if t['split']=='validation']
    for task in dev:
        for page in task['pages']:
            page['local_path']=str(ROOT/'html'/page['source_path'].rsplit('/',1)[-1])
    w.seed(read(EXP/'config.json')['seed'])
    base,tokenizer=w.load()
    model=PeftModel.from_pretrained(base,str(RUN/'last/policy'),local_files_only=True)
    model.eval()
    policy=FixedAdapterPolicy(model,tokenizer,'default')
    policy.deadline=started+570
    observed=w.evaluate(dev,policy,'OPD v20 rejected candidate reloaded',RUN/'development-candidate-reloaded.jsonl')
    expected=result['training']['checks'][-1]
    keys=('score100','mean_steps','page_coverage','severe_rate','unsafe_publications')
    if any(abs(observed[k]-expected[k])>1e-9 for k in keys):
        raise ValueError('Reloaded candidate differs from training-time evaluation')
    receipt=dict(reloaded=True,metrics=observed,gpu_seconds=time.monotonic()-started,
                 training=False,api_calls=0,adopted=False,
                 peak_memory_bytes=torch.cuda.max_memory_allocated())
    write(RUN/'candidate_reload.json',receipt)
    print(json.dumps(receipt),flush=True)


if __name__=='__main__':
    main()
