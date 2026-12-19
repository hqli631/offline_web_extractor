"""Read-only comparison; reconstruct phase wall windows from preserved file times."""
import json
from pathlib import Path
from tools.realweb15_prepare import ROOT,OUT,dump

def main():
    j=json.loads((OUT/'comparison.json').read_bytes())
    windows={k:[] for k in ('sft','grpo','opd')}
    for d in (OUT/'downloaded/run15').iterdir():
        if not d.is_dir():continue
        for method,left,right in [('sft','sft_rows.json','sft/receipt.json'),('grpo','test-sft.json','grpo/receipt.json'),('opd','test-grpo.json','test-opd.json')]:
            a,b=d/left,d/right
            if a.exists() and b.exists():windows[method].append(dict(cluster_id=d.name,seconds=b.stat().st_mtime-a.stat().st_mtime))
    old_grpo=json.loads((ROOT/'outputs/realweb_training.v10/downloaded/run10/results.json').read_bytes())['seconds']
    rows=[]
    for old,new in zip(j['historical_shared_matched_pages'],j['historical_dev_subset']):
        rows.append(dict(model=new['model'],shared_quality=old['quality_score'],independent_quality=new['quality_score'],quality_change=new['quality_score']-old['quality_score'],shared_steps=old['mean_steps'],independent_steps=new['mean_steps'],steps_change=new['mean_steps']-old['mean_steps']))
    result=dict(comparison=rows,scope='23 historical development clusters / 228 identical held pages; historical models previously selected on development; descriptive comparison, not causal evidence',phase_windows={k:dict(clusters=len(v),total_seconds=sum(x['seconds'] for x in v),details=v) for k,v in windows.items()},timing_warning='File modification windows restored from remote archives, approximate wall time, not GPU busy time. SFT excludes supervision construction and later evaluation. GRPO includes rollout and optimizer work. OPD includes API waiting, selection and evaluation, plus any suspension within window. No exact per-method training timers were instrumented.',historical_grpo_job_seconds=old_grpo,historical_sft=dict(actual_seconds=None,optimizer_updates=588,job_cap_seconds=7200,stop='time_cap'),historical_opd_actual_seconds=None)
    dump(OUT/'mode_comparison.json',result)
    print(json.dumps(dict(comparison=rows,approximate_phase_minutes={k:sum(x['seconds'] for x in v)/60 for k,v in windows.items()},historical_grpo_minutes=old_grpo/60),ensure_ascii=False))
if __name__=='__main__':main()
