"""Source-only selectable leaf exclusions; never chooses semantic membership.

Additive catalog prototype. No production Judge protocol or score changes.
"""
from copy import deepcopy
from lxml import html
from .judge_evidence_facts import registry
from .judge_pilot import digest

VERSION='judge-leaf-scope-catalog-4.7.0-offline'
LEAF_TAGS={'p','li','pre','blockquote','dt','dd','time','small'}

def catalog(prompt):
    registry(prompt)
    tree=html.document_fromstring(prompt['source']['html'],parser=html.HTMLParser(no_network=True))
    originals=deepcopy(prompt['article_scope_options']);known={r['xpath'] for r in originals}
    leaves=[]
    for node in tree.iter():
        if not isinstance(node.tag,str) or node.tag not in LEAF_TAGS:continue
        path=tree.getroottree().getpath(node)
        if path in known:continue
        # A selectable region always owns whole registered nodes. A small/time
        # child inside a registered p cannot remove only a substring of that p.
        refs=[n['ref'] for n in prompt['source']['nodes'] if n['xpath']==path or n['xpath'].startswith(path+'/')]
        if not refs:continue
        leaves.append(dict(ref='l:'+str(len(leaves)),xpath=path,tag=node.tag,
            attributes={k:node.get(k) for k in ('id','class','role') if node.get(k) is not None},source_refs=refs))
    if len(leaves)>2000:raise ValueError('Leaf catalog exceeds bound')
    return dict(version=VERSION,source_sha256=digest(prompt['source']),wrapper_regions=originals,leaf_regions=leaves,
        semantic_labels_supplied=False,automatic_exclusions=[],quality_gate_passed=False,reward_eligible=False)

def legal_exclusions(prompt,body_ref):
    value=catalog(prompt);regions=value['wrapper_regions']+value['leaf_regions']
    body=next((r for r in value['wrapper_regions'] if r['ref']==body_ref),None)
    if body is None:raise ValueError('Unknown wrapper body')
    return [r['ref'] for r in regions if r['xpath'].startswith(body['xpath']+'/')]

def retained_refs(prompt,body_ref,excluded):
    if not isinstance(excluded,list) or len(excluded)>8 or len(set(excluded))!=len(excluded):raise ValueError('Invalid exclusions')
    value=catalog(prompt);regions={r['ref']:r for r in value['wrapper_regions']+value['leaf_regions']}
    if any(r not in legal_exclusions(prompt,body_ref) for r in excluded):raise ValueError('Exclusion outside body')
    retained=set(regions[body_ref]['source_refs'])
    for ref in excluded:retained.difference_update(regions[ref]['source_refs'])
    return retained
