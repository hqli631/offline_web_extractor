"""Deliver distinct new/old OPD results and verify artifacts without changing old runs."""
import csv
import hashlib
import html
import json
from collections import Counter
from pathlib import Path
from statistics import mean

from tools.realweb21_prepare import ROOT,OUT,write
from tools.realweb9_delivery_audit import secrets,digest


def read(p):return json.loads(p.read_bytes())


def traces(p):return [json.loads(x) for x in p.read_text(encoding='utf-8').splitlines() if x]


def breakdown(rows):
    actions=Counter();attempts=0
    for r in rows:
        assert r['search_steps']==len(r['trace'])
        for s in r['trace']:
            a=s['action'];key=a['action']
            if key=='run_rule':key+=':'+a['params']['tool']
            actions[key]+=1
            attempts+=key=='run_rule:execute_reference'
    good=[r for r in rows if r['success']]
    return dict(clusters=len(rows),total_steps=sum(actions.values()),actions=dict(actions),
        rule_attempts=attempts,mean_attempts=attempts/len(rows),published=sum(r['published'] for r in rows),
        successful_publishes=len(good),early_rejects=sum(r['search_steps']==4 and not r['published'] for r in rows),
        successful_mean_steps=mean(r['search_steps'] for r in good) if good else None)


def main():
    run=OUT/'downloaded'/('run21-final' if (OUT/'downloaded/run21-final/result.json').exists() else 'run21')
    r=read(run/'result.json');receipt=read(run/'training_receipt.json')
    if r['status']!='TRAINING_ENDED':raise ValueError('Training did not complete')
    old,new=r['baseline'],r['new_opd']
    selected_audit=read(run/'selected_adapter_audit.json')
    assert selected_audit['passed'] and selected_audit['selected_parameter_delta_l1']>0
    target_audit=read(OUT/'target_direction_audit.json')
    assert target_audit['passed'] and target_audit['states']==598
    a,b=traces(run/'development-old.jsonl'),traces(run/'development-new.jsonl')
    ids={x['task_id'] for x in a}
    assert len(a)==len(b)==23 and ids=={x['task_id'] for x in b}
    previous=traces(ROOT/'results/latest/episodes/opd.jsonl')
    assert {x['task_id'] for x in previous}==ids
    # Compare current original replay with the authoritative unchanged old run.
    byprev={x['task_id']:x for x in previous}
    for row in a:
        p=byprev[row['task_id']]
        assert abs(row['quality']['score100']-p['quality']['score100'])<1e-6
        assert row['search_steps']==p['search_steps']
        assert row['rule']==p['rule'] and row['published']==p['published']
        assert [s['action'] for s in row['trace']]==[s['action'] for s in p['trace']]
    byold={x['task_id']:x for x in a}
    pairs=[]
    for row in b:
        p=byold[row['task_id']]
        pairs.append(dict(cluster=row['task_id'],old_quality=p['quality']['score100'],
            new_quality=row['quality']['score100'],old_steps=p['search_steps'],new_steps=row['search_steps'],
            old_published=p['published'],new_published=row['published'],old_success=p['success'],new_success=row['success'],
            old_coverage=p['quality']['coverage_rate'],new_coverage=row['quality']['coverage_rate'],
            old_severe=p['quality']['severe_rate'],new_severe=row['quality']['severe_rate'],
            rule_changed=p['rule']!=row['rule'],
            action_sequence_changed=[s['action'] for s in p['trace']]!=[s['action'] for s in row['trace']]))
    both=[x for x in pairs if x['old_success'] and x['new_success']]
    lost_successes=[x['cluster'] for x in pairs if x['old_success'] and not x['new_success']]
    publication_guard=dict(passed=not lost_successes,lost_previously_successful_clusters=lost_successes,
        scope='additional delivery interpretation: shorter search must not discard an old successful publication')
    write(OUT/'publication_guard.json',publication_guard)
    r['internal_training_recommendation']=r['recommend']
    r['recommend']=bool(r['recommend'] and publication_guard['passed'])
    changed=[x for x in pairs if abs(x['old_quality']-x['new_quality'])>1e-6
             or x['old_steps']!=x['new_steps'] or x['old_published']!=x['new_published'] or x['rule_changed']
             or x['action_sequence_changed']]
    details=dict(old=breakdown(a),new=breakdown(b),same_successful_clusters=len(both),
        old_steps_on_common_success=mean(x['old_steps'] for x in both) if both else None,
        new_steps_on_common_success=mean(x['new_steps'] for x in both) if both else None,
        rule_changed_clusters=sum(x['rule_changed'] for x in pairs),
        action_sequence_changed_clusters=sum(x['action_sequence_changed'] for x in pairs),
        changed_clusters=changed,per_cluster=pairs)
    write(OUT/'step_analysis.json',details)
    with (OUT/'per_cluster_comparison.csv').open('w',encoding='utf-8-sig',newline='') as f:
        writer=csv.DictWriter(f,fieldnames=list(pairs[0]));writer.writeheader();writer.writerows(pairs)
    methods=[]
    for name,label in [('base','基础模型'),('sft','SFT'),('grpo','SFT＋GRPO')]:
        rows=traces(ROOT/f'results/latest/episodes/{name}.jsonl')
        methods.append(dict(model=label,quality=mean(x['quality']['score100'] for x in rows),
                            mean_steps=mean(x['search_steps'] for x in rows)))
    methods += [dict(model='旧OPD',quality=old['score100'],mean_steps=old['mean_steps']),
                dict(model='新OPD（路线软分布蒸馏）',quality=new['score100'],mean_steps=new['mean_steps'])]
    write(OUT/'comparison.json',dict(methods=methods,old=old,new=new,result=r))
    with (OUT/'comparison.csv').open('w',encoding='utf-8-sig',newline='') as f:
        writer=csv.DictWriter(f,fieldnames=['model','quality','mean_steps']);writer.writeheader();writer.writerows(methods)
    quality_delta=new['score100']-old['score100'];step_delta=new['mean_steps']-old['mean_steps']
    reduction=1-new['mean_steps']/old['mean_steps']
    conclusion=('新OPD达到质量保护和至少10%步数下降目标，可推荐继续验证。' if r['recommend']
                else '新OPD尚未同时达到质量保护和至少10%步数下降目标，继续保留旧OPD。')
    if not new['safe']:conclusion+='本轮新候选未通过质量护栏，不能用更短步数宣称成功。'
    if lost_successes:conclusion+='部分旧模型已成功发布的任务在新模型中丢失，步数下降不能直接视为有效效率提升。'
    table='| 模型 | 原始质量分↑ | 平均搜索步数↓ |\n|---|---:|---:|\n'
    for m in methods:table+=f"| {m['model']} | {m['quality']:.2f} | {m['mean_steps']:.2f} |\n"
    amendment_note=('第一阶段第50、100次评测的质量均分和平均步数均未改变。按记录的训练中调整，增加且仅增加一次补训：先补齐未见状态，再提高学习率至2e-6；原90分钟累计GPU上限不变。第二阶段重新创建优化器，不能称原优化器无缝恢复。调整详情与失败检查保留在OPD_V21_AMENDMENT.md和run21-final/中。调整记录中的“行为未变”仅是当时按聚合指标的概括；交付时检查原始轨迹发现局部动作确有变化，见下文。'
                    if r.get('phases')==2 else '本轮未执行额外强度补训。')
    checkpoint_table='| 检查点 | 质量分 | 平均步数 | 通过原质量护栏 |\n|---|---:|---:|---|\n'
    for c in receipt['checks']:
        checkpoint_table+=f"| {c['method']} | {c['score100']:.4f} | {c['mean_steps']:.4f} | {'是' if c['safe'] else '否'} |\n"
    model_file=Path(r['candidate_path']).name
    relative=Path(r['candidate_path']).relative_to(Path('/root/project3-realweb-v21'))
    adapter=OUT/'downloaded'/relative
    if not (adapter/'adapter_model.safetensors').is_file():raise ValueError('Selected adapter not downloaded')
    report=f'''# 新旧OPD训练结果

{conclusion}

新旧OPD质量变化{quality_delta:+.2f}分，平均搜索步数变化{step_delta:+.2f}步（相对减少{reduction:.2%}）。分数直接使用原始结果，没有映射或范围限制。

{table}

## 这次改了什么

旧OPD主要学习教师在某个学生状态下建议的下一动作。新方法对同状态中的全部合法动作分别执行后续路线，先保护质量与安全，再提高短合格路线的目标概率，同时补充及时校验、发布和安全回退监督。模型学习整个合法动作集合上的软分布，不只学习单个标签；旧OPD动作分布作为锚定约束。

软分布来自CPU实际路线执行及已有逐页Qwen3.8-max silver比较，不是Qwen3.8-max原始logits。训练状态来自历史学生轨迹及其选中路线的扩展，本轮未追加实时教师API或新的在线学生采样轮。它是一次基于学生状态重放的路线蒸馏追加实验，不冒称完整语言模型分布的在线蒸馏。

{amendment_note}

这里的路线比较受已有候选规则与工具预算限制，不代表穷举所有可能XPath。本轮与旧OPD训练量不同，不能把变化只归因于某一个单独改动。

## 新旧OPD详细对照

| 指标 | 旧OPD | 新OPD |
|---|---:|---:|
| 质量分 | {old['score100']:.4f} | {new['score100']:.4f} |
| 平均搜索步数 | {old['mean_steps']:.4f} | {new['mean_steps']:.4f} |
| P95搜索步数 | {old['p95_steps']} | {new['p95_steps']} |
| 规则尝试总次数 | {details['old']['rule_attempts']} | {details['new']['rule_attempts']} |
| 发布任务数（含待说明的错误发布） | {details['old']['published']} | {details['new']['published']} |
| 整个任务检查成功的发布数 | {details['old']['successful_publishes']} | {details['new']['successful_publishes']} |
| 首次尝试后拒绝的任务数 | {details['old']['early_rejects']} | {details['new']['early_rejects']} |
| 合格页面覆盖率（任务平均） | {old['page_coverage']:.2%} | {new['page_coverage']:.2%} |
| 严重缺陷率（任务平均） | {old['severe_rate']:.2%} | {new['severe_rate']:.2%} |
| 错误发布任务数 | {old['unsafe_publications']} | {new['unsafe_publications']} |

在新旧都成功的相同{len(both)}个任务上，平均步数分别为{details['old_steps_on_common_success']}、{details['new_steps_on_common_success']}。这些条件统计与全部23个任务平均分开看，避免把提前放弃当成效率提高。

最终规则发生变化的任务数：{details['rule_changed_clusters']}；动作序列发生变化的任务数：{details['action_sequence_changed_clusters']}。参数更新与搜索行为改变分开记录。

为什么仍未提效：选中的新模型虽然在部分任务改变了动作，却仍总共尝试{details['new']['rule_attempts']}次规则，执行{details['new']['total_steps']}个动作，未减少实际搜索工作。提高学习率后的两个检查点均未通过护栏，最后一个还出现明显质量退步。这些证据说明本轮训练没有学出更短且保持质量的搜索路线；它们不能单独证明是数据、锚定约束或学习率中哪一项造成，因为本轮没有分别做消融实验。

额外交付解释检查：原先成功发布而新模型未成功的任务为{lost_successes}。这项检查只约束“是否可以称有效提效”的结论，不改变原始分数或搜索步数，也不修改训练过程和检查点选择。训练程序内部推荐标记与交付解释推荐如有不同，分别保留在原始result.json和comparison.json。

## 训练与成本

- 学生：Qwen3-8B，在旧OPD的LoRA上追加训练；旧模型和历史结果未覆盖。
- 数据：42个训练任务、965页，598个路线监督状态；训练任务每个任务22或23页，仅含允许的train/reference页面。23个开发任务、527页用于本次对照。页面哈希检查{r['checked_page_hashes']}项。
- 更新：{receipt['optimizer_updates']}次，实际覆盖{receipt['unique_states_seen']}/{receipt['dataset_states']}个状态。停止原因：{receipt['stop']}。展示的新候选来自第{r['selected_step']}次更新。
- 交付的新候选相对旧OPD参数变化L1：{selected_audit['selected_parameter_delta_l1']:.6f}；第一阶段末次训练参数变化L1：{receipt['parameter_delta']:.6f}；固定旧策略参数变化：{receipt['reference_parameter_delta']}。第二阶段增量如有发生另见strength_receipt.json；梯度、loss和每次评测见原始日志。
- GPU作业用时（含加载、烟测、训练和评测）：{r['gpu_seconds']/60:.2f}分钟；训练阶段墙钟用时（含期间评测）：{receipt['training_seconds']/60:.2f}分钟；峰值分配显存：{receipt['peak_memory_bytes']/1024**3:.2f}GiB。
- 新增API：0次、0元；历史逐页Teacher参考已有费用不重复计为本轮新增。服务器为用户提供的已租资源，租金未提供，不能称训练免费。
- 训练模型输入计量：{receipt['model_input_tokens']} tokens、{receipt['model_forward_calls']}次前向计算，属于本地模型计算量，不是API计费token。
- 完整更新烟测和独立模型重载均通过。选中模型：`{adapter.relative_to(ROOT).as_posix()}`。
- 冻结监督分布方向复核：{target_audit['states']}个状态、{target_audit['comparable_shorter_route_pairs']}对可比较短路线全部通过；没有把错误发布或放弃合格路线赋予正向监督。这是训练目标检查，不能代替独立语义金标。

## 所有训练检查点

以下保留未被选中的检查点，避免只展示较好的一次。它们是同一训练过程的版本，并非额外模型方案。

{checkpoint_table}

## 分数与适用边界

页面按完整性35%、纯净度30%、结构20%、标题7.5%、格式7.5%评分；每个任务80%页面均分＋20%第十分位，再对任务等权平均。搜索步数仍为原子工具动作，未通过合并动作改变计数。

开发任务已经多次参与选择，不是独立测试。Teacher参考为silver，不是人工真值。训练数据、动作候选和本轮方法都存在范围限制，不能由本次结果推断任意网站泛化。失败和退步任务完整保存在per_cluster_comparison.csv、step_analysis.json及逐步轨迹。

## 文件

本目录含comparison.csv/json、per_cluster_comparison.csv、soft_targets.jsonl、data_audit.json、训练配置、源码快照、全部模型轨迹和adapter。交付校验见delivery_receipt.json、final_audit.json、final_hashes.json。旧四模型主展示不改写，本轮新旧对照单独交付。
'''
    (OUT/'REPORT.md').write_text(report,encoding='utf-8')
    htmlrows=''.join(f"<tr><td>{html.escape(m['model'])}</td><td>{m['quality']:.2f}</td><td>{m['mean_steps']:.2f}</td></tr>" for m in methods)
    page=f'''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>新旧OPD训练对比</title>
<style>body{{font:17px/1.8 system-ui,sans-serif;color:#17243b;background:#eef2f7;margin:0}}main{{max-width:1000px;margin:36px auto;padding:32px;background:white;border-radius:16px}}h1{{line-height:1.3}}table{{width:100%;border-collapse:collapse;margin:24px 0}}th,td{{padding:12px;text-align:left;border-bottom:1px solid #dce3ec}}th{{background:#e9f0fc}}.note{{padding:18px;background:#eff4fb;border-radius:8px}}pre{{white-space:pre-wrap;overflow-wrap:anywhere;font:15px/1.9 system-ui}}a{{color:#1755ac}}</style>
<main><h1>新旧OPD：质量与搜索效率</h1><p class="note">{html.escape(conclusion)}</p><table><thead><tr><th>模型</th><th>质量分</th><th>平均搜索步数</th></tr></thead><tbody>{htmlrows}</tbody></table>
<p>本轮GPU用时{r['gpu_seconds']/60:.1f}分钟，新增API费用0元。23个开发任务、527页；已有逐页Teacher silver参考。</p><p><a href="REPORT.md">完整中文报告</a> · <a href="comparison.csv">对照表</a> · <a href="per_cluster_comparison.csv">逐任务结果</a> · <a href="step_analysis.json">搜索动作拆解</a></p><details><summary>展开完整说明与失败边界</summary><pre>{html.escape(report)}</pre></details></main></html>'''
    (OUT/'index.html').write_text(page,encoding='utf-8')
    # Cover uploaded inputs, all delivered source, logs, model files and new local reports.
    failures=[];source_checks=0
    for rel,sha in read(OUT/'bundle_inputs.json').items():
        if digest(OUT/'downloaded'/rel)!=sha:failures.append(dict(check='remote_source_or_input',path=rel))
        source_checks+=1
    if (OUT/'strength_input_hashes.json').exists():
        amendment=read(OUT/'strength_input_hashes.json')
        assert digest(OUT/'downloaded/tools/realweb21_strength.py')==amendment['source_sha256']
        assert digest(OUT/'config.json')==amendment['original_config_sha256']
        assert digest(OUT/'soft_targets.jsonl')==amendment['original_data_sha256']
    for name in ['tools/realweb21_teacher.py','tools/realweb21_prepare.py','tools/realweb21_runtime.py',
                 'tools/realweb21_remote.py','tools/realweb21_report.py','tools/realweb21_adapter_audit.py',
                 'tools/realweb21_monitor.py','tools/realweb21_strength.py','docs/OPD_V21_PLAN.md',
                 'tools/realweb21_target_audit.py','tools/realweb21_transfer.py',
                 'docs/OPD_V21_AMENDMENT.md',
                 'tests/test_realweb21_teacher.py']:
        source=ROOT/name
        dest=OUT/'local_sources'/name;dest.parent.mkdir(parents=True,exist_ok=True);dest.write_bytes(source.read_bytes())
    needles=secrets()
    local_env=ROOT/'env.local'
    if local_env.exists():
        for line in local_env.read_text(encoding='utf-8-sig').splitlines():
            if '=' in line and not line.lstrip().startswith('#'):
                k,v=line.split('=',1)
                if ('KEY' in k or 'PASSWORD' in k) and len(v.strip())>=6:needles.append(v.strip().strip('\"\'').encode())
    scanned=0
    for p in OUT.rglob('*'):
        if p.is_file() and p.suffix not in ['.gz','.safetensors','.pyc','.bin']:
            scanned+=1
            if any(s in p.read_bytes() for s in needles):failures.append(dict(check='secret',path=p.relative_to(OUT).as_posix()))
    audit=dict(passed=not failures,remote_source_input_checks=source_checks,
        delivery_archive_verified=read(OUT/'delivery_receipt.json')['verified'],old_baseline_exactly_reproduced=True,
        new_checkpoint_independently_reloaded=True,secret_scan_text_files=scanned,
        frozen_target_direction_verified=target_audit['passed'],
        no_gpu_compute_processes_after_training=read(OUT/'termination_receipt.json')['no_compute_processes'],
        scan_scope='exact configured API key/password values; not exhaustive credential detection',failures=failures)
    write(OUT/'final_audit.json',audit)
    if failures:raise ValueError('Final delivery audit failed')
    hashes={p.relative_to(OUT).as_posix():digest(p) for p in OUT.rglob('*') if p.is_file() and p.name!='final_hashes.json'}
    write(OUT/'final_hashes.json',hashes)
    assert all(digest(OUT/k)==v for k,v in hashes.items())
    print(json.dumps(dict(conclusion=conclusion,old_quality=old['score100'],new_quality=new['score100'],
        old_steps=old['mean_steps'],new_steps=new['mean_steps'],hashes_verified=len(hashes),audit=audit),ensure_ascii=False))


if __name__=='__main__':main()
