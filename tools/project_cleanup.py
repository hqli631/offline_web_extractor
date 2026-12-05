"""One-off explicit retention manifest. Moves are executed with native PowerShell."""
import ast,json
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
ARCHIVE=ROOT.parent/'offline_web_extractor_archive'/'cleanup-20261205'
def main():
    keep=set()
    def file(p):
        p=ROOT/p
        if not p.is_file():raise ValueError('Missing retention file: '+str(p.relative_to(ROOT)))
        keep.add(p)
    def tree(p):
        keep.update(x for x in (ROOT/p).rglob('*') if x.is_file() and '__pycache__' not in x.parts)
    for p in ('src','samples'):tree(p)
    docs=('RUBRICS_V2_PROTOCOL.md','AGENT_INTERFACE.md','SFT_DATA_PROTOCOL.md','REALWEB_V9_TRAINING_PLAN.md',
        'REALWEB_GRPO_V10_ADJUSTMENT_PLAN.md','REALWEB_GRPO_V10_EXECUTION.md','REALWEB_OPD_REPAIR_ONLY_PLAN.md')
    for n in docs:file('docs/'+n)
    tests=('test_extractor','test_content_blocks','test_code_blocks','test_heading_footnotes','test_breadcrumb_heading',
        'test_container_semantics','test_agent_rules','test_dom_similarity','test_dom_lsh','test_dom_cluster',
        'test_rule_registry','test_cluster_release','test_cluster_episode','test_cluster_reward_v2','test_cpu_batch',
        'test_grpo_core','test_realweb10','test_realweb11','test_realweb12')
    for n in tests:file('tests/'+n+'.py')
    if (ROOT/'tests/__init__.py').exists():file('tests/__init__.py')
    pending=['realweb9_runtime','realweb9_training','realweb10_runtime','realweb10_train','realweb12_runtime',
        'realweb12_exploration','realweb11_plan','realweb11_four_model_report','realweb12_delivery',
        'project_cleanup','stage3_multi','stage3_rules','stage4_episodes']
    pending+=['realweb9_remote','realweb12_remote','stage5_ssh']
    for path in list(keep):
        if path.suffix!='.py':continue
        for node in ast.walk(ast.parse(path.read_text(encoding='utf-8-sig'))):
            if isinstance(node,ast.ImportFrom) and node.module:
                if node.module=='tools':pending.extend(a.name for a in node.names)
                elif node.module.startswith('tools.'):pending.append(node.module.split('.')[1])
    seen=set()
    while pending:
        n=pending.pop();p=ROOT/'tools'/f'{n}.py'
        if n in seen or not p.exists():continue
        seen.add(n);keep.add(p)
        for node in ast.walk(ast.parse(p.read_text(encoding='utf-8-sig'))):
            if isinstance(node,ast.ImportFrom) and node.module:
                if node.module=='tools':pending.extend(a.name for a in node.names)
                elif node.module.startswith('tools.'):pending.append(node.module.split('.')[1])
    for n in ('severity_keyword_map.v1.json','project3.judge.response_protocol.v2.json'):file('configs/'+n)
    # Stable presentation, task inputs and raw traces supporting the current result.
    for n in ('comparison.csv','comparison.json','FINAL_REPORT.md','index.html','quality_components.json',
        'quality_score_definition.json','presentation_revision_audit.json','tasks.json','manifest.json','opd_step_diagnosis.json'):
        file('outputs/realweb_training.v11/'+n)
    tree('outputs/realweb_training.v11/downloaded/run11')
    # The previous failed candidate is archived; preserve its logs, not obsolete weight.
    keep={p for p in keep if 'step-20' not in p.relative_to(ROOT).parts or 'realweb_training.v11' not in p.parts}
    for n in ('config.json','manifest.json','reward_audit.json','candidate_audit.json','quality_metric_definition.json'):
        file('outputs/realweb_training.v10/'+n)
    tree('outputs/realweb_training.v10/downloaded/run10')
    keep={p for p in keep if not ('realweb_training.v10' in p.parts and any(x in p.parts for x in ('smoke-adapter','group-8','group-12','group-16','group-17')))}
    # Selected weights remain local; no optimizer binaries needed for inference.
    keep={p for p in keep if p.name!='training_state.pt'}
    for n in ('config.json','manifest.json','train.jsonl','cost_summary.json','opd-labels-1.json','opd-labels-2.json','opd-labels-3.json'):
        file('outputs/realweb_training.v9.run/'+n)
    for n in ('sft/step-100','opd/round-3/adapter'):tree('outputs/realweb_training.v9.run/downloaded/run9/'+n)
    for n in ('sft/receipt.json','sft/loss.jsonl','opd/round-3/receipt.json','opd/round-3/loss.jsonl'):
        file('outputs/realweb_training.v9.run/downloaded/run9/'+n)
    file('outputs/realweb_training.v9.run/teacher/ledger.json')
    v12='outputs/realweb_training.v12.run/'
    for p in (ROOT/v12).iterdir():
        if p.is_file() and p.suffix in ('.json','.csv','.md','.html') and p.name not in ('tasks.json','train.jsonl','historical_teacher_labels.json'):keep.add(p)
    tree(v12+'downloaded/run12');file(v12+'downloaded/training.log')
    # Keep only latest repair weights; other checkpoints' evaluation traces remain.
    keep={p for p in keep if not ('realweb_training.v12.run' in p.parts and any(x in p.parts for x in ('step-10','step-15','step-20','step-25')))}
    rootkeep={'.git','.baseline-venv','.env.stage5-ssh','env.local','.gitignore','README.md','requirements.txt',
        'requirements-baseline.txt','requirements-pilot.txt','run.py','run.cmd'}
    moves=[]
    def visit(p):
        if p in keep:return
        if p.is_dir() and any(p in q.parents for q in keep):
            for x in p.iterdir():visit(x)
        else:moves.append(p)
    for p in ROOT.iterdir():
        if p.name not in rootkeep:visit(p)
    plan=dict(root=str(ROOT),archive=str(ARCHIVE),moves=[str(p.relative_to(ROOT)) for p in moves],retained_files=len(keep),
        tools=sorted(seen),note='Historical files moved outside active project; credentials and venv untouched; duplicate archives/caches deleted separately.')
    target=ROOT.parent/'project3_cleanup_plan.json';target.write_text(json.dumps(plan,ensure_ascii=False,indent=2),encoding='utf8')
    print(json.dumps(dict(plan=str(target),moves=len(moves),retained_files=len(keep),retained_tools=len(seen)),ensure_ascii=False))
if __name__=='__main__':main()
