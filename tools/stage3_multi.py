"""Cluster first, then choose representatives, generate, validate, and publish offline."""
import argparse
from collections import Counter
from copy import deepcopy
import json
from pathlib import Path

from lxml import html

from tools.stage3_corpus import DIRECTORY
from tools.stage3_rules import ROOT, save, sha
from src.webextractor.cluster_release import (clustering, shell_features, OfflineRuleProvider,
    evaluate, monitor_batch, QUALITY, THRESHOLD, SELECTORS, EXCLUSIONS)
from src.webextractor.rule_agent import run_agent
from src.webextractor.rule_registry import RuleRegistry, digest


def plan(directory):
    if (directory/'release_plan.json').exists():raise ValueError('Release plan already frozen')
    pages=[p for p in json.loads((directory/'sources.json').read_bytes())['pages'] if 'path' in p]
    if len({p['sha256'] for p in pages})!=len(pages):raise ValueError('Duplicate HTML')
    cluster=clustering(pages)
    by_id={p['id']:p for p in pages}
    groups=[]
    for index,members in enumerate(cluster['partition']['clusters'],1):
        cluster_id=f'cluster-{index:02d}'
        # Use only the collection plan's reference/development pool to select references.
        allowed=sorted([by_id[key] for key in members if by_id[key]['planned_split']!='holdout'],key=lambda p:p['id'])
        held=[by_id[key] for key in members if by_id[key]['planned_split']=='holdout']
        if len(allowed)<3 or not held:
            groups.append(dict(cluster_id=cluster_id,members=members,status='insufficient_split_members',
                               recovery_action='density_fallback_without_rule_publication'))
            continue
        reference=allowed[:2];development=allowed[2:]
        split=dict(reference=reference,development=development,holdout=held)
        for role,rows in split.items():
            for page in rows:
                page['selection_reason']='First two stable ids from predeclared non-holdout pool' if role=='reference' else 'Remaining predeclared non-holdout pages' if role=='development' else 'Predeclared holdout; excluded from rule generation and repair'
        groups.append(dict(cluster_id=cluster_id,members=members,status='planned',splits=split))
    code=('src/webextractor/cluster_release.py','src/webextractor/rule_registry.py','src/webextractor/agent_rules.py',
          'src/webextractor/rule_agent.py','src/webextractor/extractor.py','src/webextractor/content_blocks.py',
          'src/webextractor/extractor_density.py','src/webextractor/dom_cluster.py','tools/stage3_multi.py')
    save(directory/'release_plan.json',dict(version=1,cluster_result=cluster,groups=groups,
        model_calls=0,thresholds=dict(reference=1.0,development=1.0,holdout=1.0),quality=QUALITY,
        clustering_threshold=THRESHOLD,selectors=SELECTORS,exclusions=EXCLUSIONS,
        code_sha256={p:sha((ROOT/p).read_bytes()) for p in code},sources_sha256=sha((directory/'sources.json').read_bytes()),
        contract='Structural article scope, p/pre coverage >=0.95 and supported lexical token ratio >=0.98. Not semantic gold.',
        holdout_note='Collection roles frozen before first extraction. Same-template source holdout, not site-independent. Historical hash overlap cannot enter holdout.',
        unsupported_cluster_policy='Keep as singleton/insufficient; execute fallback, never publish unvalidated rules.'))
    print(json.dumps(dict(planned_pages=len(pages),clusters=len(groups),rule_candidates=sum(g['status']=='planned' for g in groups),api_calls=0)))


def execute(directory):
    plan=json.loads((directory/'release_plan.json').read_bytes())
    if any(sha((ROOT/p).read_bytes())!=h for p,h in plan['code_sha256'].items()):raise ValueError('Frozen code drift')
    if sha((directory/'sources.json').read_bytes())!=plan['sources_sha256']:raise ValueError('Source list changed')
    save(directory/'release.lock',dict(plan_sha256=digest(plan)))
    registry=RuleRegistry(directory/'registry');rows=[]
    # The only rule generator is offline and receives representatives from the cluster output.
    for group in plan['groups']:
        cid=group['cluster_id']
        if group['status']!='planned':
            rows.append(dict(cluster_id=cid,status=group['status'],members=group['members']));continue
        splits=group['splits']
        for page in splits['holdout']:
            if page['historical_hash_overlap']:raise ValueError('Exposed holdout')
        refs=[dict(id=p['id'],source=Path(p['path']).read_bytes()) for p in splits['reference']]
        trace=run_agent(refs,OfflineRuleProvider(),max_attempts=1,evidence_chars=100000,total_timeout=60)
        save(directory/'traces'/(cid+'.json'),trace)
        if not trace['runtime_accepted']:
            rows.append(dict(cluster_id=cid,status='generation_failed',members=group['members']));continue
        registry.register(cid,trace['selected_rule'],splits,provenance=dict(provider=trace['provider_kind'],
            trace_sha256=digest(trace),cluster_plan_sha256=digest(group),api_calls=0))
        validation=registry.validate(cid,1,evaluate,thresholds=plan['thresholds'])
        if validation['passed']:registry.publish(cid,1)
        row=dict(cluster_id=cid,status='active' if validation['passed'] else 'rejected',members=group['members'],
                 registration=registry.view(cid,1),validation=validation)
        rows.append(row)
        save(directory/'cluster_results'/(cid+'.json'),row)
    save(directory/'release_results.json',dict(status='RELEASE_WORKFLOW_COMPLETED',clusters=rows,api_calls=0,model_cost_cny=0,
         plan_sha256=digest(plan),reward_eligible=False))
    print(json.dumps(dict(clusters=[dict(id=r['cluster_id'],status=r['status'],pages=len(r['members']),
        validation_rows=r.get('validation',{}).get('validated_page_count')) for r in rows],api_calls=0)))


def lifecycle(directory):
    results=json.loads((directory/'release_results.json').read_bytes())
    active=next(row for row in results['clusters'] if row['status']=='active')
    cid=active['cluster_id'];registry=RuleRegistry(directory/'registry');original=registry.record(cid,1)
    rule={key:original[key] for key in ('version','container_xpath','exclude_xpaths')}
    splits=original['input_pages']
    # Byte-identical re-release isolates lifecycle functionality from model quality claims.
    registry.register(cid,rule,splits,provenance=dict(kind='identical_rule_lifecycle_test',api_calls=0))
    second=registry.validate(cid,2,evaluate,thresholds=dict(reference=1.0,development=1.0,holdout=1.0))
    if not second['passed']:raise ValueError('Identical rule regressed')
    registry.publish(cid,2);registry.rollback(cid,'Lifecycle demonstration; restore first accepted version')
    registry.register(cid,dict(rule,container_xpath='//article[@id="absent"]'),splits,provenance=dict(kind='deliberate_invalid_candidate',api_calls=0))
    third=registry.validate(cid,3,evaluate,thresholds=dict(reference=1.0,development=1.0,holdout=1.0))
    try:registry.publish(cid,3)
    except ValueError:pass
    else:raise ValueError('Invalid release published')
    save(directory/'lifecycle.json',dict(cluster_id=cid,restored_version=registry.active_version(cid),
        records=[registry.view(cid,v) for v in (1,2,3)],negative_candidate_validation=third,
        note='Same consumed validation pages; lifecycle regression test, no new independent qualification',api_calls=0))


def monitor(directory, manifest_path=None):
    plan=json.loads((directory/'release_plan.json').read_bytes())
    results=json.loads((directory/'release_results.json').read_bytes())
    registry=RuleRegistry(directory/'registry')
    if manifest_path:
        config=json.loads(Path(manifest_path).read_bytes())
        reports=[]
        for batch in config['batches']:
            cid=batch['cluster_id'];group=next(g for g in plan['groups'] if g['cluster_id']==cid)
            rep=group['splits']['reference'][0]['id']
            baseline=next(r for r in results['clusters'] if r['cluster_id']==cid)['validation']
            reports.append(monitor_batch(registry,cid,batch['pages'],plan['cluster_result']['features'][rep],baseline,batch_id=batch['batch_id']))
        print(json.dumps(dict(batches=len(reports),api_calls=0)));return
    batches=[]
    for row in results['clusters']:
        if row['status']!='active':continue
        cid=row['cluster_id'];record=registry.record(cid,1);reference=record['input_pages']['reference'][0]
        raw=Path(reference['path']).read_bytes()
        for kind in ('normal','attribute-drift','dom-drift'):
            doc=html.document_fromstring(raw)
            if kind!='normal':
                selector=record['container_xpath'];node=doc.xpath(selector)[0]
                node.tag='section'
                for attribute in ('role','id','class'):node.attrib.pop(attribute,None)
                if kind=='dom-drift':
                    wrapper=html.Element('div');wrapper.set('class','new-template-shell');node.addprevious(wrapper);wrapper.append(node)
                source=html.tostring(doc,encoding='utf8')
            else:source=raw
            path=directory/'monitor_inputs'/(cid+'-'+kind+'.html');path.parent.mkdir(exist_ok=True);path.write_bytes(source)
            batches.append(dict(cluster_id=cid,batch_id=kind,pages=[dict(id=cid+'-'+kind,path=str(path.resolve()),sha256=sha(source))],
                source_kind='real_replay' if kind=='normal' else 'controlled_template_mutation'))
    config=dict(batches=batches,api_calls=0)
    save(directory/'monitor_manifest.json',config)
    reports=[]
    for batch in batches:
        group=next(g for g in plan['groups'] if g['cluster_id']==batch['cluster_id'])
        rep=group['splits']['reference'][0]['id']
        baseline=next(r for r in results['clusters'] if r['cluster_id']==batch['cluster_id'])['validation']
        reports.append(monitor_batch(registry,batch['cluster_id'],batch['pages'],plan['cluster_result']['features'][rep],baseline,batch_id=batch['batch_id']))
    save(directory/'monitor_results.json',dict(batches=reports,api_calls=0,
        note='Reusable manifest-driven batch monitoring. Controlled drift and real replays reported separately; no natural-drift claim.'))
    print(json.dumps(dict(monitor_batches=len(reports),api_calls=0)))


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('action',choices=('plan','run','lifecycle','monitor'))
    p.add_argument('--directory',default=str(DIRECTORY));p.add_argument('--manifest')
    args=p.parse_args();directory=Path(args.directory)
    if args.action=='monitor':monitor(directory,args.manifest)
    else:{'plan':plan,'run':execute,'lifecycle':lifecycle}[args.action](directory)


if __name__=='__main__':main()
