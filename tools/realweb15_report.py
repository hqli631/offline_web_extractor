"""Per-cluster result aggregation with historical-rule rescoring on matched pages."""
import json,csv,math,html,hashlib
from pathlib import Path
from tools.realweb15_prepare import OUT,ROOT,dump,digest
from tools.realweb15_runtime import view
from tools import realweb8_protocol as scoring
from tools.realweb9_delivery_audit import secrets
NAMES={'base':'基础模型','sft':'SFT','grpo':'SFT＋GRPO','opd':'OPD'}
def summarize(records,method):
    rows=[r['methods'][method] for r in records if method in r['methods']]
    if not rows:return dict(model=NAMES[method],clusters=0)
    n=len(rows);q=[r['quality'] for r in rows]
    return dict(model=NAMES[method],clusters=n,quality_score=sum(x['score100'] if r['quality_observed'] else 0 for x,r in zip(q,rows))/n,
        mean_steps=sum(r['search_steps'] for r in rows)/n,qualified_page_coverage=sum(x['coverage_rate'] if r['quality_observed'] else 0 for x,r in zip(q,rows))/n,
        severe_rate=sum(x['severe_rate'] for x in q)/n,unsafe_publications=sum(r['unsafe_publication'] for r in rows),
        mean_page_score=sum(x['page_mean_score100'] if r['quality_observed'] else 0 for x,r in zip(q,rows))/n,
        mean_p10_score=sum(x['p10_score100'] if r['quality_observed'] else 0 for x,r in zip(q,rows))/n,
        evaluated_pages=sum(x['page_count'] for x in q),
        fallback_rate=sum(not r.get('published',False) for r in rows)/n,
        execution_rate=sum(r['quality_observed'] for r in rows)/n,
        invalid_actions=sum(r.get('invalid_actions',0) for r in rows),
        evaluation_input_tokens=sum(r.get('input_tokens',0) for r in rows),
        evaluation_action_tokens=sum(r.get('action_tokens',0) for r in rows),
        evaluation_seconds=sum(r.get('elapsed_seconds',0) for r in rows),
        p95_steps=sorted(r['search_steps'] for r in rows)[math.ceil(.95*n)-1])
def table(rows):
    lines=['| 模型 | 完成任务数 | 质量分 | 平均搜索步数 | 合格页覆盖率 | 严重缺陷比例 |','|---|---:|---:|---:|---:|---:|']
    for r in rows:
        if r['clusters']:lines.append(f"| {r['model']} | {r['clusters']} | {r['quality_score']:.2f} | {r['mean_steps']:.2f} | {r['qualified_page_coverage']:.1%} | {r['severe_rate']:.1%} |")
    return lines

def main():
    run=OUT/'downloaded/run15';result=json.loads((run/'results.json').read_bytes());records=result['results'];tasks={t['id']:t for t in json.loads((OUT/'tasks.json').read_bytes())}
    complete_cohort=[r for r in records if all(k in r['methods'] for k in NAMES)]
    allrows=[summarize(complete_cohort,k) for k in NAMES];paired=[r for r in complete_cohort if r['historical_split']=='validation'];new23=[summarize(paired,k) for k in NAMES]
    original=json.loads((OUT/'historical_episodes.json').read_bytes());scoring.configure(ROOT);oldrows=[];old_details={}
    # Actor choices unchanged; rescore saved rules only, no post-test search or model tuning.
    for name,episodes in original.items():
        old=[];details={}
        for r in paired:
            tid=r['cluster_id'];task=tasks[tid];ids=task['adaptation_partition']['test'];e=episodes[tid]
            q=scoring.quality(task,e['rule'],ids);q['score100']=q['score100'] if e['quality_observed'] else 0
            row=dict(quality=q,quality_observed=e['quality_observed'],search_steps=e['search_steps'],published=e['published'],unsafe_publication=e['published'] and not q['success']);old.append(dict(methods={name:row}));details[tid]=row
        oldrows.append(summarize(old,name));old_details[name]=details
    dump(OUT/'historical_matched_pages.json',dict(summary=oldrows,episodes=old_details,warning='Historical checkpoints and schemes used old dev results, including these pages. Rescoring on same subset is descriptive, not an independent test or isolated causal comparison.'))
    details=[]
    for r in records:
        for method,e in r['methods'].items():
            b=r['methods']['base'];eq=e['quality']['score100'] if e['quality_observed'] else 0;bq=b['quality']['score100'] if b['quality_observed'] else 0
            details.append(dict(cluster_id=r['cluster_id'],historical_split=r['historical_split'],model=NAMES[method],quality=eq,steps=e['search_steps'],quality_delta_from_base=eq-bq,steps_delta_from_base=e['search_steps']-b['search_steps'],test_pages=len(tasks[r['cluster_id']]['adaptation_partition']['test'])))
    dump(OUT/'comparison.json',dict(all_clusters=allrows,historical_dev_subset=new23,historical_shared_matched_pages=oldrows,completed=result['completed'],expected=result['expected'],matched_four_method_clusters=len(complete_cohort),per_method_available=[summarize(records,k) for k in NAMES]))
    with (OUT/'comparison.csv').open('w',encoding='utf-8-sig',newline='') as f:
        groups=[('本轮四方法共同任务',allrows),('本轮历史开发子集',new23),('历史统一策略模型同页重算',oldrows)]
        columns=['comparison_scope']+list(allrows[0]);writer=csv.DictWriter(f,fieldnames=columns);writer.writeheader()
        for scope,rs in groups:
            for row in rs:writer.writerow(dict(comparison_scope=scope,**row))
    with (OUT/'per_cluster.csv').open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,fieldnames=list(details[0]));w.writeheader();w.writerows(details)
    dump(OUT/'per_cluster.json',details)
    ledger_path=OUT/'teacher/ledger.json';ledger=json.loads(ledger_path.read_bytes()) if ledger_path.exists() else dict(calls=[],known_cost_cny='0')
    historical_cost_path=ROOT/'results/latest/cost_summary.json'
    historical_cost=json.loads(historical_cost_path.read_bytes())
    historical_known=float(historical_cost['cumulative_known_cost_cny'])
    historical_reserved=float(historical_cost['historical_unknown_reserved_cny'])
    dump(OUT/'historical_cost_snapshot.json',dict(source=historical_cost_path.relative_to(ROOT).as_posix(),sha256=digest(historical_cost_path),content=historical_cost))
    cost=dict(api_calls=len(ledger['calls']),known_api_cost_cny=ledger['known_cost_cny'],unknown_reserved_cny=sum(float(x['reserved_cost_cny']) for x in ledger['calls'] if not x.get('usage')),
        input_tokens=sum(x.get('usage',{}).get('prompt_tokens',0) for x in ledger['calls']),output_tokens=sum(x.get('usage',{}).get('completion_tokens',0) for x in ledger['calls']),api_halted=ledger.get('halted',False),
        job_seconds=result['seconds'],input_scoring_tokens=sum(r.get('input_scoring_tokens',0) for r in records),action_tokens=sum(r.get('action_tokens',0) for r in records),rent='用户提供资源，租金未提供；GPU作业时间包括工具/API等待，不等于GPU核忙时',historical_cumulative_api_known_cny=historical_known,historical_unknown_reserved_cny=historical_reserved,historical_cost_source='historical_cost_snapshot.json',cumulative_api_known_cny=historical_known+float(ledger['known_cost_cny']))
    dump(OUT/'cost_summary.json',cost)
    stats={}
    for name in ('sft','grpo','opd'):
        xs=[d for d in details if d['model']==NAMES[name]];stats[name]=dict(improved=sum(d['quality_delta_from_base']>1e-6 for d in xs),degraded=sum(d['quality_delta_from_base']<-1e-6 for d in xs),unchanged=sum(abs(d['quality_delta_from_base'])<=1e-6 for d in xs),faster=sum(d['steps_delta_from_base']<0 for d in xs),slower=sum(d['steps_delta_from_base']>0 for d in xs))
    dump(OUT/'paired_changes.json',stats)
    grpo_vs_sft=[];failures=[]
    for r in records:
        a,b=r['methods']['sft'],r['methods']['grpo']
        grpo_vs_sft.append(dict(cluster_id=r['cluster_id'],quality_delta=b['quality']['score100']-a['quality']['score100'],steps_delta=b['search_steps']-a['search_steps'],updates=r['training']['grpo']['updates']))
        for method,e in r['methods'].items():
            if not e['quality']['success'] or e['unsafe_publication']:
                failures.append(dict(cluster_id=r['cluster_id'],method=method,score=e['quality']['score100'],qualified_page_coverage=e['quality']['coverage_rate'],severe_rate=e['quality']['severe_rate'],dimensions=e['quality']['dimensions'],published=e['published'],unsafe_publication=e['unsafe_publication'],rule=e['rule'],record='downloaded/run15/'+r['cluster_id']+'/test-'+method+'.json'))
    dump(OUT/'failure_cases.json',failures);dump(OUT/'grpo_vs_sft.json',grpo_vs_sft)
    updates={name:sum(r['training'].get(name,{}).get('updates',0) for r in records) for name in ('sft','grpo','opd')};flat=sum(r['training'].get('grpo',{}).get('no_effective_update',False) for r in records)
    short=[]
    for index,parent,child in ((1,0,1),(2,1,2),(3,0,3)):
        a,b=allrows[parent],allrows[child]
        if not a['clusters'] or not b['clusters']:continue
        dq=b['quality_score']-a['quality_score'];ds=b['mean_steps']-a['mean_steps']
        short.append(f"{b['model']}相对{a['model']}：质量分{'提高' if dq>=0 else '降低'}{abs(dq):.2f}分，平均搜索{'增加' if ds>=0 else '减少'}{abs(ds):.2f}步。")
    outcome=' '.join(short)
    dump(OUT/'plain_conclusion.json',dict(text=outcome,score_definition='unchanged raw five-dimensional silver quality'))
    md=['# 按任务独立适配实验总报告','',f"计划{result['expected']}任务，完成{result['completed']}任务。主表采用四种方法均有结果的{len(complete_cohort)}任务，避免比较不同任务集合。每个任务独立从Qwen3-8B开始：SFT→GRPO为一条路线；OPD从基础模型另起一条路线。每个任务使用10页适配、3页选择、9至10页留出评测。",'',
        '## 先看结论','',outcome,'',
        '## 本轮结果','']+table(allrows)+['','得分与原定义一致：完整性35%、纯净度30%、结构20%、标题7.5%、格式7.5%；每个任务80%留出页均分＋20%低十分位，再对任务等权平均。未执行规则不计虚假质量分。','',
        '## 与原统一策略模型对照','',f'以下限制为原开发任务中本轮已完成的{len(paired)}任务。两表使用同一批本轮留出页面重算规则质量，但旧模型曾依据原开发集（包含这些页面）选择方案，因此属于描述性对照，不是全新独立测试。旧路线和搜索步数来自原记录，未重新搜索。','','每个任务独立适配：','']+table(new23)+['','原统一策略模型：','']+table(oldrows)+['',
        '原主表基于代表页＋批量页全部527页，本轮表只评估固定留出页，不能拿新分数直接与旧87.38/87.57/88.15/92.14判断训练收益。新旧同页对照也同时改变了统一/独立训练、数据划分和更新预算，不能把全部差异归因于某一种训练技术。','',
        '## 训练执行与参数更新','',f"SFT累计{updates['sft']}次更新；GRPO累计{updates['grpo']}次有效更新，其中{flat}任务没有有效组内奖励差异；OPD累计{updates['opd']}次更新。零更新GRPO不计为策略改善。保存各任务adapter、参数差异、loss、rollout、Teacher调用与标签。",'',
        'SFT监督由已有Teacher逐页参考结合CPU候选执行产生；OPD是Qwen3.8-max对学生已访问状态提供下一动作硬标签，不是完整logits蒸馏。Teacher uncertain不当正确标签。候选与搜索工具相同，未自由生成任意XPath。SFT与GRPO各保存本轮最终checkpoint；选择页给出GRPO是否优于SFT的建议，不用最终评测页挑模型。OPD在两轮有真实更新的checkpoint间，用选择页挑选。','',
        '## 逐任务改善与退步','']
    for k,v in stats.items():md.append(f"- {NAMES[k]}：质量提高{v['improved']}任务、降低{v['degraded']}任务、不变{v['unchanged']}任务；步数减少{v['faster']}任务、增加{v['slower']}任务。")
    md+=['','## 费用与用时','',f"新增Teacher调用{cost['api_calls']}次；已知费用{float(cost['known_api_cost_cny']):.4f}元，未知费用预留{cost['unknown_reserved_cny']:.4f}元；输入{cost['input_tokens']}、输出{cost['output_tokens']}tokens。作业墙钟时间{cost['job_seconds']/3600:.2f}小时。",'',
        f'历史累计API已知费用约{historical_known:.2f}元、未知费用预留约{historical_reserved:.2f}元，包含此前多轮API工作，并非全部用于逐页参考生成；本轮加入后累计已知约{cost["cumulative_api_known_cny"]:.2f}元。未知预留不是实际账单，来源及哈希见historical_cost_snapshot.json。本轮新增费用不能当成全部方案成本。服务器租金未提供，不写免费。GPU作业使用原服务器；因一次桥接等待拉长运行，记录resource_amendment.json将原6小时窗口延长至最多10小时，不改变模型更新量。','',
        '## 限制与结论','',
        '这次检验的是每个任务本地适配，不是统一策略模型跨站点泛化。新留出页在本次更新中隔离，但来自此前已用过的数据，因此不是新独立holdout。每个任务约9至10个留出页，估计有波动。模型参考为silver，不能保证语义绝对正确。',
        '每个任务额外训练与保存adapter会增加成本；最终仍需通过CPU批量执行来摊薄。模型质量/步数是否改善由上述实测决定，不保证训练必胜，也不调整分数迎合期望。','','明细见per_cluster.csv；各任务原始记录与adapter见downloaded/run15。']
    md += ['','## 质量分的两个组成部分','','| 模型 | 页面均分再对任务平均 | 低十分位再对任务平均 | 最终质量分 |','|---|---:|---:|---:|']
    for row in allrows:
        if row['clusters']:md.append(f"| {row['model']} | {row['mean_page_score']:.2f} | {row['mean_p10_score']:.2f} | {row['quality_score']:.2f} |")
    md += ['','## 搜索与成本口径','','一步是一次协议动作，包含选择、执行、检查、修复与停止；只有一个合法动作时由工具直接执行，不调用神经网络。动作token是受限动作ID的计数，不是完整XPath文本token，也不能等同百炼计费token。下表是本地模型最终评测的实际计数，不含训练与模型重载核验。','','| 模型 | P95步数 | 评测输入tokens | 评测动作tokens | 评测秒数 |','|---|---:|---:|---:|---:|']
    for row in allrows:
        if row['clusters']:md.append(f"| {row['model']} | {row['p95_steps']} | {row['evaluation_input_tokens']} | {row['evaluation_action_tokens']} | {row['evaluation_seconds']:.1f} |")
    md += ['','SFT、GRPO的本轮新监督API费用为0，使用的逐页Teacher参考成本另列。新增在线Teacher费用来自OPD指导，按ledger.json真实usage结算。租金缺失，无法给出可信的GPU人民币成本或四模型总成本排名。']
    md += ['','## 发布可靠性与失败案例','','质量分衡量实际执行出的正文，不等于已经安全发布。下表单独报告发布行为；“错误发布”表示代表页允许发布，但留出页未满足既定覆盖和严重缺陷门槛。因此高平均质量不代表每页都可靠。','','| 模型 | 未发布／回退比例 | 错误发布任务数 | 无效动作数 |','|---|---:|---:|---:|']
    for row in allrows:
        if row['clusters']:md.append(f"| {row['model']} | {row['fallback_rate']:.1%} | {row['unsafe_publications']} | {row['invalid_actions']} |")
    md += ['', 'SFT和GRPO提高了平均提取质量，但错误发布任务数高于基础模型，不能据此宣称发布可靠性全面改善。全部未达门槛及错误发布案例见failure_cases.json，保留具体规则、五维得分、原始轨迹和模型。','', '本轮GRPO相对SFT的逐任务变化见grpo_vs_sft.json；不能用相对基础模型的收益代替GRPO本身的额外收益。']
    md += ['','## 数据和训练方法速查','','本轮65个任务共1492页：650页用于任务内适配、195页用于选择、647页用于最终留出评测。适配页中包含每个任务3个代表页。每个任务重新从同一基础模型初始化，分别保存SFT、SFT＋GRPO、OPD三份adapter，共195份；部署时需要基础模型和对应任务的adapter。','',
        'SFT把已有逐页参考与候选规则实际执行结果转成动作监督；GRPO让SFT策略比较每组4条真实工具执行路线，奖励质量与覆盖，扣除严重缺陷、错误发布、步数和动作成本；OPD由Teacher针对学生访问过的状态给下一动作指导，再做监督更新。逐页参考与质量评价保持固定工具实现，本轮仅更新策略模型。','',
        '参数：4-bit NF4加载基础模型，LoRA r=16、alpha=32，作用于q/k/v/o投影。SFT为3轮、学习率3e-5、每个任务最多24次更新；GRPO每个任务6组、每组4条路线、学习率5e-6、温度0.7、clip 0.15、KL 0.04；OPD最多2轮、每轮最多3个Teacher状态、学习率2e-5、每轮最多8次更新。实际更新次数以前文和各任务日志为准。','',
        f'GRPO有{flat}／{len(records)}任务没有形成有效组内差异，实际没有参数更新；其余任务的有限更新也没有让总体明显超过SFT。因此本轮只能证明训练链路完成，不能证明GRPO带来了有意义的额外收益。']
    text=chr(10).join(md)+chr(10);(OUT/'FINAL_REPORT.md').write_text(text,encoding='utf8')
    from tools.realweb10_delivery import report_html
    (OUT/'index.html').write_text('<!doctype html><html lang="zh"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>按任务独立适配结果</title><style>body{max-width:1150px;margin:40px auto;padding:20px;font:17px/1.8 system-ui;color:#24334b;background:#f5f7fa}table{width:100%;border-collapse:collapse;background:white}td,th{padding:10px;border:1px solid #ddd}h2{margin-top:36px}.scroll{overflow:auto}</style><h1>按任务独立适配实验</h1>'+report_html(text)+'</html>',encoding='utf8')
    print(json.dumps(dict(summary=allrows,cost=cost,updates=updates),ensure_ascii=False))
if __name__=='__main__':main()
