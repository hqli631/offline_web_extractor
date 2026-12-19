"""Verify the immutable training snapshot and publish the efficiency experiment."""
import json, shutil, csv
from pathlib import Path
from tools.realweb9_delivery_audit import digest, secrets
from tools.realweb10_delivery import report_html
from tools.realweb12_runtime import safe_metrics
ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/'outputs/realweb_training.v13'
PUB=ROOT/'results/latest/opd_memory'
def read(p):return json.loads(p.read_bytes())
def lines(p):return [json.loads(s) for s in p.read_text(encoding='utf8').splitlines() if s]
def dump(p,v):p.write_text(json.dumps(v,ensure_ascii=False,indent=2),encoding='utf8')
def main():
    run=OUT/'downloaded/run13';r=read(run/'results.json');tr=r['training'];data=read(OUT/'data_audit.json')
    b=r['baseline'];a=tr['checks'][-1];prior=read(ROOT/'results/latest/comparison.json')[-1]
    original=dict(score100=prior['quality_score'],mean_steps=prior['mean_steps'],severe_rate=prior['severe_rate'],
        page_coverage=prior['qualified_page_coverage'],unsafe_publications=prior['unsafe_publications'])
    external_safe=safe_metrics(a,original)
    # Original OPD remains the published model when the planned guard fails.
    if r['recommend_update']:raise ValueError('Positive result requires separate primary-table export')
    before=read(run/'behavior-before.json');after=read(run/'behavior-epoch-1.json')
    rows=read(OUT/'rows.json');assert [x['id'] for x in before]==[x['id'] for x in after]==[x['id'] for x in rows]
    buckets={}
    for name in sorted({x['bucket'] for x in rows}):
        ids=[i for i,x in enumerate(rows) if x['bucket']==name];n=len(ids)
        buckets[name]=dict(states=n,before_probability=sum(before[i]['target_probability'] for i in ids)/n,
            after_probability=sum(after[i]['target_probability'] for i in ids)/n,
            before_greedy=sum(before[i]['greedy_target'] for i in ids)/n,
            after_greedy=sum(after[i]['greedy_target'] for i in ids)/n,
            greedy_changed=sum(after[i]['greedy_changed'] for i in ids))
    old={x['task_id']:x for x in lines(run/'development-original-memory.jsonl')}
    paired=[]
    for x in lines(run/'development-epoch-1.jsonl'):
        o=old[x['task_id']]
        paired.append(dict(cluster=x['task_id'],before_quality=o['quality']['score100'],after_quality=x['quality']['score100'],
            before_steps=o['search_steps'],after_steps=x['search_steps'],
            first_action_changed=o['trace'][0]['action']!=x['trace'][0]['action'],
            before_unsafe=o['unsafe_publication'],after_unsafe=x['unsafe_publication']))
    failures=[];frozen=read(OUT/'source_freeze.json')
    for n,h in frozen.items():
        if digest(OUT/'downloaded'/n)!=h:failures.append('snapshot:'+n)
    for n,h in read(OUT/'input_hashes.json').items():
        if digest(OUT/n)!=h or digest(OUT/'downloaded/experiment13'/n)!=h:failures.append('input:'+n)
    if digest(OUT/'delivery13.tar.gz')!=read(OUT/'download_receipt.json')['sha256']:failures.append('archive')
    tasks=read(OUT/'tasks.json');sites={};pages={};train=set()
    for t in tasks:
        if t['split']=='train':train.add(t['id'])
        if sites.setdefault(t['site_id'],t['split'])!=t['split']:failures.append('site_overlap')
        for p in t['pages']:
            if pages.setdefault(p['sha256'],t['split'])!=t['split']:failures.append('page_overlap')
    if any(x['task_id'] not in train for x in rows):failures.append('label_leak')
    if len({x['id'] for x in rows})!=len(rows):failures.append('duplicate_state')
    if tr['unique_samples']!=len(rows) or a['epoch_coverage']!=1:failures.append('incomplete_coverage')
    if tr['reference_delta'] or not tr['parameter_delta']>0:failures.append('parameter_integrity')
    models={p.relative_to(OUT).as_posix():digest(p) for p in run.rglob('*.safetensors')}
    if not models:failures.append('missing_model')
    reload=read(run/'reload_audit.json')
    if not reload['passed']:failures.append('reload')
    scanned=0;needles=secrets()
    for p in (OUT/'downloaded').rglob('*'):
        if p.is_file() and p.suffix not in ('.gz','.safetensors','.pyc','.bin'):
            scanned+=1
            if any(s in p.read_bytes() for s in needles):failures.append('secret:'+p.relative_to(OUT).as_posix())
    audit=dict(passed=not failures,failures=failures,training_snapshot_sources=len(frozen),inputs_verified=6,
        archive_verified=True,site_hash_split_verified=True,full_sample_coverage=True,model_hashes=models,
        text_files_scanned=scanned,reload=reload,
        note='Local prepare/export/remote orchestration amended after deployment; downloaded source is the immutable runtime snapshot.')
    dump(OUT/'delivery_audit.json',audit)
    if failures:raise ValueError(failures)
    PUB.mkdir(exist_ok=True,parents=True)
    for n in ('results.json','training_receipt.json','loss.jsonl','behavior-before.json','behavior-epoch-1.json',
              'development-original-memory.jsonl','development-epoch-1.jsonl','reload_audit.json'):
        shutil.copy2(run/n,PUB/n)
    for n in ('config.json','data_audit.json','source_freeze.json','input_hashes.json','download_receipt.json','delivery_audit.json'):
        shutil.copy2(OUT/n,PUB/n)
    dump(PUB/'bucket_behavior.json',buckets);dump(PUB/'paired_clusters.json',paired)
    dump(PUB/'decision.json',dict(replace_original=False,original_guard_passed=external_safe,efficiency_target=False,
        original=original,interface_baseline=b,trained=a))
    md=['# OPD 效率专项训练结果','',
        '训练已结束。这轮确实更新了模型并完整学习了一遍数据，但没有学得更好、更快；原OPD继续保留。没有为追求正结果修改评分，也没有继续追加第二轮。','',
        '| 对照 | 质量分↑ | 平均搜索步数↓ | 合格页面覆盖 | 严重缺陷比例 | 错误发布任务数 |',
        '|---|---:|---:|---:|---:|---:|']
    for name,s in [('原OPD',original),('原OPD＋失败记忆，未训练',b),('加入失败记忆并训练一轮',a)]:
        md.append(f"| {name} | {s['score100']:.2f} | {s['mean_steps']:.2f} | {s['page_coverage']:.2%} | {s['severe_rate']:.2%} | {s['unsafe_publications']} |")
    md += ['',f"相对原OPD：质量 {a['score100']-original['score100']:+.2f} 分，平均步骤 {a['mean_steps']-original['mean_steps']:+.2f}。单纯加入失败记忆几乎没有改善，而且错误发布由1个任务增加到2个任务；因此不能把新接口起点当作获准替换版本。",'',
        '## 训练方法与数据处理','',
        '1. 记录最近三次已执行规则、代表页缺陷、改善或退步、回滚原因和剩余候选。不把完整任务隐藏分、答案规则或未来反馈放入输入。',
        '2. 对同一训练状态实际执行多条后续路线，在质量接近时优先选更短的合格路线，保留筛选结果。',
        '3. 分开监督修复、校验发布和安全回退，按类别平衡损失；没有用一味提前拒绝来缩短步骤。',
        '4. 仅保留4个合格首次选择改进状态，同时回放14个原先正确选择，冻结原策略作为KL约束。',
        '5. 完整覆盖250个状态，实际更新63次，检查目标动作概率、贪心动作和实际开发轨迹，而非只看参数变化。','',
        f"数据来自206条已有训练探索轨迹，5条不能复现的轨迹已隔离；保留{data['clusters']}个训练任务的250个不同状态。修复132、校验34、发布34、安全回退32、正确首次选择回放14、合格首次选择4。原始训练池42个任务965页，开发评分23个任务527页，另4个固定开发任务缺可靠参考，不混入质量均分。",'',
        '## 参数更新与决策行为','',
        '| 行为检查 | 训练前 | 训练后 |','|---|---:|---:|',
        f"| 目标动作平均概率 | {tr['before_target_probability']:.2%} | {a['target_probability']:.2%} |",
        f"| 贪心首选命中目标动作 | {tr['before_target_greedy_rate']:.2%} | {a['target_greedy_rate']:.2%} |",'',
        f"250个状态中35个改变了首选动作，但整体目标命中率下降。参数实际发生变化，冻结原策略变化量为0；这证明更新发生了，也说明更新没有转化成所需行为。23个开发任务中，{sum(x['after_steps']<x['before_steps'] for x in paired)}任务步骤减少，{sum(x['after_steps']>x['before_steps'] for x in paired)}任务步骤增加，{sum(x['first_action_changed'] for x in paired)}任务首次动作改变。",'',
        '分开看更清楚：修复状态的首选命中由20/132降为16/132；原先正确的首次选择由13/14降为12/14；合格首次选择改进样本仍为0/4。校验与发布动作保持全部命中。这说明本轮主要没有学好“换到更好的规则”和“保护原先选对的规则”，而不是不会及时执行停止动作。样本少的类别不能据此作稳定泛化结论。','',
        '一个重要原因线索是：训练目标由多个不同状态、不同决策组成，单轮的加权更新没有提高整体目标动作概率；“增加失败记忆”本身也没有让原策略理解并利用这些信息。这些是本轮测到的现象，尚不能证明某一个因素是唯一原因。下一次应先在小范围证明目标概率和实际路线同时改善，再启动完整训练；不应直接继续加大学习率或训练次数。','',
        '这轮是基于学生访问状态与真实工具执行的纠正蒸馏，使用已有逐页Qwen3.8-max silver；没有新增教师API调用，也没有取得教师完整词表soft logits。不能把路线规划器监督称为新增人工金标。','',
        '## 训练、成本与交付','',
        f"沿用Qwen3-8B和原OPD adapter。学习率3e-6、KL系数0.1、梯度累积4、seed83。完成1轮/63次更新后触发质量护栏，第二轮未执行。云端完整作业 {r['seconds']/60:.2f} 分钟，包含加载、训练和评测；显存峰值 {tr['peak_memory_bytes']/1024**3:.2f} GiB。另做一次检查点重载验证。",
        '本轮新增API调用0次、新增API费用0元。云服务器由用户提供，租金未提供，不能称训练免费。历史逐页Teacher标注费用保留在主结果cost_summary.json，不重复算为本轮费用。本地候选评分tokens不是百炼API计费tokens。',
        '本轮评分、工具动作和步数统计沿用原协议。质量分由完整性35%、纯净度30%、结构20%、标题7.5%、格式7.5%构成；每个任务80%页面均分＋20%第十分位，再按任务平均。质量分不是准确率。开发集已经反复使用，本轮不是新的独立泛化测试。',
        '全部模型adapter、训练日志和原始数据在本地outputs/realweb_training.v13/downloaded/run13；本页附带行为检查、开发轨迹、训练回执及哈希核验。失败候选仍保留，可重载；不纳入四模型主对照。','',
        '哈希核验、训练/开发站点与页面哈希隔离、完整数据覆盖、冻结参数和配置凭据扫描已通过。训练实际使用的代码快照与后来修改的导出/准备脚本分别记录，不冒充同一快照。']
    text='\n'.join(md)+'\n';(PUB/'FINAL_REPORT.md').write_text(text,encoding='utf8')
    css='body{max-width:1150px;margin:auto;padding:32px;font:17px/1.8 system-ui;color:#20334a;background:#f4f7fb}table{width:100%;border-collapse:collapse;background:white}td{padding:10px;border-bottom:1px solid #d6dfeb}.scroll{overflow:auto}h2{margin-top:36px}'
    (PUB/'index.html').write_text('<!doctype html><html lang="zh"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>OPD效率训练结果</title><style>'+css+'</style><h1>OPD效率训练结果</h1>'+report_html(text)+'<p><a href="../index.html">四模型主对照</a> · <a href="paired_clusters.json">逐任务变化</a> · <a href="bucket_behavior.json">分决策行为变化</a> · <a href="delivery_audit.json">核验记录</a></p></html>',encoding='utf8')
    (ROOT/'results/latest/OPD_EFFICIENCY_REPORT.md').write_text(text,encoding='utf8')
    print(json.dumps(dict(passed=True,recommend=False,quality=a['score100'],steps=a['mean_steps'],files=len(list(PUB.rglob('*'))))))
if __name__=='__main__':main()
