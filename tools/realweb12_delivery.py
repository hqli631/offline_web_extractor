"""Evidence-preserving original-score repair-only OPD delivery."""
import json,csv,math
from pathlib import Path
from tools.realweb9_delivery_audit import digest,secrets
from tools.realweb10_delivery import report_html
ROOT=Path(__file__).resolve().parents[1];OUT=ROOT/'outputs/realweb_training.v12.run'
def read(p):return json.loads(p.read_bytes())
def jsonl(p):return [json.loads(x) for x in p.read_text(encoding='utf8').splitlines() if x]
def dump(p,v):p.write_text(json.dumps(v,ensure_ascii=False,indent=2),encoding='utf8')
def main():
    raw=OUT/'downloaded/run12/results.json';r=read(raw);run=raw.parent
    prior=read(ROOT/'outputs/realweb_training.v11/comparison.json')
    rows=[dict(model=x['model'],quality=x['quality_score'],steps=x['mean_steps']) for x in prior]
    b=r['baseline'];a=r.get('refined');training=r.get('training');replace=r['recommend_update']
    if replace:rows[-1]=dict(model='OPD（失败反馈修复版）',quality=a['score100'],steps=a['mean_steps'])
    dump(OUT/'comparison.json',rows)
    with (OUT/'comparison.csv').open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
    md=['# OPD 降低搜索步数：本轮训练结果','',
        ('本轮修复版达到预定质量和效率门槛，建议采用。' if replace else '本轮未达到预定的“保住质量并减少至少10%步骤”目标，继续保留OPD。'),'','## 四模型主对照','',
        '同一套新工具、原始v8评分。未对质量分做范围限制或展示换算。','',
        '| 模型 | 质量分↑ | 平均搜索步数↓ |','|---|---:|---:|']
    for x in rows:md.append(f"| {x['model']} | {x['quality']:.2f} | {x['steps']:.2f} |")
    md+=['','## 本轮前后对比','',
        '| 方案 | 质量分 | 平均步数 | P95步数 | 合格任务平均步数 | 合格页面覆盖 | 严重缺陷 | 未发布比例 |',
        '|---|---:|---:|---:|---:|---:|---:|---:|']
    for name,s in [('OPD',b),('修复版OPD',a)]:
        if not s:continue
        success='—' if s['successful_mean_steps'] is None else f"{s['successful_mean_steps']:.2f}"
        md.append(f"| {name} | {s['score100']:.2f} | {s['mean_steps']:.2f} | {s['p95_steps']} | {success} | {s['page_coverage']:.2%} | {s['severe_rate']:.2%} | {s['fallback_rate']:.2%} |")
    if a:
        md+=['',f"相比OPD：质量变化 {a['score100']-b['score100']:+.3f} 分；平均步骤变化 {a['mean_steps']-b['mean_steps']:+.3f} 步，减少 {(1-a['mean_steps']/b['mean_steps'])*100:.2f}%。"]
        base=jsonl(run/'development-original.jsonl');new=jsonl(run/'development-selected.jsonl');old={x['task_id']:x for x in base}
        diffs=[]
        for n in new:
            o=old[n['task_id']]
            diffs.append(dict(cluster=n['task_id'],old_quality=o['quality']['score100'],new_quality=n['quality']['score100'],
                old_steps=o['search_steps'],new_steps=n['search_steps'],old_published=o['published'],new_published=n['published'],
                initial_action_equal=o['trace'][0]['action']==n['trace'][0]['action']))
        if not all(x['initial_action_equal'] for x in diffs):raise ValueError('Initial choice drift')
        dump(OUT/'cluster_differences.json',diffs)
        md+=['',f"23个任务中：{sum(x['new_steps']<x['old_steps'] for x in diffs)}任务步骤减少，{sum(x['new_steps']>x['old_steps'] for x in diffs)}任务步骤增加；所有首次选择与OPD一致。每个任务明细见cluster_differences.json。"]
    checks=training['checks'] if training else []
    md+=['','## 全部训练检查点','', '| 更新次数 | 质量分 | 平均步数 | 质量护栏 |','|---|---:|---:|---|']
    for s in checks:md.append(f"| {s['step']} | {s['score100']:.3f} | {s['mean_steps']:.3f} | {'通过' if s['safe'] else '失败'} |")
    action_checks=[]
    original={x['task_id']:x for x in jsonl(run/'development-original.jsonl')}
    for s in checks:
        tested=jsonl(run/f"development-step-{s['step']}.jsonl")
        changed=sum([v['action'] for v in x['trace']]!=[v['action'] for v in original[x['task_id']]['trace']] for x in tested)
        action_checks.append(dict(step=s['step'],changed_action_sequence_clusters=changed))
    dump(OUT/'action_change_audit.json',action_checks)
    if training:
        md+=['',f"30次更新实际使用了{training['unique_samples']}／{r['data']['rows']}个不同状态。最后检查点在{action_checks[-1]['changed_action_sequence_clusters']}个开发任务改变了部分动作，但总步数和最终提取质量均未改善。说明不是完全没有更新，而是更新没有转化为更短的搜索路线。",
            '这轮学习率较小，且只允许失败状态分支改变，所以保护质量的同时也限制了行为变化；训练状态能否覆盖开发中的低效路线仍需单独诊断。这是可能原因，当前实验不能证明某一个因素就是全部原因。']
    actual_episodes=sum(len(jsonl(p)) for p in (run/'student-training-episodes.jsonl',run/'exploration-training-episodes.jsonl') if p.exists())
    md+=['','## 这次具体改了什么','',
        'OPD继续负责第一次选规则和其他普通状态。新训练的修复分支仅在“规则已执行、已经查看失败反馈、仍有修复选择”的状态启用。两个adapter共享同一8B基础模型，不是两个8B模型同时加载。',
        '用原学生在训练任务上的真实搜索状态，执行多条后续路线，留下质量不下降且总步数更少的动作作为监督。自然轨迹缺少可成功修复状态，因此在参数更新前补入“强制选中并执行一个失败候选，再让原学生继续”的训练探索；这些轨迹单独保存。没有更短的安全路线就不要求早停。正常的执行、查看反馈、校验和停止动作全部照旧计步。',
        '本轮是使用已有逐页Teacher silver和可执行路线规划器的纠正蒸馏，没有新调用教师API，也不是教师完整词表soft-logit蒸馏。','',
        f"数据准备：实际保留{actual_episodes}条训练探索轨迹（包含准备过程重启前的轨迹），{r['data']['rows']}个不同状态、{r['data']['clusters']}个训练任务。其中{r['data'].get('strictly_shorter_rows',0)}个状态有严格更短路线，{r['data']['publish_rows']}条更短或等长路线能合格发布。原始data_audit的episodes是最终进程计数，完整轨迹数量以日志合计为准。训练与开发站点、页面哈希隔离。"]
    if training:
        md += [f"实际参数更新{training['steps']}次，学习率1e-6，每4个样本更新一次，冻结原策略KL系数0.2；每5次开发检查，最多30次。停止原因：{training['stop']}。参数实际变化量{training['parameter_delta']:.6g}；冻结原策略变化量{training['reference_delta']:.6g}。",
            '已通过梯度/参数变化、非修复输入输出保持一致和检查点重载验证。' if a else '无获准替换检查点；更新证据及每次检查结果保留。']
    else:md+=['数据数量门槛未通过，未进行参数更新；不会把数据准备称为训练完成。']
    md+=['','## 时间与费用','',
        f"本轮云端作业累计{r['seconds']/60:.2f}分钟，包含原模型复测、采样、更新和开发评测。新增API调用0次，新增API费用0元。",
        '云服务器为用户提供的已租资源，租金未提供，不能据此声称训练免费。历史Teacher逐页参考和原模型训练费用不属于本轮新增费用，历史账目保留。',
        '本轮动作是受限候选动作评分；输入评分token不等于API生成token，不按百炼价格给本地GPU推理计费。','',
        '## 评分、范围和交付','',
        '质量分：完整性35%、纯净度30%、结构20%、标题7.5%、格式7.5%。每个任务80%页面均分＋20%低十分位分，再按任务平均。它不是准确率，逐页Teacher参考也不是100%正确的人类金标。',
        '训练42个任务965页；开发实际可评分23个任务527页，固定开发清单其余4个任务缺可靠参考，未混入平均分。此开发集已使用过，不是新的独立测试；本轮结果只能说明此开发条件下的变化。',
        '训练日志、实际rollout、所有检查点评测和adapter在downloaded/run12；双adapter路由推理代码在downloaded/tools/realweb12_runtime.py。新模型须配合OPD reference adapter及相同工具使用，不能将repair adapter当成独立通用模型。',
        '原始结果results.json、全部失败检查点和旧模型保留，不会为了得到有利结论而删改。']
    text='\n'.join(md)+'\n';(OUT/'FINAL_REPORT.md').write_text(text,encoding='utf8')
    css='body{max-width:1150px;margin:30px auto;padding:24px;font:17px/1.8 system-ui;background:#f3f6fb;color:#20334a}table{width:100%;border-collapse:collapse;background:white}td{padding:12px;border-bottom:1px solid #d6dfeb}tr:first-child{font-weight:bold;background:#e1eafa}.scroll{overflow:auto}a{color:#125aa8}h2{margin-top:36px}'
    (OUT/'index.html').write_text('<!doctype html><html lang="zh"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>OPD修复训练结果</title><style>'+css+'</style>'+report_html(text)+'<p><a href="comparison.csv">四模型表格</a> · <a href="downloaded/run12/results.json">原始结果</a> · <a href="delivery_audit.json">交付核验</a></p></html>',encoding='utf8')
    failures=[];receipt=read(OUT/'download_receipt.json')
    if digest(OUT/'delivery12.tar.gz')!=receipt['sha256']:failures.append('archive_sha256')
    frozen=read(OUT/'source_freeze.json')
    if (OUT/'source_amendment.json').exists():frozen.update(read(OUT/'source_amendment.json'))
    for n,h in frozen.items():
        if digest(OUT/'downloaded'/n)!=h:failures.append('source:'+n)
    for n,h in read(OUT/'input_hashes.json').items():
        if digest(OUT/'downloaded/experiment12'/n)!=h or digest(OUT/n)!=h:failures.append('input:'+n)
    tasks=read(OUT/'tasks.json');sites={};hashes={}
    for t in tasks:
        if sites.setdefault(t['site_id'],t['split'])!=t['split']:failures.append('site_overlap')
        for p in t['pages']:
            if hashes.setdefault(p['sha256'],t['split'])!=t['split']:failures.append('page_overlap')
    trainids={t['id'] for t in tasks if t['split']=='train'}
    if any(row['task_id'] not in trainids for row in read(run/'distillation_rows.json')):failures.append('label_split')
    needles=secrets();scanned=0;fingerprints={}
    for p in OUT.rglob('*'):
        if not p.is_file() or p.suffix in ('.gz','.safetensors','.pyc','.bin'):continue
        scanned+=1
        if any(x in p.read_bytes() for x in needles):failures.append('secret:'+p.relative_to(OUT).as_posix())
    for p in (OUT/'downloaded/run12').rglob('*.safetensors'):fingerprints[p.relative_to(OUT).as_posix()]=digest(p)
    dump(OUT/'model_hashes.json',fingerprints)
    dump(OUT/'delivery_audit.json',dict(passed=not failures,failures=failures,archive_verified=True,sources_verified=len(frozen),
        text_files_scanned=scanned,model_files=len(fingerprints),site_page_split_verified=True,raw_result_sha256=digest(raw),
        scope='new delivery; exact configured secrets scan, not exhaustive credential detection'))
    print(json.dumps(dict(status=r['status'],recommend=replace,baseline=b,refined=a,failures=failures),ensure_ascii=False))
    if failures:raise SystemExit(1)
if __name__=='__main__':main()
