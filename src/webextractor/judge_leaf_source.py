"""Candidate-blind source protocol with selectable leaf regions.

Not yet connected to candidate scoring; old receipts are never migrated.
"""
from copy import deepcopy
from .judge_source_notes import prepare_source as old_source
from .judge_leaf_scope import catalog,legal_exclusions,retained_refs
from .judge_response_protocol import decode
from .judge_pilot import digest

VERSION='judge-leaf-source-4.7.0-offline'
GUIDANCE=('LEAF SOURCE SCOPE schema3: Return exactly schema_version=3, scope, '
    'source_evidence_ids. scope is selection_id, exclude_refs, status, reason. '
    'Use the supplied selection_id with up to eight distinct legal_exclude_refs, '
    'including l: leaf regions when appropriate. Every exclusion removes all '
    'registered source nodes in that region. A leaf is a location, not an '
    'irrelevance label. Inspect meaning before excluding: standalone maintenance '
    'dates and administrative metadata can be outside article text, but dates '
    'and contact information that are the article subject remain substantive. '
    'Do not remove summaries or procedural notes solely for sidebar/aside layout. '
    'A paragraph leaf may contain substantive and ancillary text: exclusion removes '
    'the whole node, never a substring. If no legal semantic boundary is available, '
    'return uncertain. Evidence IDs e:N expand to exact source fragments; cite '
    'the chosen title and a retained substantive node. No candidate or gold is supplied. '
    'This schema3 and the expanded legal_exclude_refs replace earlier source '
    'schema2 output instructions; all exact evidence and source-only constraints remain.')

def prepare_source(prompt):
    value=old_source(prompt);leaves=catalog(prompt)['leaf_regions']
    value['article_scope_options']+=deepcopy(leaves)
    for selection in value['scope_selections']:
        title=selection['title_ref']
        selection['legal_exclude_refs']=[ref for ref in legal_exclusions(prompt,selection['body_ref'])
            if not any(row['ref']==ref and title is not None and title in row['source_refs'] for row in value['article_scope_options'])]
    value['protocol']['version']=VERSION;value['protocol']['schema_version']=3
    value['protocol']['constraints'].append(GUIDANCE)
    return value

def validate_source(content,source_prompt,original):
    if source_prompt!=prepare_source(original):raise ValueError('Source-only leaf prompt drift')
    value,_=decode(content)
    if set(value)!={'schema_version','scope','source_evidence_ids'} or type(value['schema_version']) is not int or value['schema_version']!=3:raise ValueError('Leaf schema3 required; no old receipt migration')
    scope=value['scope']
    if not isinstance(scope,dict) or set(scope)!={'selection_id','exclude_refs','status','reason'}:raise ValueError('Invalid leaf scope')
    if scope['status'] not in ('resolved','uncertain') or type(scope['reason']) is not str or not 0<len(scope['reason'].strip())<=600:raise ValueError('Invalid scope status/reason')
    ids=value['source_evidence_ids'];entries={e['evidence_id']:e for e in source_prompt['source_evidence_catalog']}
    if not isinstance(ids,list) or len(ids)>8 or any(type(key) is not str or key not in entries for key in ids) or len(set(ids))!=len(ids):raise ValueError('Invalid source evidence IDs')
    excluded=scope['exclude_refs']
    if not isinstance(excluded,list) or len(excluded)>8 or any(type(ref) is not str for ref in excluded) or len(set(excluded))!=len(excluded):raise ValueError('Invalid leaf exclusions')
    selection=next((s for s in source_prompt['scope_selections'] if s['selection_id']==scope['selection_id']),None)
    if selection is None:
        if scope['selection_id'] is not None or scope['status']!='uncertain' or excluded:raise ValueError('Unknown leaf selection')
        retained=set();title=None;body=None
    else:
        if any(ref not in selection['legal_exclude_refs'] for ref in excluded):raise ValueError('Leaf exclusion not legal for selected pair')
        body=selection['body_ref'];title=selection['title_ref'];retained=retained_refs(original,body,excluded)
    evidence=[dict(ref=entries[key]['ref'],quote=entries[key]['quote']) for key in ids]
    cited={e['ref'] for e in evidence};nodes={n['ref']:n for n in source_prompt['source']['nodes']}
    if scope['status']=='resolved':
        if body is None or not ids or title is not None and title not in cited:raise ValueError('Resolved leaf scope requires title/source evidence')
        if not any(ref in retained and ref!=title and nodes[ref]['tag'] in ('p','li','pre','dt','dd','blockquote') for ref in cited):raise ValueError('Resolved leaf scope requires retained substantive evidence')
    return dict(version=VERSION,source_request_sha256=digest(source_prompt),original_response=deepcopy(value),
        scope=deepcopy(scope),expanded_scope=dict(body_ref=body,title_ref=title,exclude_refs=deepcopy(excluded),status=scope['status'],reason=scope['reason']),
        retained_source_refs=sorted(retained),source_evidence=evidence,candidate_blind=True,
        semantic_membership_verified=False,quality_gate_passed=False,reward_eligible=False,candidate_scoring_connected=False)
