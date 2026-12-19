"""Export compact, offline-verifiable current results; no network/GPU calls."""
import json,shutil,hashlib
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];OUT=ROOT/'results/latest'
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def main():
    OUT.mkdir(parents=True,exist_ok=True)
    v11=ROOT/'outputs/realweb_training.v11';v12=ROOT/'outputs/realweb_training.v12.run'
    if not v11.exists():
        verify();return
    for n in ('comparison.csv','comparison.json','quality_components.json','quality_score_definition.json','FINAL_REPORT.md','index.html'):
        shutil.copy2(v11/n,OUT/n)
    strategy='当前主方案采用共享Actor：每种方案共享模型参数，各簇分别搜索并发布自己的规则。逐簇独立适配保留为补充实验；经用户确认，本页继续采用上一轮23簇527页结果。此选择综合质量、搜索效率和训练维护成本，不代表共享方式在全部指标上占优。'
    report=OUT/'FINAL_REPORT.md';text=report.read_text(encoding='utf8');heading,rest=text.split(chr(10),1)
    report.write_text(heading+chr(10)*2+strategy+chr(10)+rest,encoding='utf8')
    # No links into local-only outputs on the published page.
    page=(OUT/'index.html').read_text(encoding='utf8');page=page.replace(' · <a href="full_experiment_archive/index.html">完整实验与失败记录</a>','')
    page=page.replace('</h1>','</h1><p>'+strategy+'</p>',1)
    if (OUT/'opd_memory/index.html').exists():
        page=page.replace('</html>','<p><a href="opd_memory/index.html">最新OPD效率专项训练：结果与失败分析</a></p></html>')
    if (OUT/'opd_repair/index.html').exists():
        page=page.replace('</html>','<p><a href="opd_repair/index.html">OPD修复方向专项：最新训练结果</a></p></html>')
    if (ROOT/'results/rubrics_rsi/summary.json').exists():
        page=page.replace('</html>','<h2>Rubrics反馈驱动的条例RSI</h2><p>选定权重质量90.98、平均6.39步；末Actor91.86、7.48步，仅作诊断。<a href="../rubrics_rsi/README.md">结果与证据</a></p></html>')
    (OUT/'index.html').write_text(page,encoding='utf8')
    if not (OUT/'opd_memory/results.json').exists():
        text=(v12/'FINAL_REPORT.md').read_text(encoding='utf8').replace('OPD（原 OPD／新工具）','OPD')
        (OUT/'OPD_EFFICIENCY_REPORT.md').write_text(text,encoding='utf8')
    sources={
        'base.jsonl':ROOT/'outputs/realweb_training.v10/downloaded/run10/development-base.jsonl',
        'sft.jsonl':ROOT/'outputs/realweb_training.v10/downloaded/run10/development-SFT.jsonl',
        'grpo.jsonl':ROOT/'outputs/realweb_training.v10/downloaded/run10/development-GRPO.jsonl',
        'opd.jsonl':v11/'downloaded/run11/development-OPD-original-newtools.jsonl'}
    (OUT/'episodes').mkdir(exist_ok=True)
    for n,p in sources.items():shutil.copy2(p,OUT/'episodes'/n)
    for name,path in {
        'sft_training_receipt.json':'realweb_training.v9.run/downloaded/run9/sft/receipt.json',
        'opd_training_receipt.json':'realweb_training.v9.run/downloaded/run9/opd/round-3/receipt.json',
        'grpo_training_receipt.json':'realweb_training.v10/downloaded/run10/grpo/receipt.json',
        'opd_efficiency_results.json':'realweb_training.v12.run/downloaded/run12/results.json',
        'cost_summary.json':'realweb_training.v9.run/cost_summary.json',
        'opd_efficiency_loss.jsonl':'realweb_training.v12.run/downloaded/run12/loss.jsonl'}.items():shutil.copy2(ROOT/'outputs'/path,OUT/name)
    files={p.relative_to(OUT).as_posix():sha(p) for p in OUT.rglob('*') if p.is_file() and p.name!='manifest.json'}
    (OUT/'manifest.json').write_text(json.dumps(dict(version='current-results-20261205',files=files,api_calls=0,
        note='Original evaluation data retained; model display name OPD; development silver, not human accuracy'),indent=2),encoding='utf8')
    verify()
def verify():
    manifest=json.loads((OUT/'manifest.json').read_bytes())
    for n,h in manifest['files'].items():assert sha(OUT/n)==h,n
    scores=json.loads((OUT/'comparison.json').read_bytes());assert scores[-1]['model']=='OPD'
    for model,name in zip(scores,('base','sft','grpo','opd')):
        rows=[json.loads(x) for x in (OUT/'episodes'/f'{name}.jsonl').read_text(encoding='utf8').splitlines()]
        assert len(rows)==23 and sum(r['quality']['page_count'] for r in rows)==527
        mean=sum(r['quality']['page_mean_score100'] for r in rows)/23
        p10=sum(r['quality']['p10_score100'] for r in rows)/23
        assert abs(.8*mean+.2*p10-model['quality_score'])<1e-8
    print('CURRENT_RESULTS_VERIFIED',len(manifest['files']))
if __name__=='__main__':main()
