"""Stage-three local demo: no model imports, calls, or inference spending."""
import argparse
from collections import Counter
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
from urllib.request import Request, urlopen

from lxml import html

from src.webextractor.agent_rules import validate_rule
from src.webextractor.rule_agent import run_agent
from src.webextractor.rule_registry import RuleRegistry, digest, runtime_result
from src.webextractor.extractor_density import extract_with_density_fallback
from src.webextractor.dom_similarity import structural_features
from src.webextractor.dom_cluster import multiset_jaccard

ROOT = Path(__file__).resolve().parents[1]
CLUSTER = 'python-sphinx-v1'
ROLE = "//*[@role='main']"
THRESHOLDS = dict(reference=1.0, development=1.0, holdout=1.0)


def save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('x', encoding='utf8') as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def prepare(directory):
    """Only fetching public HTML uses networking; this action never uses an API."""
    if directory.exists():
        raise ValueError('Use a new output directory')
    directory.mkdir(parents=True)
    old = json.loads((ROOT/'samples/dom_similarity.stage2.v1.json').read_bytes())
    by_id = {p['id']:p for p in old['pages']}
    splits = dict(reference=[], development=[], holdout=[])
    for split, code in [('reference','python-appetite'), ('reference','python-interpreter'),
                        ('development','python-controlflow')]:
        page = by_id[code]
        path = (ROOT/'samples'/page['html']).resolve()
        if sha(path.read_bytes()) != page['sha256']:
            raise ValueError('Existing source drift')
        splits[split].append(dict(id=code, path=str(path), sha256=page['sha256'],
            source_kind='real', historical_role='development',
            selection_reason='Short introductory prose' if code=='python-appetite' else
                             'Code and nested headings' if split=='reference' else 'Longer code-rich development page'))
    historical = {}
    for folder in ('samples', 'outputs'):
        for path in (ROOT/folder).rglob('*.html'):
            historical.setdefault(sha(path.read_bytes()), str(path.relative_to(ROOT)))
    for stem in ('modules', 'errors'):
        url = 'https://docs.python.org/3/tutorial/'+stem+'.html'
        with urlopen(Request(url, headers={'User-Agent':'OfflineWebExtractorProject/1.0'}), timeout=45) as response:
            raw = response.read(2000001)
            if len(raw)>2000000 or response.status!=200:
                raise ValueError('Incomplete public HTML response')
            metadata = dict(url=url, final_url=response.url, http_status=response.status,
                            fetched_at=datetime.now(timezone.utc).isoformat(), bytes=len(raw), sha256=sha(raw))
        if sha(raw) in historical:
            raise ValueError('Holdout source already exposed; do not relabel')
        path = directory/(stem+'.html')
        path.write_bytes(raw)
        save(directory/(stem+'.source.json'),metadata)
        splits['holdout'].append(dict(id='python-'+stem, path=str(path.resolve()), sha256=sha(raw),
            source_kind='real', historical_role='new_unscored', selection_reason='Preselected unseen tutorial page; not supplied to Agent'))
    manifest = dict(cluster_id=CLUSTER, splits=splits, thresholds=THRESHOLDS,
                    holdout_is_new=True, api_calls=0,
                    quality_contract='Unique role=main, nonempty content, source p/pre text coverage >= 0.98; deterministic structural check, not semantic gold',
                    drift_threshold=.7, feature_mode='full-presence')
    save(directory/'manifest.json',manifest)
    print(json.dumps(dict(prepared=True,pages=5,api_calls=0,manifest=str(directory/'manifest.json'))))


class OfflineProvider:
    name = 'offline-heuristic-reference-only'
    def generate(self, prompt, **kwargs):
        # Read only Agent-provided representatives. No development/holdout access.
        trees = [html.document_fromstring(p['html']) for p in prompt['reference_pages']]
        for selector in (ROLE, '//main', '//article'):
            if all(len(t.xpath(selector))==1 for t in trees):
                return dict(content=dict(version=1,container_xpath=selector,exclude_xpaths=[]),usage=None)
        raise ValueError('No shared representative container')


def norm(text):
    return ' '.join(text.split())


def assess(source, rule, *, allow_fallback=True):
    execution, status = runtime_result(source, rule)
    result = execution.get('result') or {}
    root = html.document_fromstring(source)
    bodies = root.xpath(ROLE)
    coverage = 0.0
    if status=='ok':
        if len(bodies)!=1:
            status='quality_fail'
        else:
            expected=[norm(''.join(n.itertext())) for n in bodies[0].xpath('.//p | .//pre')]
            expected=[text for text in expected if text]
            text=norm(' '.join(b['text'] for b in result.get('blocks',[])))
            coverage=sum(t in text for t in expected)/len(expected) if expected else 0
            if not result.get('blocks') or coverage<.98:
                status='partial_coverage'
    success=status=='ok'
    fallback=None
    if not success and allow_fallback:
        value=extract_with_density_fallback(source).to_dict()
        fallback=dict(status=value['status'],block_count=len(value['blocks']),
                      quality_verified=False, method='density_or_existing_heuristic')
    return dict(success=success,status=status,runtime_status=execution['status'],coverage=coverage,
                match_count=execution.get('match_count'),block_count=len(result.get('blocks',[])),
                selected_xpath=execution.get('selected_xpath'), fallback=fallback,
                extraction=result, recovery_options=[] if success else ['recluster','reselect_representatives','density_fallback'])


def geometry(pages):
    features={p['id']:structural_features(Path(p['path']).read_bytes(),'full-presence') for p in pages}
    distances={(a,b):1-multiset_jaccard(features[a],features[b]) for a in features for b in features if a!=b}
    medoid=min(features,key=lambda a:sum(distances[a,b] for b in features if a!=b))
    return dict(medoid=medoid,max_member_distance=max(distances.values()),
                medoid_distances={b:distances.get((medoid,b),0) for b in features},
                feature_mode='full-presence', grouping='Template assignment corroborated by shared-rule validation; no similarity threshold tuning')


def run(directory, resume_lifecycle=False):
    manifest=json.loads((directory/'manifest.json').read_bytes())
    output=directory/'result.json'
    if output.exists() or ((directory/'run.lock').exists() and not resume_lifecycle):
        raise ValueError('Experiment consumed; preserve original')
    if resume_lifecycle:
        lock=json.loads((directory/'run.lock').read_bytes())
        if lock['manifest_sha256']!=sha((directory/'manifest.json').read_bytes()):
            raise ValueError('Manifest changed after first validation')
    else:
        save(directory/'run.lock',dict(manifest_sha256=sha((directory/'manifest.json').read_bytes())))
    splits=manifest['splits']
    references=[dict(id=p['id'],source=Path(p['path']).read_bytes()) for p in splits['reference']]
    if resume_lifecycle:
        trace=json.loads((directory/'agent_trace.json').read_bytes())
    else:
        trace=run_agent(references,OfflineProvider(),max_attempts=1,evidence_chars=100000,total_timeout=60)
        save(directory/'agent_trace.json',trace)
    if not trace['runtime_accepted']:
        raise ValueError('Representative-only Agent failed')
    registry=RuleRegistry(directory/'registry')
    provenance=dict(provider=trace['provider_kind'],agent_trace_sha256=digest(trace),api_calls=0,
                    note='Heuristic Agent, no LLM generation claim')
    if resume_lifecycle:
        first=registry.record(CLUSTER,1)
        envelope=json.loads((directory/'registry'/CLUSTER/'validation-v1.json').read_bytes())
        report=envelope['report']
        if digest(report)!=envelope['sha256'] or report['rule_sha256']!=digest(first) or registry.active_version(CLUSTER)!=1:
            raise ValueError('Original release changed; cannot finish lifecycle')
    else:
        first=registry.register(CLUSTER,trace['selected_rule'],splits,provenance=provenance)
        report=registry.validate(CLUSTER,first['rule_version'],assess,thresholds=manifest['thresholds'])
    if not report['passed']:
        save(output,dict(status='VALIDATION_FAILED',report=report,api_calls=0));return
    if not resume_lifecycle:registry.publish(CLUSTER,1)
    # Equivalent cleanup version demonstrates real publication then rollback.
    second_rule=dict(trace['selected_rule'],exclude_xpaths=[".//a[contains(concat(' ',normalize-space(@class),' '),' headerlink ')]"])
    registry.register(CLUSTER,second_rule,splits,provenance=dict(provenance,kind='authored_equivalent_cleanup_for_lifecycle_demo'))
    second=registry.validate(CLUSTER,2,assess,thresholds=manifest['thresholds'])
    if not second['passed']:
        raise ValueError('Equivalent revision unexpectedly failed')
    registry.publish(CLUSTER,2)
    restored=registry.rollback(CLUSTER,'Explicit lifecycle demonstration; restore previous verified version')
    bad=dict(version=1,container_xpath='//article[@id="missing"]',exclude_xpaths=[])
    registry.register(CLUSTER,bad,splits,provenance=dict(kind='authored_negative_test',api_calls=0))
    rejected=registry.validate(CLUSTER,3,assess,thresholds=manifest['thresholds'])
    try:registry.publish(CLUSTER,3)
    except ValueError:rejection_preserved=registry.active_version(CLUSTER)==1
    else:raise ValueError('Failed rule incorrectly published')
    pages=[p for group in splits.values() for p in group]
    reference=references[0]['source'];tree=html.document_fromstring(reference)
    tree.xpath(ROLE)[0].set('role','region')
    drift=html.tostring(tree)
    observed=assess(drift,trace['selected_rule'])
    similarity=multiset_jaccard(structural_features(reference,'full-presence'),structural_features(drift,'full-presence'))
    result=dict(status='STAGE3_BASIC_DEMO_COMPLETE',api_calls=0,model_cost_cny=0,
        manifest_sha256=sha((directory/'manifest.json').read_bytes()),
        records=[registry.view(CLUSTER,v) for v in (1,2,3)],
        rollback=dict(from_version=2,to_version=restored,failed_candidate_kept_old_active=rejection_preserved),
        metrics=dict(cluster_purity=1.0,false_merge_rate=0.0,false_split_rate=0.0,
            cluster_rule_success_rate=report['success_rate'],cluster_holdout_failure_rate=1-report['holdout_success_rate'],
            validated_page_count=report['validated_page_count'],fallback_rate=report['fallback_rate'],failure_breakdown=report['failure_breakdown']),
        geometry=geometry(pages),validation=report,
        drift_demo=dict(source_kind='controlled_attribute_mutation',fingerprint_similarity=similarity,
            dom_feature_changed=similarity<manifest['drift_threshold'],candidate_container_changed=observed['match_count']!=1,
            success_rate_before=1.0,success_rate_after=float(observed['success']),
            fallback_rate_before=0.0,fallback_rate_after=float(bool(observed['fallback'])),result=observed),
        limitations=['One same-template cluster; purity/merge/split numbers describe this five-page positive-only corpus, not broad clustering quality.',
                    'Independent holdout means new pages excluded from generation; same site/template, not unseen-site generalization.',
                    'Deterministic coverage is structural evidence, not semantic gold or independent Judge qualification.',
                    'Offline heuristic Agent and authored lifecycle revisions; no new model capability evidence.'],reward_eligible=False)
    save(output,result)
    for row in report['rows']:
        save(directory/'extractions'/(row['id']+'.json'),row['extraction'])
    print(json.dumps(dict(status=result['status'],metrics=result['metrics'],api_calls=0)))


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',choices=['prepare','run','finish-lifecycle'])
    p.add_argument('--directory',default='outputs/stage3_rules.v1')
    args=p.parse_args();directory=ROOT/args.directory
    {'prepare':prepare,'run':run,'finish-lifecycle':lambda d:run(d,resume_lifecycle=True)}[args.action](directory)


if __name__=='__main__':main()
