"""Publish a small navigable delivery without copying 195 large adapters again."""
import json,shutil,hashlib
from pathlib import Path
from tools.realweb15_prepare import ROOT,OUT,dump,digest
from tools.realweb9_delivery_audit import secrets

def main():
    audit=json.loads((OUT/'delivery_audit.json').read_bytes())
    if not audit['passed']:raise ValueError('Delivery audit has not passed')
    dest=ROOT/'results/per_cluster_adaptation.v15';dest.mkdir(exist_ok=True)
    names=['FINAL_REPORT.md','index.html','comparison.csv','comparison.json','per_cluster.csv','per_cluster.json','cost_summary.json','historical_cost_snapshot.json','paired_changes.json','grpo_vs_sft.json','failure_cases.json','plain_conclusion.json','delivery_audit.json','model_hashes.json','delivery_sources.json','config.json','partitions.json','data_audit.json','resource_amendment.json']
    for name in names:shutil.copy2(OUT/name,dest/name)
    models=[]
    for record in json.loads((OUT/'downloaded/run15/results.json').read_bytes())['results']:
        for method in ('sft','grpo','opd'):
            folder=OUT/'downloaded/run15'/record['cluster_id']/method/'adapter'
            models.append(dict(cluster_id=record['cluster_id'],method=method,adapter_path=str(folder),model_sha256=digest(folder/'adapter_model.safetensors')))
    dump(dest/'model_index.json',models)
    dump(dest/'artifact_locations.json',dict(raw_results=str(OUT/'downloaded/run15/results.json'),models=str(OUT/'downloaded/run15'),training_log=str(OUT/'downloaded/training.log'),verification_log=str(OUT/'downloaded/verification.log'),teacher_ledger=str(OUT/'teacher/ledger.json'),tasks=str(OUT/'tasks.json'),reload_checks=str(OUT/'downloaded/run15/reload_checks.json')))
    readme='''# 每簇独立适配：最终交付

打开 [结果展示页](index.html) 或 [中文总报告](FINAL_REPORT.md)。四模型汇总见 [comparison.csv](comparison.csv)，逐簇结果见 [per_cluster.csv](per_cluster.csv)。

共65簇、1492页；650页适配、195页选择、647页留出评测。每簇独立从同一Qwen3-8B开始，三种训练方案共195份LoRA adapter。每个adapter只针对对应簇，不是一个通用共享Actor。

模型和完整轨迹保存在 ../../outputs/realweb_training.v15/downloaded/run15，各簇下 sft/adapter、grpo/adapter、opd/adapter。绝对路径和SHA256见 model_index.json。部署需同时加载原固定revision的Qwen3-8B基础模型、对应adapter及本项目受限候选动作工具；adapter不是独立完整基础模型，也不直接生成网页正文。模型加载与真实行为复现代码见 ../../tools/realweb15_verify.py。

原始网页、代表页及适配/选择/评测划分见 artifact_locations.json 中的tasks。API Teacher参考是silver，不保证等同人工金标。本轮留出页没有参与本轮更新，但属于历史已用数据，不是全新独立holdout。

训练日志和模型重载日志路径见 artifact_locations.json。完整产物哈希与秘密扫描结果见 delivery_audit.json；发布文件清单见 release_hashes.json。全部失败结果保留在 failure_cases.json。

本轮训练已结束，不再追加API或GPU训练。历史共享Actor的 results/latest 保留，未被本轮交付覆盖。
'''
    (dest/'README.md').write_text(readme,encoding='utf8')
    needles=secrets();checked=0
    for p in dest.iterdir():
        if p.is_file():
            checked+=1
            if any(v in p.read_bytes() for v in needles):raise ValueError('Secret in delivery file: '+p.name)
    dump(dest/'release_hashes.json',dict(files={p.name:digest(p) for p in dest.iterdir() if p.is_file() and p.name!='release_hashes.json'},configured_secret_scan_passed=True,files_scanned=checked))
    print(json.dumps(dict(published=str(dest),models=len(models),files_scanned=checked),ensure_ascii=False))
if __name__=='__main__':main()
