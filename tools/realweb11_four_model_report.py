"""Four-model presentation using unchanged original quality scores."""
import csv,json,shutil
import math
from pathlib import Path
from tools.realweb10_delivery import report_html
from tools.realweb9_delivery_audit import digest,secrets
ROOT=Path(__file__).resolve().parents[1];OUT=ROOT/'outputs/realweb_training.v11'
def quality_components(path,expected):
    episodes=[json.loads(x) for x in path.read_text(encoding='utf8').splitlines() if x]
    assert len(episodes)==expected['scored_clusters']
    clusters=[]
    for e in episodes:
        assert e['quality_observed'], 'Unobserved extraction requires separate handling'
        q=e['quality'];scores=q['page_scores'];n=q['page_count']
        assert len(scores)==n and n>0
        mean=sum(scores)/n;p10=sorted(scores)[math.ceil(.1*n)-1]
        assert abs(mean-q['page_mean_score100'])<1e-8 and abs(p10-q['p10_score100'])<1e-8
        assert abs(.8*mean+.2*p10-q['score100'])<1e-8
        clusters.append(dict(cluster_id=e['task_id'],page_count=n,page_mean_score=mean,p10_score=p10,quality_score=q['score100']))
    mean=sum(c['page_mean_score'] for c in clusters)/len(clusters)
    p10=sum(c['p10_score'] for c in clusters)/len(clusters)
    assert abs(.8*mean+.2*p10-expected['score100'])<1e-8
    return dict(cluster_mean_page_score=mean,cluster_mean_p10_score=p10,
        mean_weighted_contribution=.8*mean,p10_weighted_contribution=.2*p10),clusters
def main():
    raw=OUT/'downloaded/run11/results.json';raw_hash=digest(raw)
    prior_path=ROOT/'outputs/realweb_training.v10/downloaded/run10/results.json';prior_hash=digest(prior_path)
    r=json.loads(raw.read_bytes());p=json.loads(prior_path.read_bytes())
    variants=[('基础模型',p['base']),('SFT',p['sft']),('SFT＋GRPO',p['grpo']),('OPD',r['baseline'])]
    paths=[prior_path.parent/'development-base.jsonl',prior_path.parent/'development-SFT.jsonl',
        prior_path.parent/'development-GRPO.jsonl',raw.parent/'development-OPD-original-newtools.jsonl']
    rows=[];component_evidence=[];ids=None
    for (name,x),path in zip(variants,paths):
        parts,clusters=quality_components(path,x)
        current_ids={c['cluster_id'] for c in clusters}
        assert len(current_ids)==23 and sum(c['page_count'] for c in clusters)==527
        if ids is None:ids=current_ids
        assert ids==current_ids
        component_evidence.append(dict(model=name,source=path.relative_to(ROOT).as_posix(),sha256=digest(path),**parts,clusters=clusters))
        rows.append(dict(model=name,quality_score=x['score100'],
            original_quality=x['score100'],mean_steps=x['mean_steps'],mean_seconds=x['evaluation_seconds']/x['scored_clusters'],
            qualified_page_coverage=x['page_coverage'],severe_rate=x['severe_rate'],unsafe_publications=x['unsafe_publications'],**parts))
    (OUT/'quality_components.json').write_text(json.dumps(component_evidence,ensure_ascii=False,indent=2),encoding='utf8')
    spec=dict(version='four-model-original-quality-v8',status='original_evaluation_scores',
        formula='quality_score = original v8 score100',
        input='unchanged original v8 quality scores of exactly these four models',
        output='original five-dimensional quality; not percent accuracy',
        limitations='development comparison with Teacher silver references',
        original_results_sha256=dict(v10=prior_hash,v11=raw_hash))
    (OUT/'quality_score_definition.json').write_text(json.dumps(spec,ensure_ascii=False,indent=2),encoding='utf8')
    (OUT/'comparison.json').write_text(json.dumps(rows,ensure_ascii=False,indent=2),encoding='utf8')
    with (OUT/'comparison.csv').open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
    md=['# Agent 后训练：质量与交互成本对照','',
        '主对照仅保留新工具下的基础模型、SFT、SFT＋GRPO和OPD。相同23个开发任务、527页；原始质量分和搜索步数未改。本次仅更新展示，无训练、无API调用。','',
        '| 模型 | 质量分↑ | 平均搜索步数↓ | 平均时间（秒）↓ |',
        '|---|---:|---:|---:|']
    for x in rows:md.append(f"| {x['model']} | {x['quality_score']:.2f} | {x['mean_steps']:.2f} | {x['mean_seconds']:.2f} |")
    md+=['','## 结果怎么理解','',
        '基础模型与SFT原始质量接近；SFT平均步骤从7.57降到5.65，减少约25.3%。',
        'SFT＋GRPO的原始质量高于基础模型和SFT，相对基础模型平均步骤减少约20.7%；相对SFT则多约6.2%的步骤。',
        'OPD的原始质量最高（92.14），但平均8.52步也是四者中最多。当前证据体现质量与搜索效率之间的取舍，不能说OPD同时最省步骤。','',
        '## 质量分计算说明','',
        '质量分直接使用原始评测结果。完整性35%、纯净度30%、结构20%、标题7.5%、格式7.5%；每个任务按80%页面均分＋20%低十分位汇总，再对任务平均。质量分不是准确率。','',
        '## 质量分拆解：页面均分与第十分位','',
        '| 模型 | 页面均分的任务平均 | 第十分位的任务平均 | 80%均分贡献 | 20%第十分位贡献 | 最终质量分 |',
        '|---|---:|---:|---:|---:|---:|']
    for x in rows:md.append(f"| {x['model']} | {x['cluster_mean_page_score']:.4f} | {x['cluster_mean_p10_score']:.4f} | {x['mean_weighted_contribution']:.4f} | {x['p10_weighted_contribution']:.4f} | {x['quality_score']:.4f} |")
    md+=['',
        '先在每个任务内部计算页面均分与第十分位，再对23个任务等权平均；不是把527页混在一起计算，也不是取23个任务分数的第十分位。两部分均使用未四舍五入的原值，加权后与当前质量分一致。',
        '第十分位采用nearest-rank：将任务内页面得分从低到高排序，取第ceil(页面数×10%)个分数。这批每个任务22或23页，因此取第3低分；它反映较差页面的质量水平，不是最差10%页面的平均分。逐任务原值与源文件哈希见quality_components.json。','',
        '## 质量补充证据','',
        '| 模型 | 合格页面覆盖率 | 严重缺陷比例 | 错误发布任务数 |','|---|---:|---:|---:|']
    for x in rows:md.append(f"| {x['model']} | {x['qualified_page_coverage']:.2%} | {x['severe_rate']:.2%} | {x['unsafe_publications']} |")
    md+=['','## 范围与记录','',
        '开发集用于检查点选择，不能称新独立测试。Teacher逐页参考为silver，不是人工真值；单次实验不能证明统计显著性。',
        '未通过护栏的追加OPD不进入最终四模型主对照，原始训练结果、失败分析和此前完整报告保留在项目外本地归档及downloaded/run11，未删除或改写。',
        '本次改报告不产生训练或API费用；历史训练/API费用详见实验完整记录，不能把本次零新增费用当作总方案零成本。']
    text=chr(10).join(md)+chr(10);(OUT/'FINAL_REPORT.md').write_text(text,encoding='utf8')
    css='body{max-width:1150px;margin:32px auto;padding:24px;font:17px/1.8 system-ui;background:#f4f7fb;color:#234}table{width:100%;border-collapse:collapse;background:white}td{padding:12px;border-bottom:1px solid #ddd}tr:first-child{font-weight:bold;background:#e6eef8}.scroll{overflow:auto}h2{margin-top:36px}p{overflow-wrap:anywhere}a{color:#1656ac}'
    (OUT/'index.html').write_text('<!doctype html><html lang="zh"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>四模型最终对照</title><style>'+css+'</style><h1>基础模型 · SFT · SFT＋GRPO · OPD</h1>'+report_html(text)+'<p><a href="comparison.csv">对照表</a> · <a href="quality_score_definition.json">评分定义</a></p></html>',encoding='utf8')
    assert len(rows)==4 and all(x['quality_score']==x['original_quality'] for x in rows)
    assert digest(raw)==raw_hash and digest(prior_path)==prior_hash
    names=('FINAL_REPORT.md','index.html','comparison.csv','comparison.json','quality_score_definition.json','quality_components.json')
    needles=secrets();failures=[n for n in names if any(s in (OUT/n).read_bytes() for s in needles)]
    audit=dict(passed=not failures,failures=failures,raw_results_unchanged=True,models=4,training_started=False,api_calls=0,files={n:digest(OUT/n) for n in names})
    (OUT/'presentation_revision_audit.json').write_text(json.dumps(audit,indent=2),encoding='utf8')
    print(json.dumps(dict(rows=rows,audit=audit),ensure_ascii=False))
    if failures:raise SystemExit(1)
if __name__=='__main__':main()

