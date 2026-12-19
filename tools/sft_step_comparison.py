"""Compare frozen action traces offline; never run a model or change scores."""
import hashlib
import json
from collections import Counter
from pathlib import Path
from statistics import mean

ROOT = Path(__file__).resolve().parents[1]
DEST = ROOT / 'outputs/sft_step_comparison.v1'


def main():
    DEST.mkdir(exist_ok=False)
    sources = {}
    models = {}
    summaries = {}
    for name in ['base', 'sft', 'grpo', 'opd']:
        path = ROOT / 'results/latest/episodes' / (name + '.jsonl')
        sources[str(path.relative_to(ROOT))] = hashlib.sha256(path.read_bytes()).hexdigest()
        rows = [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines()]
        models[name] = {r['task_id']: r for r in rows}
        assert len(models[name]) == len(rows) == 23
        counts = Counter()
        attempts = []
        first_pass = 0
        for row in rows:
            assert row['search_steps'] == len(row['trace'])
            trials = []
            for step in row['trace']:
                action = step['action']
                key = action['action']
                if key == 'run_rule':
                    key += ':' + action['params']['tool']
                counts[key] += 1
                if key == 'run_rule:execute_reference':
                    obs = step['tool_observation']
                    obs = obs.get('attempted_reference_quality', obs)
                    trials.append(bool(obs.get('success')))
            attempts.append(len(trials))
            first_pass += bool(trials and trials[0])
        summaries[name] = dict(
            count=len(rows), total_steps=sum(counts.values()),
            mean_steps=mean(r['search_steps'] for r in rows),
            quality=mean(r['quality']['score100'] for r in rows),
            attempts=sum(attempts), attempt_distribution=dict(Counter(attempts)),
            first_representative_pass=first_pass,
            first_attempt_rejects=sum(r['search_steps'] == 4 and not r['published'] for r in rows),
            published=sum(r['published'] for r in rows),
            terminal_success=sum(r['success'] for r in rows),
            unsafe_publications=sum(r['unsafe_publication'] for r in rows),
            invalid_actions=sum(r['invalid_actions'] for r in rows), actions=dict(counts))
    assert all(set(rows) == set(models['sft']) for rows in models.values())
    pairs = []
    for key, sft in models['sft'].items():
        opd = models['opd'][key]
        pairs.append(dict(cluster=key, sft_steps=sft['search_steps'], opd_steps=opd['search_steps'],
            sft_quality=sft['quality']['score100'], opd_quality=opd['quality']['score100'],
            sft_published=sft['published'], opd_published=opd['published'],
            sft_success=sft['success'], opd_success=opd['success']))
    common = [p for p in pairs if p['sft_success'] and p['opd_success']]
    paired = dict(count=len(common),
        sft_mean_steps=mean(p['sft_steps'] for p in common),
        opd_mean_steps=mean(p['opd_steps'] for p in common), clusters=common)
    delta = summaries['opd']['total_steps'] - summaries['sft']['total_steps']
    trial_delta = summaries['opd']['attempts'] - summaries['sft']['attempts']
    validation_delta = (summaries['opd']['actions']['run_rule:registry_validation']
                        - summaries['sft']['actions']['run_rule:registry_validation'])
    assert delta == 3 * trial_delta + validation_delta == 66
    result = dict(sources=sources, summaries=summaries, per_cluster=pairs,
        common_success=paired, step_difference=dict(total=delta, trial_actions=3*trial_delta,
        validation_actions=validation_delta),
        qualification='Post-hoc analysis of reused development traces, not independent test or new training.')
    (DEST / 'comparison.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    report = '''# SFT 为什么搜索步数少

核验范围：同一批23个开发任务、527页，四模型使用相同新工具。仅分析已有轨迹，无推理、训练或API调用，不修改历史质量分。开发集已经用于选择检查点，不能视为独立测试。

| 模型 | 质量分 | 平均搜索步数 | 规则尝试总数 | 首轮代表页通过数 | 发布数 |
|---|---:|---:|---:|---:|---:|
'''
    for key, label in [('base', '基础模型'), ('sft', 'SFT'), ('grpo', 'SFT＋GRPO'), ('opd', 'OPD')]:
        s = summaries[key]
        report += f"| {label} | {s['quality']:.2f} | {s['mean_steps']:.2f} | {s['attempts']} | {s['first_representative_pass']}/23 | {s['published']}/23 |\n"
    report += '''
## 步数少在哪里

一次规则尝试通常需要三步：修改/选择规则 → 执行代表页 → 读取反馈。成功发布还要校验、发布，共五步；首次尝试后拒绝发布只需要四步。

SFT总计130步，OPD总计196步。66步差额可完全拆为：少20次规则尝试省60步，少6次发布前校验省6步。没有无效动作差异。相对基础模型，SFT从174步降至130步，少25.29%；少14次尝试省42步，少2次校验省2步。

SFT的15个任务只试一次，其中11个随后拒绝发布，4个发布。OPD有15个任务尝试三次，拒绝发布的12个任务均为10步。四模型首轮代表页通过数都为7，因此不能把SFT低步数解释为首次选对率更高。

## 短路线包含不同情况

- WordPress模板001：SFT4步、OPD10步，最终质量同为90.24，均拒绝发布。SFT少做了未改善最终结果的尝试，但这不是成功发布路线。
- WordPress模板002：SFT4步拒绝，质量97.24；OPD11步发布，质量99.98。这里SFT更短也少完成了一项任务。
- Python模板001：SFT4步拒绝，质量20.77；OPD10步拒绝，质量84.26。相同的拒绝结论不意味着提取质量相同。
- NumPy细分任务cac0bdd9：SFT首轮代表页检查通过，却直接拒绝，4步、最终质量98.67；OPD11步发布、质量同为98.67。显示停止/发布决策仍有问题；相同总分不等于两条规则逐页结果完全一致。

SFT和OPD都在最终检查中成功的相同4个任务：SFT平均5.75步，OPD5.00步。样本很少，不能外推；但足以说明总体5.65对8.52并不等于SFT在相同成功任务上更快。

## 训练与选择机制

tools/realweb9_training.py的SFT检查点选择：先经质量、覆盖率、严重缺陷和错误发布护栏筛选，再优先选择平均步数少的版本。receipt显示选中step-100，而不是全部588次更新后的末版。这是当时选择标准，不表示事后修改数据。

tools/realweb9_runtime.py的原OPD更新使用学生访问状态上的教师下一动作标签与历史回放，没有在该目标函数中直接比较同状态的完整短路线。因此更好的局部修复未必得到更短的最终路径。训练目标可以解释观察方向，但不能据此证明单一因果。

## 结论

SFT学到了一部分较直接的操作，但当前低平均步数很大程度上来自更少尝试和更早拒绝。OPD多做的搜索既有无收益尝试，也有提高质量、完成发布的有效修复。改进OPD应在保住质量与安全发布的前提下减少无收益尝试，不应模仿SFT的过早拒绝。

首轮代表页通过、发布决定、最终整个任务检查是三个不同概念。质量分也会评价最终保留但尚未发布的规则，不能把质量分直接理解成生产发布成功率。Teacher逐页参考为silver，不是独立人工真值。所有计数、逐任务对照和源文件SHA256见comparison.json。
'''
    (DEST / 'REPORT.md').write_text(report, encoding='utf-8')
    print(json.dumps(dict(output=str(DEST), common_success=paired, summaries=summaries), ensure_ascii=False))


if __name__ == '__main__':
    main()
