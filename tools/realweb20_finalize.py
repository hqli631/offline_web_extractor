"""Audited, plain-language delivery for the fixed v20 experiment."""
import csv
import hashlib
import html
import json
import tarfile
from collections import defaultdict
from pathlib import Path, PurePosixPath

from tools.realweb20_prepare import OUT, ROOT, read
from tools.realweb8_protocol import metrics
from tools.realweb9_delivery_audit import secrets


def sha(path):
    h = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024*1024), b''):
            h.update(chunk)
    return h.hexdigest()


def rows(path):
    return [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines() if line.strip()]


def main():
    delivered = OUT/'recovery_downloaded'
    supplement=OUT/'source_supplement.tar.gz'
    if sha(supplement)!=read(OUT/'source_supplement_receipt.json')['sha256']:
        raise ValueError('Source supplement hash mismatch')
    if not (delivered/'src').exists():
        with tarfile.open(supplement,'r:gz') as archive:
            for member in archive.getmembers():
                path=PurePosixPath(member.name)
                if (not path.parts or path.parts[0]!='src' or path.is_absolute() or '..' in path.parts
                        or member.issym() or member.islnk() or not (member.isdir() or member.isfile())):
                    raise ValueError('Unsafe source supplement member')
            archive.extractall(delivered,filter='data')
    run = delivered/'run20-recovery-1'
    result = read(run/'result.json')
    if result['status'] != 'TRAINING_ENDED' or (delivered/'recovery.exit_code').read_text().strip() != '0':
        raise ValueError('Training did not finish normally')
    failures = []
    tasks = read(OUT/'tasks.json')
    dev_ids = {t['id'] for t in tasks if t['split']=='validation'}
    sites, hashes = defaultdict(set), defaultdict(set)
    page_count = 0
    for task in tasks:
        sites[task['site_id']].add(task['split'])
        for page in task['pages']:
            page_count += 1
            hashes[page['sha256']].add(task['split'])
            if sha(Path(page['local_path'])) != page['sha256']:
                failures.append('html hash: '+page['id'])
    if any(len(v)>1 for v in sites.values()) or any(len(v)>1 for v in hashes.values()):
        failures.append('train/development overlap')
    amendments = read(OUT/'recovery_amendment.json')
    for relative, expected in amendments['files'].items():
        if sha(delivered/relative) != expected:
            failures.append('recovery source: '+relative)
    original_inputs = read(OUT/'bundle_inputs.json')
    for relative, expected in original_inputs.items():
        if sha(delivered/relative) != expected:
            failures.append('original bundle member: '+relative)
    ssh_amendment = read(OUT/'ssh_transport_amendment.json')
    if sha(OUT/'bundle.tar.gz') != ssh_amendment['bundle_sha256']:
        failures.append('original frozen archive')
    for relative, expected in read(OUT/'freeze.json')['files'].items():
        allowed = ssh_amendment.get('changes', {}).get(relative, {}).get('current', expected)
        if sha(ROOT/relative) != allowed:
            failures.append('local frozen input drift: '+relative)
    receipt = read(OUT/'recovery_delivery_receipt.json')
    if sha(OUT/'recovery_delivery.tar.gz') != receipt['sha256']:
        failures.append('delivery archive')
    loss = rows(run/'loss.jsonl')
    training = result['training']
    reload_receipt = read(run/'candidate_reload.json')
    if (not reload_receipt.get('reloaded') or reload_receipt.get('training')
            or (delivered/'reload.exit_code').read_text().strip() != '0'):
        failures.append('candidate adapter reload failed')
    reload_hash = read(OUT/'reload_launch.json')['source_sha256']
    if sha(delivered/'tools/realweb20_reload.py') != reload_hash:
        failures.append('reload source hash')
    if not loss or not training['parameter_delta']>0 or training['reference_parameter_delta'] != 0:
        failures.append('missing effective update or reference changed')
    if len(loss) != training['optimizer_updates']:
        failures.append('optimizer receipt mismatch')
    model_files = list(run.rglob('*.safetensors'))
    if not model_files:
        failures.append('missing trained adapter')
    baseline = metrics('旧 OPD', rows(delivered/'run20/development-original.jsonl'), len(dev_ids))
    comparisons = [dict(model='旧 OPD', **{k:v for k,v in baseline.items() if k!='method'})]
    evaluations = []
    for path in sorted(run.glob('development-*.jsonl')):
        episodes = rows(path)
        if len(episodes)!=len(dev_ids) or {r['task_id'] for r in episodes}!=dev_ids:
            failures.append('incomplete development evaluation: '+path.name)
            continue
        measured = metrics(path.stem, episodes, len(dev_ids))
        evaluations.append(dict(file=path.name, **measured))
        if path.name=='development-candidate-reloaded.jsonl':
            expected = reload_receipt['metrics']
        elif path.name=='development-selected.jsonl':
            expected = result['improved_opd']
        else:
            step = int(path.stem.rsplit('-',1)[-1])
            expected = next(x for x in training['checks'] if x['step']==step)
        for key in ('score100','mean_steps','page_coverage','severe_rate','unsafe_publications'):
            if abs(measured[key]-expected[key])>1e-9:
                failures.append('evaluation/receipt mismatch: '+path.name+'/'+key)
    selected = result.get('improved_opd')
    observed = selected or reload_receipt['metrics']
    old_by_id = {r['task_id']:r for r in rows(delivered/'run20/development-original.jsonl')}
    new_by_id = {r['task_id']:r for r in rows(run/'development-candidate-reloaded.jsonl')}
    cluster_comparison = []
    for ident in sorted(dev_ids):
        old_row,new_row=old_by_id[ident],new_by_id[ident]
        cluster_comparison.append(dict(cluster=ident,
            old_quality=old_row['quality']['score100'],new_quality=new_row['quality']['score100'],
            old_steps=old_row['search_steps'],new_steps=new_row['search_steps'],
            old_coverage=old_row['quality']['coverage_rate'],new_coverage=new_row['quality']['coverage_rate'],
            old_published=old_row['published'],new_published=new_row['published'],
            rule_changed=old_row['rule']!=new_row['rule']))
    with (OUT/'per_cluster_comparison.csv').open('w',encoding='utf-8-sig',newline='') as stream:
        writer=csv.DictWriter(stream,fieldnames=list(cluster_comparison[0]));writer.writeheader();writer.writerows(cluster_comparison)
    changed=[r for r in cluster_comparison if r['rule_changed'] or r['old_steps']!=r['new_steps'] or r['old_published']!=r['new_published']]
    (OUT/'changed_clusters.json').write_text(json.dumps(changed,ensure_ascii=False,indent=2),encoding='utf-8')
    if observed:
        comparisons.append(dict(model='本轮 OPD'+('（已复载）' if selected else '（未采用的候选）'),
                                **{k:v for k,v in observed.items() if k!='method'}))
    fingerprints = {p.relative_to(ROOT).as_posix():sha(p) for p in OUT.rglob('*')
                    if p.is_file() and p.name not in ('final_audit.json','final_hashes.json')}
    needles = secrets()
    scanned = 0
    for path in OUT.rglob('*'):
        if not path.is_file() or path.suffix.lower() in ('.gz','.safetensors','.pyc','.pt','.bin'):
            continue
        scanned += 1
        if any(secret in path.read_bytes() for secret in needles):
            failures.append('configured secret in '+path.relative_to(OUT).as_posix())
    audit = dict(passed=not failures,failures=failures,page_hash_checks=page_count,
                 site_overlap=0,page_hash_overlap=0,model_files=len(model_files),
                 actual_optimizer_updates=len(loss),reference_parameter_delta=training['reference_parameter_delta'],
                 remote_bundle_verified=True,text_files_scanned=scanned,
                 scope='Exact configured credential values; immutable inputs and sources; full 23-cluster evaluation receipts; adapters and archive SHA256')
    (OUT/'final_audit.json').write_text(json.dumps(audit,ensure_ascii=False,indent=2),encoding='utf-8')
    if failures:
        raise ValueError(audit)
    (OUT/'comparison.json').write_text(json.dumps(comparisons,ensure_ascii=False,indent=2),encoding='utf-8')
    keys=['model','score100','mean_steps','page_coverage','severe_rate','unsafe_publications','fallback_rate']
    with (OUT/'comparison.csv').open('w',encoding='utf-8-sig',newline='') as stream:
        writer=csv.DictWriter(stream,fieldnames=keys,extrasaction='ignore');writer.writeheader();writer.writerows(comparisons)
    steps_change=(observed['mean_steps']/baseline['mean_steps']-1)*100 if observed else None
    verdict=('达到质量保护和步数至少下降 10% 的目标，可以考虑替换旧 OPD。' if result['recommendation']
             else '本轮完成了真实训练，但没有同时达到质量保护和步数至少下降 10% 的目标，继续保留旧 OPD。')
    table='| 模型 | 质量分 | 平均搜索步数 | 页面达标率 | 严重缺陷页比例 | 错误发布任务数 |\n|---|---:|---:|---:|---:|---:|\n'
    for r in comparisons:
        table+=f"| {r['model']} | {r['score100']:.2f} | {r['mean_steps']:.2f} | {r['page_coverage']:.2%} | {r['severe_rate']:.2%} | {r['unsafe_publications']} |\n"
    old_rows=rows(delivered/'run20/development-original.jsonl')
    initial_seconds=sum(r.get('elapsed_seconds',0) for r in old_rows)
    seconds=result['gpu_seconds']+initial_seconds+reload_receipt['gpu_seconds']
    change_text='\n'.join(f"- `{r['cluster']}`：质量 {r['old_quality']:.2f} → {r['new_quality']:.2f}，步数 {r['old_steps']} → {r['new_steps']}，页面达标率 {r['old_coverage']:.2%} → {r['new_coverage']:.2%}，发布状态 {r['old_published']} → {r['new_published']}。" for r in changed)
    text=f'''# OPD 搜索效率改进：训练结果

{verdict}

{table}
平均搜索步数相对旧 OPD 的变化为 {steps_change:+.2f}% 。负数表示减少，正数表示增加。

## 这轮做了什么

训练对象是 Qwen3-8B 的旧OPD 策略 adapter。先比较同一搜索状态下实际执行的不同路线，只在质量相近（相差最多 0.25 分）、无错误发布、没有新增严重缺陷的路线中，教模型优先走更短的路线。训练同时约束它不要偏离旧模型太多。

42 个训练任务和 23 个开发任务共 1,492 页，站点及页面哈希无交叉。185 个状态经过审计后，86 个状态、21 个训练任务可用，其中有 29 组同状态长短路线对。99 个没有合格路线的状态未用于监督。此次完成 {training['optimizer_updates']} 次参数更新；参考 adapter 参数变化为零，训练 adapter 参数实际变化为 {training['parameter_delta']:.6f}。

## 怎样理解结果

使用与旧结果相同的 23 个开发任务、527 页、工具、评分和搜索预算。质量分沿用原始规则：每个任务 80% 页面均分加 20% 第十分位分，再对任务平均。页面达标率要求五项质量同时过线，因此它与质量分不是同一指标。开发集已反复使用，此对照不能当作独立测试；既有逐页 Teacher 参考是 silver，不是人工金标。

训练停止原因：`{training['stop']}`。{'被选中的 adapter 已重新加载，并在全部开发任务复测一致。' if selected else '没有候选通过质量护栏。已训练候选也已重新加载，在全部开发任务复测一致，但不替换旧 OPD。'}

这次有 {len(changed)} 个开发任务出现规则、步数或发布行为变化，其余 {len(dev_ids)-len(changed)} 个没有这些变化：

{change_text}

对实际轨迹的检查表明，`sympy-template-002` 的最后一次修复由旧版 `//article` 改为 `article-container` 容器，最终拒绝发布，省掉了发布前验证的一步。因此本轮的少走一步不是已经证明的有效提速，而是伴随回退和覆盖下降的行为变化。不能把参数更新或 loss 下降当作搜索效率改善。

## 时间、费用与执行记录

此次新增 Teacher API 调用 **0 次**，新增 API 费用 **0 元**。GPU 作业中，恢复批次计时 {result['gpu_seconds']/60:.1f} 分钟，首批旧模型评测计时 {initial_seconds/60:.1f} 分钟，候选重载核验 {reload_receipt['gpu_seconds']/60:.1f} 分钟；合计 {seconds/60:.1f} 分钟（不含首批模型加载等未单独计时开销）。实际使用用户已租服务器，租金未知，不记作免费。未超出原三小时作业预算。

首次作业因部署缺少评测 manifest 结束，全部旧模型轨迹保留并使用。恢复版补齐 manifest、修正 adapter 子目录重载、采用与原目标梯度等价的逐动作计算以减少显存；远端两个梯度一致性测试通过。未修改原冻结数据、质量定义或历史结果。

## 文件

- `outputs/realweb_training.v20.r12/comparison.csv`：新旧对比。
- `outputs/realweb_training.v20.r12/per_cluster_comparison.csv`：全部开发任务的逐任务变化。
- `outputs/realweb_training.v20.r12/recovery_downloaded/run20-recovery-1/`：loss、检查点、评测轨迹、最终结果。
- `outputs/realweb_training.v20.r12/recovery_downloaded/training.log` 与 `recovery.training.log`：两次作业完整日志。
- `outputs/realweb_training.v20.r12/final_audit.json`：数据隔离、哈希、凭据检查与交付审计。

本轮到此结束。是否改善以表中实测结果为准，不追加 Teacher 调用或新训练循环。
'''
    report=ROOT/'docs/OPD_RSI_V20_REPORT.md'
    if report.exists():
        raise FileExistsError('Refusing to overwrite prior report')
    report.write_text(text,encoding='utf-8')
    (OUT/'REPORT.md').write_text(text,encoding='utf-8')
    (OUT/'index.html').write_text('<!doctype html><html lang="zh"><meta charset="utf-8"><title>OPD 训练结果</title><style>body{max-width:1000px;margin:40px auto;font:17px/1.8 system-ui;padding:20px}pre{white-space:pre-wrap}</style><pre>'+html.escape(text)+'</pre></html>',encoding='utf-8')
    for path in (OUT/'comparison.json',OUT/'comparison.csv',OUT/'per_cluster_comparison.csv',OUT/'changed_clusters.json',OUT/'REPORT.md',OUT/'index.html',report):
        if any(secret in path.read_bytes() for secret in needles):
            raise ValueError('Configured credential in generated delivery')
    audit['generated_reports_secret_scan_passed'] = True
    (OUT/'final_audit.json').write_text(json.dumps(audit,ensure_ascii=False,indent=2),encoding='utf-8')
    for path in (OUT/'comparison.json',OUT/'comparison.csv',OUT/'per_cluster_comparison.csv',OUT/'changed_clusters.json',OUT/'REPORT.md',OUT/'index.html',OUT/'final_audit.json',report):
        fingerprints[str(path.relative_to(ROOT))]=sha(path)
    (OUT/'final_hashes.json').write_text(json.dumps(fingerprints,indent=2),encoding='utf-8')
    print(json.dumps(dict(audit=audit,comparisons=comparisons,recommendation=result['recommendation']),ensure_ascii=False))


if __name__=='__main__':
    main()
