"""Eight explicit evidence slots, preserving all source/candidate distributions."""
from copy import deepcopy
from . import judge_leaf_candidate as base
from . import judge_leaf_source_clean as source
from .judge_response_protocol import decode
from .judge_pilot import digest

VERSION='judge-leaf-slots-4.8.0-experimental'
GUIDANCE=('Return schema_version=11. Each dimension has score,status,severity,reason '
    'and evidence_slots ONLY. evidence_slots has EXACTLY8 values, each js:N, jp:N '
    'or null. Fill unused slots with null; do not add a ninth slot or channel lists. '
    'Choose the smallest sufficient evidence set, usually one source and one '
    'candidate. At most8 IDs total, any source/candidate distribution. Scored or '
    'partial needs a source ID and a candidate ID when candidate text exists. '
    'Unscored/not_applicable uses eight nulls. Evidence slots express locations '
    'you selected, not quality labels. Do not change source scope, add IDs or '
    'give full credit merely because evidence schema is legal.')

def checked_source(original,receipt):
    if source.validate_source(receipt['original_response'],source.prepare_source(original),original)!=receipt:raise ValueError('Clean receipt drift')
    return receipt['base_receipt']

def lock_prompt(original,receipt):
    value=base.lock_prompt(original,checked_source(original,receipt))
    value['source_receipt_sha256']=digest(receipt)
    value['protocol']['version']=VERSION
    guide=base.GUIDANCE.replace('schema_version=10','schema_version=11').replace('source_evidence_ids, candidate_evidence_ids','evidence_slots').replace('and both lists empty','and eight null slots')
    value['protocol']['constraints'][0]=guide+' '+GUIDANCE
    value['protocol']['output']['schema_version']=11
    for dimension in value['protocol']['output']['assessment']['dimensions'].values():
        dimension.pop('source_evidence_ids');dimension.pop('candidate_evidence_ids')
        dimension['evidence_slots']=['js:N','jp:N',None,None,None,None,None,None]
    return value

def validate_locked(content,prompt,receipt,original):
    if prompt!=lock_prompt(original,receipt):raise ValueError('Slots prompt drift')
    value,_=decode(content)
    if type(value.get('schema_version')) is not int or value['schema_version']!=11:raise ValueError('Slots schema11 required')
    converted=deepcopy(value);converted['schema_version']=10
    for dimension in converted['assessment']['dimensions'].values():
        if set(dimension)!={'score','status','severity','reason','evidence_slots'}:raise ValueError('Eight slots required')
        slots=dimension.pop('evidence_slots')
        if not isinstance(slots,list) or len(slots)!=8 or any(key is not None and (type(key) is not str or not key.startswith(('js:','jp:'))) for key in slots):raise ValueError('Invalid evidence slots')
        ids=[key for key in slots if key is not None]
        if len(ids)!=len(set(ids)):raise ValueError('Duplicate evidence slots')
        dimension['source_evidence_ids']=[key for key in ids if key.startswith('js:')]
        dimension['candidate_evidence_ids']=[key for key in ids if key.startswith('jp:')]
    prior=checked_source(original,receipt)
    checked=base.validate_locked(converted,base.lock_prompt(original,prior),prior,original)
    checked.update(version=VERSION,slot_response=deepcopy(value),source_receipt_sha256=digest(receipt),exact_slot_projection=True)
    return checked
