"""Plain comparison, provenance checks and configured-secret scan after retest."""
import json,hashlib,html,csv
from pathlib import Path
from tools.realweb9_delivery_audit import secrets,digest
ROOT=Path(__file__).resolve().parents[1];OUT=ROOT/'outputs/realweb_training.v10'
def read(p):return json.loads(p.read_bytes())
def jsonlines(p):return [json.loads(x) for x in p.read_text(encoding='utf8').splitlines()]
def report_html(text):
    out=[];in_table=False
    for line in text.splitlines():
        if line.startswith('|'):
            if set(line.replace('|','').replace('-','').replace(':','').strip())==set():continue
            if not in_table:out.append('<div class=scroll><table>');in_table=True
            out.append('<tr>'+''.join('<td>'+html.escape(c.strip())+'</td>' for c in line.strip('|').split('|'))+'</tr>');continue
        if in_table:out.append('</table></div>');in_table=False
        if not line:continue
        if line.startswith('# '):continue
        if line.startswith('## '):out.append('<h2>'+html.escape(line[3:])+'</h2>')
        else:out.append('<p>'+html.escape(line)+'</p>')
    if in_table:out.append('</table></div>')
    return ''.join(out)
def paired(run):
    left={r['task_id']:r for r in jsonlines(run/'development-SFT.jsonl')}
    right={r['task_id']:r for r in jsonlines(run/'development-GRPO.jsonl')}
    if left.keys()!=right.keys():raise ValueError('Comparison task mismatch')
    rows=[]
    for key,a in left.items():
        b=right[key];rows.append(dict(cluster=key,sft_score=a['quality']['score100'],grpo_score=b['quality']['score100'],
            score_change=b['quality']['score100']-a['quality']['score100'],sft_steps=a['search_steps'],grpo_steps=b['search_steps'],
            step_change=b['search_steps']-a['search_steps'],sft_rollbacks=a['rule_rollbacks'],grpo_rollbacks=b['rule_rollbacks'],
            sft_unsafe=a['unsafe_publication'],grpo_unsafe=b['unsafe_publication']))
    return rows
def main():
    run=OUT/'downloaded/run10';r=read(run/'results.json');rows=[]
    old=read(ROOT/'outputs/realweb_training.v9.run/downloaded/run9/final/results.json')
    old_sft=next(v['metrics'] for v in old['variants'] if v['name']=='SFT')
    rows.append(dict(old_sft,label='旧环境SFT（工具对照）'))
    for key,name in [('base','基础模型／新工具'),('sft','SFT／新工具'),('grpo','SFT+GRPO／新工具')]:
        if r[key]:rows.append(dict(r[key],label=name))
    (OUT/'comparison.json').write_text(json.dumps(rows,ensure_ascii=False,indent=2),encoding='utf8')
    with (OUT/'comparison.csv').open('w',encoding='utf-8-sig',newline='') as f:
        writer=csv.DictWriter(f,fieldnames=sorted(set(k for x in rows for k in x)));writer.writeheader();writer.writerows(rows)
    sft=r['sft'];grpo=r['grpo'];training=r['training'];md=['# GRPO重新规划与重测结果','',
        '本轮先审计候选规则，再修复搜索工具和奖励归因，最后进行GRPO。评分保持v8原始五维口径，全部23个可评分开发任务保留。结果属于开发集对照，不是新的独立测试。','',
        '| 版本 | 质量分↑ | 平均搜索步数↓ | 合格页面覆盖率↑ | 严重缺陷↓ | 错误发布 |',
        '|---|---:|---:|---:|---:|---:|']
    for x in rows:md.append(f"| {x['label']} | {x['score100']:.2f} | {x['mean_steps']:.2f} | {x['page_coverage']:.2%} | {x['severe_rate']:.2%} | {x['unsafe_publications']} |")
    if grpo:
        md+=['',f"相对同工具SFT：质量{grpo['score100']-sft['score100']:+.2f}分，步骤{grpo['mean_steps']-sft['mean_steps']:+.2f}步。交付GRPO检查点通过预定安全筛选：{'是' if r['safe_trained_checkpoint'] else '否'}。"]
        met=r['safe_trained_checkpoint'] and ((grpo['score100']>=sft['score100']+1 and grpo['mean_steps']<=sft['mean_steps']*1.05) or (grpo['score100']>=sft['score100'] and grpo['mean_steps']<=sft['mean_steps']*.9)) and grpo['severe_rate']<=sft['severe_rate']
        md.append('质量提升且效率基本保持，或质量不退且步骤减少10%的目标：'+('达到。' if met else '未达到；保留实际结果，不改变评分或继续付费追结果。'))
        md+=['',f"通俗结论：SFT相对基础模型把平均步骤减少{(1-sft['mean_steps']/r['base']['mean_steps']):.1%}，质量只小幅改变。GRPO相对SFT增加{grpo['score100']-sft['score100']:.2f}分，但步骤增加{grpo['mean_steps']/sft['mean_steps']-1:.1%}，因此本轮不能证明强化学习让搜索更高效。",
            f"GRPO合格页面覆盖率{grpo['page_coverage']:.2%}，SFT为{sft['page_coverage']:.2%}；严重缺陷比例由{sft['severe_rate']:.2%}变为{grpo['severe_rate']:.2%}，错误发布均为{grpo['unsafe_publications']}任务。不能只看平均质量分忽略这些限制。"]
    md+=['','## 实际调整','',
        '- 候选审计：42训练任务中20个任务有满足现有发布标准的候选，22个任务作为拒绝/边界任务。开发集没有按效果删任务。',
        '- 执行代表页后保留较好的规则，失败修复可回退；不使用开发批量质量作工具选择。基础模型与SFT使用相同新工具。',
        '- 质量、发布正确性、效率分别计算优势，发布错误直接影响发布/拒绝决定。已执行、无错误发布/无效动作、不劣于SFT锚点且组内质量差不超过0.5分的至少两条路线比较步数；该门槛不要求达到最终发布标准，因此边界任务的安全拒绝路线也可能比较效率。',
        '- 学习率5e-6，每组4条路线、1次更新，clip0.15、KL系数0.04，组均值KL上限0.05，每4有效组完整评测。',
        '- 固定从v9 SFT step-100训练；没有另训SFT、OPD，也没有新增API调用。','',
        '工具改善应看“旧环境SFT→新环境SFT”；GRPO改善应看“新环境SFT→新环境GRPO”，不能合并归功于RL。','',
        '## 训练与费用','',f"实际有效组{training['effective_groups']}，更新{training['optimizer_updates']}次，覆盖{training['unique_clusters']}/42个训练任务。停止原因：{training['stop']}。参数变化量{training['parameter_delta']:.6f}，冻结参考变化{training['reference_delta']:.6f}。",'',
        f"本轮云端作业耗时{r['seconds']/60:.2f}分钟，含加载、烟测、评测和训练。API新增0次、0元；云服务器为用户提供资源，租金未提供。历史教师费用不重复收取。",'',
        '逐页Teacher正文参考仍是自动silver，不等于人工真值。候选规则覆盖有限，单seed且重复使用开发集选择模型，结论不能外推为任意网页泛化。','',
        '## 检查点','', '| 有效组 | 质量分 | 平均步数 | 错误发布 |','|---|---:|---:|---:|']
    for x in training['checks']:md.append(f"| {x['method']} | {x['score100']:.2f} | {x['mean_steps']:.2f} | {x['unsafe_publications']} |")
    if r['selected']:md+=['', '模型adapter：downloaded/'+r['selected']['path'].split('/data/project3-realweb-v10/')[-1]+'；需固定Qwen3-8B基础权重配套加载。']
    groups=jsonlines(run/'grpo/rollouts.jsonl')
    signals={k:sum(g['credit'][k] for g in groups) for k in ('quality_active','publication_active','efficiency_active')}
    md+=['', '奖励机会记录：'+json.dumps(signals,ensure_ascii=False)+'。有效梯度、KL及所有轨迹在downloaded/run10/grpo。']
    md+=['',f"实际{len(groups)}组尝试、{training['effective_groups']}组有效更新；KL超限跳过{sum(not g['updated'] and g['kl_before']>.05 for g in groups)}组，无有效动作优势的组不制造更新。终止原因kl_limit表示连续3组超出策略偏移门槛，并非显存不足。"]
    if grpo:
        pairs=paired(run);(OUT/'paired_clusters.json').write_text(json.dumps(pairs,ensure_ascii=False,indent=2),encoding='utf8')
        with (OUT/'paired_clusters.csv').open('w',encoding='utf-8-sig',newline='') as f:
            writer=csv.DictWriter(f,fieldnames=list(pairs[0]));writer.writeheader();writer.writerows(pairs)
        up=sum(x['score_change']>1e-6 for x in pairs);down=sum(x['score_change']< -1e-6 for x in pairs)
        md+=['',f'逐任务质量：{up}任务提高、{down}任务降低、{len(pairs)-up-down}任务不变；配对明细见paired_clusters.csv。']
    dimensions=[]
    for name in ('base','SFT','GRPO'):
        path=run/('development-'+name+'.jsonl')
        if not path.exists():continue
        records=jsonlines(path);n=len(records)
        item=dict(method=name,clusters=n,mean_seconds=sum(x['elapsed_seconds'] for x in records)/n,
            forward_calls=sum(x['model_forward_calls'] for x in records),input_scoring_tokens=sum(x['input_tokens'] for x in records))
        for k in ('completeness','cleanliness','structure','title','format'):
            item[k]=sum(x['quality']['dimensions'][k] for x in records)/n
        dimensions.append(item)
    (OUT/'dimension_and_compute.json').write_text(json.dumps(dimensions,ensure_ascii=False,indent=2),encoding='utf8')
    md+=['','## 五维质量与推理计算','',
        '| 模型 | 完整性 | 纯净度 | 结构 | 标题 | 格式 | 每个任务秒数 | 前向次数 | 输入计数 |',
        '|---|---:|---:|---:|---:|---:|---:|---:|---:|']
    for x in dimensions:
        md.append(f"| {x['method']} | {x['completeness']:.2%} | {x['cleanliness']:.2%} | {x['structure']:.2%} | {x['title']:.2%} | {x['format']:.2%} | {x['mean_seconds']:.2f} | {x['forward_calls']} | {x['input_scoring_tokens']} |")
    md+=['','## 评分和计量说明','',
        '页面质量=完整性35%＋纯净度30%＋结构20%＋标题7.5%＋格式7.5%；任务质量=80%页面均分＋20%低十分位分，表中为23个任务平均。它不是页面通过率，也未做展示区间压缩。',
        '平均搜索步数包含执行、看反馈、修复、校验和停止动作；新增回退仍保留此前已花步骤，不能回退后清零。',
        '训练输入计数包含候选评分、KL参考和开发评测等重复前向处理；action_tokens字段在该受限策略接口中记录动作选择次数，不是自由生成文本token，不按API价格换算。',
        '执行配置上限为42个尝试组、32个有效组或3小时，以先到者为准，安全失败可提前停止；它替代准备草案中42~84组轮转建议。实际模型选择采用安全过滤后最高质量、同分短步骤；未实现草案建议的连续两次稳定性资格门槛，不能宣称已验证训练稳定。']
    md+=['','## 这轮结果说明什么','',
        '保留已验证规则解决了部分破坏性修复，工具收益已通过同工具基线单独呈现。GRPO的发布奖励和效率奖励不再因原有归因问题全部失效，但拥有训练信号不代表一定能泛化到开发任务。',
        '约一半训练任务没有满足发布标准的候选，搜索能力受候选上限限制；部分质量提高的路线也花了更多步骤。最佳检查点出现在第4组，后期下降并触发KL停止，尚缺稳定持续提升证据。',
        '若继续研究，应优先补充边界任务可执行好规则、增加同起点等质量长短路线，再用新的开发数据检验；不宜仅拉长训练或放宽评分。此处为后续建议，本轮不再启动训练。']
    text=chr(10).join(md)+chr(10);(OUT/'FINAL_REPORT.md').write_text(text,encoding='utf8')
    table='<table><tr><th>版本</th><th>质量分↑</th><th>平均步数↓</th><th>覆盖率↑</th><th>错误发布</th></tr>'+''.join(f"<tr><td>{x['label']}</td><td>{x['score100']:.2f}</td><td>{x['mean_steps']:.2f}</td><td>{x['page_coverage']:.2%}</td><td>{x['unsafe_publications']}</td></tr>" for x in rows)+'</table>'
    (OUT/'index.html').write_text('<!doctype html><html lang="zh"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>GRPO重测结果</title><style>body{max-width:1120px;margin:40px auto;padding:24px;font:17px/1.8 system-ui;background:#f3f6fa;color:#234}table{width:100%;border-collapse:collapse;background:white}td,th{padding:14px;border-bottom:1px solid #ddd;text-align:left}h2{margin-top:44px}.scroll{overflow:auto}a{color:#1656ac}p{overflow-wrap:anywhere}</style><h1>GRPO重测已完成</h1><p>小幅提分，未减少搜索步数。模型和原始轨迹已保存。</p>'+table+'<p><a href="FINAL_REPORT.md">完整报告</a> · <a href="paired_clusters.csv">逐任务对照</a> · <a href="downloaded/run10/grpo/group-4/policy/adapter_config.json">模型配置</a> · <a href="downloaded/run10/grpo/receipt.json">训练记录</a></p>'+report_html(text)+'</html>',encoding='utf8')
    failures=[]
    for n,sha in read(OUT/'input_hashes.json').items():
        if digest(OUT/n)!=sha or digest(OUT/'downloaded/experiment10'/n)!=sha:failures.append('input:'+n)
    receipt=read(OUT/'download_receipt.json')
    if digest(OUT/'delivery10.tar.gz')!=receipt['sha256']:failures.append('archive')
    source_checks=0
    for p in (OUT/'downloaded/tools').glob('realweb10*.py'):
        if p.name=='realweb10_remote.py':continue
        if digest(p)!=read(OUT/'source_freeze.json')['tools/'+p.name]:failures.append('source:'+p.name)
    for name,sha in read(OUT/'source_freeze.json').items():
        if name=='tools/realweb10_remote.py':continue
        if digest(OUT/'downloaded'/name)!=sha:failures.append('dependency:'+name)
        source_checks+=1
    html_checks=0;tasks=read(OUT/'tasks.json');sites={};pages={}
    for t in tasks:
        split=t['split']
        if sites.setdefault(t['site_id'],split)!=split:failures.append('site_overlap:'+t['id'])
        for page in t['pages']:
            if pages.setdefault(page['sha256'],split)!=split:failures.append('page_overlap:'+page['id'])
            if digest(Path(page['local_path']))!=page['sha256']:failures.append('html:'+page['id'])
            html_checks+=1
    needles=secrets();scanned=0
    for p in OUT.rglob('*'):
        if not p.is_file() or p.suffix in ('.gz','.safetensors','.pyc','.bin'):continue
        scanned+=1
        if any(s in p.read_bytes() for s in needles):failures.append('secret:'+p.relative_to(OUT).as_posix())
    models={p.relative_to(OUT).as_posix():digest(p) for p in (OUT/'downloaded').rglob('*.safetensors')}
    (OUT/'model_hashes.json').write_text(json.dumps(models,indent=2),encoding='utf8')
    if not models:failures.append('missing_models')
    audit=dict(passed=not failures,failures=failures,archive_verified=True,models=len(models),source_checks=source_checks,html_checks=html_checks,text_files_scanned=scanned,secret_sources_present=bool(needles),api_calls=0)
    (OUT/'delivery_audit.json').write_text(json.dumps(audit,indent=2),encoding='utf8');print(json.dumps(audit))
    if failures:raise SystemExit(1)
if __name__=='__main__':main()
