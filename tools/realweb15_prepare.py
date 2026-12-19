"""Freeze cluster-specific adaptation, selection and evaluation partitions."""
import json, hashlib
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/'outputs/realweb_training.v15'
def digest(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def dump(p,x):p.parent.mkdir(parents=True,exist_ok=True);p.write_text(json.dumps(x,ensure_ascii=False,indent=2),encoding='utf8')
def partition(t):
    refs=list(t['reference_indices']);rest=[i for i in range(len(t['pages'])) if i not in refs]
    rest.sort(key=lambda i:hashlib.sha256(('v15-'+t['pages'][i]['sha256']).encode()).hexdigest())
    return dict(adapt=refs+rest[:7],select=rest[7:10],test=rest[10:],representatives=refs)
def main():
    if (OUT/'config.json').exists():raise ValueError('Experiment exists')
    tasks=json.loads((ROOT/'outputs/realweb_training.v11/tasks.json').read_bytes());seen=set();parts=[]
    for t in tasks:
        p=partition(t);groups=[set(t['pages'][i]['sha256'] for i in p[k]) for k in ('adapt','select','test')]
        assert not any(groups[i]&groups[j] for i in range(3) for j in range(i))
        assert len(p['test'])>=9 and len(p['adapt'])==10 and len(p['select'])==3
        assert not seen.intersection(set.union(*groups));seen.update(set.union(*groups))
        for page in t['pages']:assert digest(page['local_path'])==page['sha256']
        t['adaptation_partition']=p;parts.append(dict(cluster_id=t['id'],historical_split=t['split'],pages={k:[t['pages'][i]['id'] for i in p[k]] for k in p}))
    dump(OUT/'tasks.json',tasks);dump(OUT/'partitions.json',parts)
    c=dict(version='v15-per-cluster-adaptation',base='Qwen3-8B',seed=117,gpu_cap_seconds=21600,
        sft=dict(epochs=3,lr=3e-5,accumulation=2,max_updates=24),
        grpo=dict(groups=6,group_size=4,lr=5e-6,temperature=.7,clip=.15,kl=.04),
        opd=dict(rounds=2,max_states_per_round=3,epochs=3,lr=2e-5,accumulation=2,max_updates_per_round=8),
        api=dict(model='qwen3.8-max',max_calls=390,max_cost_cny=50,input_price_per_million=12,output_price_per_million=36,max_output=800,max_request_chars=24000),
        decision='select on selection pages only: severe, quality then steps; actual trained checkpoints retained even when inferior',
        scope='65 existing clusters; independent base initialization per cluster; historical data not fresh independent corpus test',
        teacher='new on-policy hard-label Qwen3.8-max visible-state guidance; existing per-page references are silver',
        comparison='23 historical dev subset paired comparison; all65 separate; unchanged raw quality formula')
    dump(OUT/'config.json',c);dump(OUT/'historical.json',json.loads((ROOT/'outputs/realweb_training.v11/comparison.json').read_bytes()))
    dump(OUT/'data_audit.json',dict(passed=True,clusters=len(tasks),unique_pages=len(seen),adapt_pages=650,selection_pages=195,test_pages=sum(len(t['adaptation_partition']['test']) for t in tasks),test_pages_excluded_from_update=True))
    plan=['# 按任务独立适配训练计划','','65个现有任务，每个任务从同一Qwen3-8B基础参数开始。每个任务10页适配（含3代表页）、3页选择checkpoint、剩余9至10页最终评测。所有方案使用相同候选、工具、12步与2次修复上限。','','SFT：既有Teacher逐页参考产生可执行候选监督；LoRA r16/alpha32，3轮最多24更新。GRPO从本任务SFT开始，6组×4条真实工具rollout，clip0.15、KL0.04、lr5e-6；无有效组内差异如实报告。OPD从基础模型开始，两轮学生实际状态、每轮最多3条Qwen3.8-max硬标签、每轮最多8更新。','','选择页只选checkpoint；最终页不进入监督、奖励或搜索反馈。历史开发任务此次也适配，不能称跨任务泛化；与历史统一策略模型在相同最终页重算，原全页表另列。五维质量公式不变，不按期望调整。','','GPU累计最多6小时，不续租；API最多390次/50元，缺usage或网络模型异常停止API分支、保留未知费用预留、不重试。租金未知，报告实际作业用时、tokens与API费用。','','保存每个任务模型、loss、rollout、Teacher来源、参数变化和重载核验。无改善也原样报告，不追加循环。']
    (OUT/'TRAINING_PLAN.md').write_text(chr(10).join(plan)+chr(10),encoding='utf8')
    print(json.dumps(json.loads((OUT/'data_audit.json').read_bytes())))
if __name__=='__main__':main()
