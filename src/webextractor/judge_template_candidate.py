"""Leaf-boundary candidate assessment with original strict evidence/guards."""
from copy import deepcopy
from .judge_linear_source import prepare_source,validate_source
from .judge_leaf_scope import catalog as scope_catalog
from .judge_catalog_total import catalog as evidence_catalog
from .judge_compact_catalog import pack,unpack
from .judge_evidence_facts import assess,registry
from .judge_attributed_receipt import expected_receipt
from .judge_guard_attribution import inspect as guard
from .judge_consistency import inspect_assessment
from .judge_dimension_anchors import ANCHORS
from .judge_field_evidence import GUIDANCE as FIELD_GUIDANCE
from .judge_unified_protocol import protocol as rubric_protocol
from .judge_response_protocol import decode
from .judge_pilot import digest

VERSION='judge-template-candidate-4.12.0-experimental'
from .judge_rating_variants import GUIDANCE

def checked_source(original,receipt):
    checked=validate_source(receipt['original_response'],prepare_source(original),original)
    if checked!=receipt:raise ValueError('Leaf source receipt drift')
    return checked

def lock_prompt(original,receipt):
    checked=checked_source(original,receipt);registry(original)
    selected=set(checked['retained_source_refs']);regions=scope_catalog(original)
    all_regions=regions['wrapper_regions']+regions['leaf_regions']
    evidence=evidence_catalog(original)
    for row in evidence:
        row['evidence_id']=('js:' if row['ref'].startswith('s:') else 'jp:')+row['evidence_id'].split(':')[1]
    catalog=pack([dict(evidence_id=e['evidence_id'],ref=e['ref'],offset=e['offset'],length=len(e['quote'])) for e in evidence])
    policy=rubric_protocol()
    policy.update(version=VERSION,output=dict(schema_version=13,candidate_receipt=expected_receipt(original),scope=deepcopy(checked['scope']),
        assessment=dict(schema_version=1,dimensions={name:dict(rating=dict(kind='scored',value='integer0..4',severity='none|minor|major|critical'),reason='brief evidence-based explanation',evidence_slots=['js:N','jp:N',None,None,None,None,None,None]) for name in policy['dimensions']})))
    policy['constraints']=[GUIDANCE.replace('schema_version12','schema_version13'),*ANCHORS,FIELD_GUIDANCE]
    policy['constraints'].append('FIELD TEMPLATE: Every one of the five dimensions MUST contain exactly these three keys in this order: rating, reason, evidence_slots. reason is a nonempty string for every rating kind, including unscored and not_applicable. evidence_slots is ALWAYS exactly [null,null,null,null,null,null,null,null] for unscored/not_applicable. For scored/partial fill unused positions with null. Copy this shape; never omit fields.')
    policy['dimension_variants']=[dict(rating=dict(kind=kind,value=3,severity='minor'),reason='Example explanation grounded in registered evidence.',evidence_slots=['js:N','jp:N',None,None,None,None,None,None]) for kind in ('scored','partial')]+[dict(rating=dict(kind=kind),reason='Explain the insufficient evidence or lack of applicable requirements.',evidence_slots=[None]*8) for kind in ('unscored','not_applicable')]
    return dict(protocol=policy,source=deepcopy(original['source']),candidate=deepcopy(original['candidate']),
        evidence_facts=deepcopy(original['evidence_facts']),article_scope_options=all_regions,
        source_membership_ledger=deepcopy(checked['membership_rows']),locked_source_scope=deepcopy(checked['scope']),source_receipt_sha256=digest(receipt),
        locked_scope_inventory=dict(retained_source_refs=sorted(selected),excluded_source_refs=sorted({s for r in all_regions if r['ref'] in checked['scope']['exclude_refs'] for s in r['source_refs']}),scoring_authority=False),
        evidence_catalog=catalog)

def validate_locked(content,prompt,receipt,original):
    if prompt!=lock_prompt(original,receipt):raise ValueError('Leaf candidate prompt drift')
    value,_=decode(content)
    if set(value)!={'schema_version','candidate_receipt','scope','assessment'} or type(value['schema_version']) is not int or value['schema_version']!=13:raise ValueError('Linear schema13 required; no historical migration')
    if value['scope']!=receipt['scope']:raise ValueError('Frozen leaf scope changed')
    expected=expected_receipt(original);got=value['candidate_receipt']
    if not isinstance(got,dict) or set(got)!=set(expected) or any(type(got[k]) is not type(v) or got[k]!=v for k,v in expected.items()):raise ValueError('Candidate factual receipt mismatch')
    entries={e['evidence_id']:e for e in unpack(prompt['evidence_catalog'])};refs=registry(original)
    expanded=deepcopy(value['assessment'])
    if not isinstance(expanded,dict) or set(expanded)!={'schema_version','dimensions'} or not isinstance(expanded['dimensions'],dict):raise ValueError('Invalid assessment')
    for d in expanded['dimensions'].values():
        if not isinstance(d,dict) or set(d)!={'rating','reason','evidence_slots'}:raise ValueError('Discriminated rating required')
        if not isinstance(d['reason'],str) or not d['reason'].strip():raise ValueError('Dimension reason required')
        rating=d.pop('rating')
        if not isinstance(rating,dict):raise ValueError('Invalid rating')
        kind=rating.get('kind')
        if kind in ('unscored','not_applicable'):
            if set(rating)!={'kind'}:raise ValueError('Non-scoring variant cannot carry score')
            d.update(status=kind,score=None,severity='unknown' if kind=='unscored' else 'none')
        elif kind in ('scored','partial'):
            if set(rating)!={'kind','value','severity'}:raise ValueError('Scoring variant needs all fields')
            d.update(status=kind,score=rating['value'],severity=rating['severity'])
        else:raise ValueError('Unknown rating kind')
        slots=d.pop('evidence_slots')
        if not isinstance(slots,list) or len(slots)!=8 or any(i is not None and (type(i) is not str or not i.startswith(('js:','jp:'))) for i in slots):raise ValueError('Invalid evidence slots')
        ids=[i for i in slots if i is not None]
        if len(ids)!=len(set(ids)):raise ValueError('Duplicate evidence slots')
        d['source_evidence_ids']=[i for i in ids if i.startswith('js:')]
        d['candidate_evidence_ids']=[i for i in ids if i.startswith('jp:')]
        evidence=[];total=0
        for channel,prefix,refprefix in (('source','js:','s:'),('candidate','jp:','p:')):
            ids=d.pop(channel+'_evidence_ids')
            if not isinstance(ids,list) or any(type(key) is not str or key not in entries or not key.startswith(prefix) for key in ids) or len(set(ids))!=len(ids):raise ValueError('Invalid evidence channel IDs')
            total+=len(ids)
            if d['status'] in ('scored','partial') and not ids and (channel=='source' or not (expected['body_text_empty'] and expected['title_empty'])):raise ValueError('Required evidence channel empty')
            if d['status'] in ('unscored','not_applicable') and ids:raise ValueError('Unscored evidence must be empty')
            for key in ids:
                e=entries[key]
                if not e['ref'].startswith(refprefix):raise ValueError('Catalog channel mismatch')
                evidence.append(dict(ref=e['ref'],quote=refs[e['ref']][e['offset']:e['offset']+e['length']]))
        if total>8:raise ValueError('Evidence total exceeds eight')
        d['evidence']=evidence
    assessment=assess(expanded,original)['assessment']
    if expected['body_text_empty'] and any(assessment['dimensions'][name]['status']!='unscored' for name in ('structure','format')):raise ValueError('Empty body requires unscored structure and format')
    selected=receipt['retained_source_refs'];scope=receipt['expanded_scope'];findings=[]
    if scope['body_ref'] is None or scope['status']=='uncertain':findings.append(dict(code='article_scope_unresolved',dimension=None,locations=[]))
    if scope['title_ref'] is None and assessment['dimensions']['title']['status'] in ('scored','partial'):findings.append(dict(code='scored_title_without_selected_source_heading',dimension='title',locations=[]))
    if assessment['dimensions']['completeness']['score']==4:
        missing=[n['ref'] for n in original['source']['nodes'] if n['ref'] in selected and n['ref']!=scope['title_ref'] and n['tag'] in ('p','li','pre','dt','dd') and n['ref'] in original['evidence_facts']['facts']['source_refs_without_exact_block_match']]
        if missing:findings.append(dict(code='selected_scope_nodes_without_exact_output_match',dimension='completeness',locations=missing))
    result=dict(version=VERSION,original_response=dict(scope=scope),assessment=assessment,scope_selected_source_refs=selected)
    consistency=guard(original,result)
    if consistency['findings']:raise ValueError('Candidate factual or scope consistency conflict')
    severe=any(d['severity'] in ('major','critical') for d in assessment['dimensions'].values())
    result.update(original_response=deepcopy(value),expanded_assessment=expanded,status='fail' if severe else 'uncertain',
        scope_findings=findings,candidate_guard=consistency,consistency=inspect_assessment(original,assessment),
        evidence_channels_verified=True,evidence_locations_valid=True,scores_not_programmatically_reclassified=True,
        source_receipt_sha256=digest(receipt),source_scope_fixed_before_candidate=True,
        quality_gate_passed=False,reward_eligible=False,human_case_review_required=False,model_calls=0)
    return result
