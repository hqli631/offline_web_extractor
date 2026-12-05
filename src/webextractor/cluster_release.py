"""Offline multi-template rule release and batch drift checks, without model clients."""
from collections import Counter
from copy import deepcopy
import json
from pathlib import Path
import re

from lxml import html

from .agent_rules import validate_rule
from .rule_registry import RuleRegistry, digest, runtime_result
from .rule_agent import run_agent
from .dom_cluster import complete_linkage, pairwise_similarity, multiset_jaccard
from .extractor_density import extract_with_density_fallback

SELECTORS=("//*[@role='main']", '//main', '//article', "//*[@id='docContent']",
           "//div[contains(concat(' ',normalize-space(@class),' '),' fancy ')]")
EXCLUSIONS=(".//div[contains(concat(' ',normalize-space(@class),' '),' navheader ')]",
            ".//div[contains(concat(' ',normalize-space(@class),' '),' navfooter ')]",
            ".//*[contains(concat(' ',normalize-space(@class),' '),' nosearch ')]",
            './/nav', './/footer', './/details')
THRESHOLD=.8
QUALITY=dict(min_coverage=.95,min_purity=.98)


def tree(source):
    return html.document_fromstring(source,parser=html.HTMLParser(no_network=True))


def content_scope(document):
    for selector in SELECTORS:
        nodes=document.xpath(selector)
        if len(nodes)==1:return nodes[0],selector
    return None,None


def shell_features(source):
    """Body DOM paths with stable attributes; collapse content subtree to a marker.

    No host, URL, text, family label or page id. All pages use identical selectors.
    Content-independent shell avoids treating article length as a template change.
    """
    document=tree(source);scope,_=content_scope(document)
    body=document.find('body');features=Counter()
    def visit(node,path):
        if not isinstance(node.tag,str) or node.tag in ('script','style','noscript','svg','template'):return
        tag=node.tag
        classes=sorted(c for c in node.get('class','').split() if not re.search('[0-9]{3,}',c))
        identifier=node.get('id','')
        if re.search('[0-9]',identifier):identifier=''
        label=tag+('.'+'.'.join(classes) if classes else '')+('#'+identifier if identifier else '')+('@'+node.get('role') if node.get('role') else '')
        current=path+(label,)
        features['/'.join(current)]=1
        if node is scope:
            features['/'.join(current+('CONTENT',))]=1
            return
        # A depth limit bounds navigation widgets and per-page dynamic controls.
        if len(current)<6:
            for child in node:visit(child,current)
    if body is not None:visit(body,())
    return features


class OfflineRuleProvider:
    name='offline-heuristic-reference-only'
    def generate(self,prompt,**kwargs):
        documents=[tree(page['html']) for page in prompt['reference_pages']]
        for selector in SELECTORS:
            if all(len(doc.xpath(selector))==1 for doc in documents):
                # Fixed exclusion vocabulary, enabled only if observed in a representative.
                exclusions=[ex for ex in EXCLUSIONS if any(doc.xpath(selector)[0].xpath(ex) for doc in documents)]
                return dict(content=validate_rule(dict(version=1,container_xpath=selector,exclude_xpaths=exclusions)),usage=None)
        raise ValueError('No common container in representatives')


def normalized(text):return ' '.join(text.split())


def canonical_content(source):
    """Source-only structural contract; never derives expected scope from a rule."""
    doc=tree(source);scope,_=content_scope(doc)
    if scope is None:return None,[]
    clean=deepcopy(scope)
    for node in clean.xpath(' | '.join(EXCLUSIONS)+ ' | .//script | .//style'):
        if node.getparent() is not None:node.drop_tree()
    expected=[]
    for node in clean.xpath('.//p | .//pre'):
        # p inside pre is unusual; count each atomic text once.
        if node.tag=='p' and node.xpath('ancestor::pre'):continue
        text=normalized(''.join(node.itertext()))
        if text:expected.append(text)
    return clean,expected


def quality_metrics(source,result):
    clean,expected=canonical_content(source)
    predicted=normalized(' '.join(b['text'] for b in result.get('blocks',[])))
    coverage=sum(text in predicted for text in expected)/len(expected) if expected else None
    # Fraction of output lexical tokens supported by the source article scope.
    source_text=' '.join(clean.itertext()) if clean is not None else ''
    source_tokens=set(re.findall(r'\w+',normalized(source_text).lower()))
    output_tokens=re.findall(r'\w+',predicted.lower())
    purity=sum(t in source_tokens for t in output_tokens)/len(output_tokens) if output_tokens else 0
    return clean,coverage,purity


def evaluate(source,rule,allow_fallback=True):
    execution,status=runtime_result(source,rule)
    result=execution.get('result') or {}
    clean,coverage,purity=quality_metrics(source,result)
    if status=='ok':
        if clean is None or not result.get('blocks'):status='quality_fail'
        elif coverage is not None and coverage<QUALITY['min_coverage']:status='partial_coverage'
        elif purity<QUALITY['min_purity']:status='quality_fail'
    success=status=='ok'
    fallback=None
    if not success and allow_fallback:
        fallback_result=extract_with_density_fallback(source).to_dict()
        fallback=dict(method='density_or_existing_heuristic',status=fallback_result['status'],
                      blocks=len(fallback_result['blocks']),quality_verified=False)
    return dict(success=success,status=status,runtime_status=execution['status'],coverage=coverage,purity=purity,
                quality_contract='source p/pre coverage and supported lexical tokens; not semantic gold',
                match_count=execution.get('match_count'),selected_xpath=execution.get('selected_xpath'),
                block_count=len(result.get('blocks',[])),fallback=fallback,extraction=result)


def clustering(pages):
    features={p['id']:shell_features(Path(p['path']).read_bytes()) for p in pages}
    similarities=pairwise_similarity(features)
    partition=complete_linkage(features,THRESHOLD,similarities)
    predicted={p:i for i,c in enumerate(partition['clusters']) for p in c}
    labels={p['id']:p['manual_group'] for p in pages}
    pairs=list(similarities)
    same_pred=[(a,b) for a,b in pairs if predicted[a]==predicted[b]]
    same_true=[(a,b) for a,b in pairs if labels[a]==labels[b]]
    metrics=dict(cluster_purity=sum(max(Counter(labels[p] for p in c).values()) for c in partition['clusters'])/len(pages),
        false_merge_rate=sum(labels[a]!=labels[b] for a,b in same_pred)/len(same_pred) if same_pred else None,
        false_split_rate=sum(predicted[a]!=predicted[b] for a,b in same_true)/len(same_true) if same_true else None,
        predicted_same_pairs=len(same_pred),manual_same_pairs=len(same_true),pair_count=len(pairs))
    geometry=[]
    for members in partition['clusters']:
        def distance(a,b):return 0 if a==b else 1-similarities[tuple(sorted((a,b)))]
        medoid=min(members,key=lambda a:(sum(distance(a,b) for b in members),a))
        geometry.append(dict(members=members,medoid=medoid,
            max_member_distance=max((distance(a,b) for a in members for b in members),default=0),
            medoid_distances={b:distance(medoid,b) for b in members}))
    return dict(partition=partition,metrics=metrics,geometry=geometry,
                features={key:dict(value) for key,value in features.items()})


def monitor_batch(registry,cluster_id,pages,baseline_features,baseline_metrics,*,batch_id):
    """Apply current active version to new pages; report drift and save an immutable batch."""
    if not pages:raise ValueError('Monitoring batch must contain pages')
    if len({p['id'] for p in pages})!=len(pages):raise ValueError('Duplicate monitoring page ids')
    if not re.fullmatch('[A-Za-z0-9_-]+',batch_id):raise ValueError('Invalid monitoring batch id')
    version=registry.active_version(cluster_id)
    if version is None:raise ValueError('No active rule')
    record=registry.record(cluster_id,version)
    rule={key:record[key] for key in ('version','container_xpath','exclude_xpaths')}
    rows=[]
    baseline_paths={r.get('selected_xpath') for r in baseline_metrics.get('rows',[]) if r.get('selected_xpath')}
    for page in pages:
        source=Path(page['path']).read_bytes()
        import hashlib
        if hashlib.sha256(source).hexdigest()!=page['sha256']:raise ValueError('Monitoring input hash drift')
        result=evaluate(source,rule)
        sim=multiset_jaccard(shell_features(source),Counter(baseline_features))
        rows.append(dict(id=page['id'],sha256=page['sha256'],similarity=sim,
            dom_feature_changed=sim<THRESHOLD,candidate_container_changed=result['match_count']!=1 or bool(baseline_paths and result['selected_xpath'] not in baseline_paths),
            result=result,recovery_actions=[] if result['success'] else ['recluster','reselect_representatives','density_fallback_executed']))
    success=sum(row['result']['success'] for row in rows)/len(rows)
    fallback=sum(bool(row['result']['fallback']) for row in rows)/len(rows)
    path=registry._cluster(cluster_id)/('monitor-'+batch_id+'.json')
    report=dict(cluster_id=cluster_id,rule_version=version,batch_id=batch_id,rows=rows,
        success_rate=success,fallback_rate=fallback,
        success_rate_dropped=success<baseline_metrics['success_rate'],fallback_rate_increased=fallback>baseline_metrics['fallback_rate'])
    prior=[]
    for saved in path.parent.glob('monitor-*.json'):
        envelope=json.loads(saved.read_bytes())
        if digest(envelope['report'])!=envelope['sha256']:raise ValueError('Monitoring history hash mismatch')
        prior.extend(envelope['report']['rows'])
    # Cumulative counters use unique page hashes; replaying a batch cannot inflate coverage.
    unique={r['sha256']:r for r in prior+rows}
    report['cumulative']=dict(unique_pages=len(unique),
        success_rate=sum(r['result']['success'] for r in unique.values())/len(unique),
        fallback_rate=sum(bool(r['result']['fallback']) for r in unique.values())/len(unique))
    with path.open('x',encoding='utf8') as stream:json.dump(dict(report=report,sha256=digest(report)),stream,ensure_ascii=False,indent=2)
    return report
