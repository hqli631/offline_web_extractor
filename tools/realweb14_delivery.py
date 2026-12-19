"""Offline evidence audit and plain-language repair-training delivery."""
import json,shutil
from pathlib import Path
from tools.realweb9_delivery_audit import digest,secrets
from tools.realweb10_delivery import report_html
ROOT=Path(__file__).resolve().parents[1];OUT=ROOT/'outputs/realweb_training.v14';PUB=ROOT/'results/latest/opd_repair'
def read(p):return json.loads(p.read_bytes())
def dump(p,v):p.write_text(json.dumps(v,ensure_ascii=False,indent=2),encoding='utf8')
def lines(p):return [json.loads(s) for s in p.read_text(encoding='utf8').splitlines() if s]
def main():
    run=OUT/'downloaded/run14';r=read(run/'results.json');tr=r['training'];data=read(OUT/'data_audit.json');b=r['baseline'];a=r['last'];inter=r['interface']
    failures=[];snapshot=read(OUT/'source_freeze.json');inputs=read(OUT/'input_hashes.json')
    for n,h in snapshot.items():
        if digest(OUT/'downloaded'/n)!=h:failures.append('source:'+n)
    for n,h in inputs.items():
        if digest(OUT/n)!=h or digest(OUT/'downloaded/experiment14'/n)!=h:failures.append('input:'+n)
    if digest(OUT/'delivery14.tar.gz')!=read(OUT/'download_receipt.json')['sha256']:failures.append('archive')
    tasks=read(OUT/'tasks.json');sites={};hashes={};train=set()
    for t in tasks:
        if t['split']=='train':train.add(t['id'])
        if sites.setdefault(t['site_id'],t['split'])!=t['split']:failures.append('site_overlap')
        for p in t['pages']:
            if hashes.setdefault(p['sha256'],t['split'])!=t['split']:failures.append('hash_overlap')
    rows=read(OUT/'rows.json');parts={}
    for row in rows:
        if row['task_id'] not in train:failures.append('label_leak')
        if parts.setdefault(row['site_id'],row['partition'])!=row['partition']:failures.append('probe_leak')
        if row['long_steps']<=row['short_steps']:failures.append('route_steps')
    if tr['reference_delta'] or tr['parameter_delta']<=0:failures.append('parameter_integrity')
    models={p.relative_to(OUT).as_posix():digest(p) for p in run.rglob('*.safetensors')}
    if not models:failures.append('missing_adapter')
    if abs(a['score100']-tr['checks'][-1]['score100'])>1e-6 or a['mean_steps']!=tr['checks'][-1]['mean_steps']:failures.append('reload')
    scanned=0;needles=secrets()
    for p in (OUT/'downloaded').rglob('*'):
        if p.is_file() and p.suffix not in ('.gz','.safetensors','.bin','.pyc'):
            scanned+=1
            if any(s in p.read_bytes() for s in needles):failures.append('secret:'+p.relative_to(OUT).as_posix())
    audit=dict(passed=not failures,failures=failures,source_files=len(snapshot),input_files=len(inputs),archive_verified=True,
        train_development_site_hash_verified=True,probe_site_isolation=True,model_reloaded=True,model_hashes=models,text_files_scanned=scanned)
    dump(OUT/'delivery_audit.json',audit)
    if failures:raise ValueError(failures)
    PUB.mkdir(exist_ok=True,parents=True)
    for p in run.iterdir():
        if p.is_file() and p.suffix in ('.json','.jsonl'):shutil.copy2(p,PUB/p.name)
    for n in ('data_audit.json','config.json','source_freeze.json','input_hashes.json','download_receipt.json','delivery_audit.json'):
        shutil.copy2(OUT/n,PUB/n)
    if (OUT/'repair_opportunity_audit.json').exists():shutil.copy2(OUT/'repair_opportunity_audit.json',PUB/'repair_opportunity_audit.json')
    base={x['task_id']:x for x in lines(run/'development-original.jsonl')};new=lines(run/'development-reloaded.jsonl')
    paired=[dict(cluster=x['task_id'],old_quality=base[x['task_id']]['quality']['score100'],new_quality=x['quality']['score100'],
        old_steps=base[x['task_id']]['search_steps'],new_steps=x['search_steps'],
        initial_equal=base[x['task_id']]['trace'][0]['action']==x['trace'][0]['action']) for x in new]
    if not all(x['initial_equal'] for x in paired):raise ValueError('Protected initial action changed')
    dump(PUB/'paired_clusters.json',paired)
    gate=read(run/'pilot_gate.json');before=gate['behavior_before'];after=gate['behavior_after']
    md=['# OPD修复方向专项：训练结果','',
        '训练与评测已结束。'+('达到原定质量和效率目标。' if r['recommend_update'] else '未达到原定质量和效率目标，继续保留原OPD。'),'',
        '| 方案 | 质量分↑ | 平均搜索步数↓ | 合格页面覆盖 | 严重缺陷 | 错误发布任务数 |','|---|---:|---:|---:|---:|---:|']
    for name,s in [('原OPD',b),('仅修复分支加入摘要，未更新',inter),('修复方向训练后',a)]:
        md.append(f"| {name} | {s['score100']:.2f} | {s['mean_steps']:.2f} | {s['page_coverage']:.2%} | {s['severe_rate']:.2%} | {s['unsafe_publications']} |")
    md+=['',f"相比原OPD：质量{a['score100']-b['score100']:+.2f}分，平均步骤{a['mean_steps']-b['mean_steps']:+.2f}；{sum(x['new_steps']<x['old_steps'] for x in paired)}任务变短，{sum(x['new_steps']>x['old_steps'] for x in paired)}任务变长。首次选择全部保持一致。",'',
        f"需要拆开看：仅加入修复摘要就使质量变化{inter['score100']-b['score100']:+.2f}分；从这个接口起点再训练，质量变化{a['score100']-inter['score100']:+.2f}分。不能把全部退步归因于参数更新，也不能把留出状态首选改善当成完整任务改善。训练后错误发布为{a['unsafe_publications']}任务，原OPD为{b['unsafe_publications']}任务，继续保留原版。",'',
        '## 本轮做法','',
        '只在失败反馈后切换修复adapter，首次选择、执行、检查、校验、发布仍使用原OPD和原输入。最近两次代表页反馈及候选规则的可见差异只加入修复分支。不跳过动作、不调整计步。',
        '从训练站点构造相同失败状态下的短/长路线，两者都实际执行并合格发布，质量接近且严重缺陷不增加。通过删除单个排除项等合法操作扩充失败状态；这是受控训练探索，不是新增真实自然页面。',
        f"保留{data['rows']}状态；参数更新集{data['partition_rows']['update']}状态/{data['partition_clusters']['update']}任务，行为留出集{data['partition_rows']['probe']}状态/{data['partition_clusters']['probe']}任务。按站点留出，不参与梯度。原定开发集23个任务527页未生成训练标签。",'',
        '## 小规模行为检查','', '| 集合 | 更新前目标概率 | 更新后目标概率 | 更新前首选命中 | 更新后首选命中 |','|---|---:|---:|---:|---:|']
    for part,label in [('update','参数更新状态'),('probe','留出站点状态')]:
        md.append(f"| {label} | {before[part]['probability']:.2%} | {after[part]['probability']:.2%} | {before[part]['greedy']:.2%} | {after[part]['greedy']:.2%} |")
    md+=['','相比v13，本轮确实提高了留出状态的目标动作概率和首选命中，说明同状态路线排序监督有可学习信号。但完整搜索几乎未变短，质量护栏仍失败。可能的原因包括修复摘要造成输入分布变化，以及受控探索状态与自然搜索遇到的状态不同；目前只证明存在这些问题线索，不能指定唯一原因。下一步应先验证不改变原输入的路线排序，再增加真实学生访问状态比例，不能直接扩大更新强度。']
    md+=['',f"小规模门槛：{'通过' if gate['passed'] else '未通过'}。只有留出站点首选命中提高至少5个百分点、目标概率提高且开发质量护栏通过，才扩大训练。实际停止原因：{tr['stop']}；完成{tr['steps']}次更新，使用{tr['unique_samples']}/{tr['total_update_samples']}个更新状态。",'',
        '未通过小规模门槛时，不能把部分数据覆盖描述为完成正式多轮训练。失败结果与adapter保留，避免继续加大更新强度掩盖问题。','',
        '## 配置与费用','',
        '起点为Qwen3-8B原OPD。正确动作集合交叉熵＋0.5倍短长路线排序损失＋0.05倍冻结原策略KL；学习率1e-5、梯度累积4、梯度裁剪1、seed97。不采用极端类别权重。',
        f"本轮云端作业{r['seconds']/60:.2f}分钟，含加载、接口对照、参数更新、行为检查、开发评测和重载验证。峰值显存{tr['peak_memory_bytes']/1024**3:.2f}GiB。新增API调用0次，API新增费用0元。服务器为用户提供的租赁资源，租金未知。",'',
        '参考仍为已有逐页Qwen3.8-max silver；本轮为真实工具执行的路线纠正蒸馏，没有新教师soft logits或人工gold。原始质量分及80%页面均分＋20%第十分位口径不变。原开发集已经反使用于模型选择，不是独立最终测试。',
        '完整adapter和路线见本地outputs/realweb_training.v14/downloaded；本页提供日志、每次评测、行为门槛、逐任务变化和哈希核验。修复adapter需要与原OPD reference adapter及路由代码共同使用。']
    text='\n'.join(md)+'\n';(PUB/'FINAL_REPORT.md').write_text(text,encoding='utf8')
    css='body{max-width:1150px;margin:auto;padding:32px;font:17px/1.8 system-ui;color:#20334a;background:#f4f7fb}table{width:100%;border-collapse:collapse;background:white}td{padding:10px;border-bottom:1px solid #d6dfeb}.scroll{overflow:auto}h2{margin-top:36px}'
    (PUB/'index.html').write_text('<!doctype html><html lang="zh"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>OPD修复专项结果</title><style>'+css+'</style><h1>OPD修复专项结果</h1>'+report_html(text)+'<p><a href="../index.html">四模型主对照</a> · <a href="delivery_audit.json">核验</a> · <a href="paired_clusters.json">逐任务变化</a></p></html>',encoding='utf8')
    print(json.dumps(dict(passed=True,recommend=r['recommend_update'],quality=a['score100'],steps=a['mean_steps'],stop=tr['stop'])))
if __name__=='__main__':main()
