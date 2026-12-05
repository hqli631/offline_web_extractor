"""Explicit source/candidate citation channels; no citation inference or repair."""
from copy import deepcopy
import hashlib
import json

from . import judge_attributed_receipt as base
from .judge_response_protocol import decode

VERSION='judge-attributed-evidence-2.6.0-experimental'


def prepare(prompt, *, max_prompt_chars=500000, max_prompt_bytes=2097152):
    new,audit=base.prepare(prompt,max_prompt_chars=max_prompt_chars,max_prompt_bytes=max_prompt_bytes)
    if new is None:return None,audit
    policy=new['protocol'];policy['version']=VERSION;policy['output']['schema_version']=5
    for d in policy['output']['assessment']['dimensions'].values():
        d.pop('evidence')
        d['source_evidence']=[dict(ref='s:N or typed s: field ref or s:html',quote='exact registered source quote')]
        d['candidate_evidence']=[dict(ref='p:N or p:title or typed p: field ref',quote='exact registered candidate quote')]
    constraints=[]
    for c in policy['constraints']:
        c=c.replace('schema_version=4, candidate_receipt','schema_version=5, candidate_receipt')
        c=c.replace('reason, evidence.', 'reason, source_evidence, candidate_evidence.')
        c=c.replace('No basis object or duplicate evidence lists.', 'No basis object or combined evidence field.')
        c=c.replace('evidence=[]', 'source_evidence=[], candidate_evidence=[]')
        c=c.replace('with empty evidence.', 'with both evidence channels empty.')
        c=c.replace('1..8 citations, including at least one s: source reference.',
            '1..8 total citations across source_evidence and candidate_evidence; source_evidence must be nonempty.')
        constraints.append(c)
    constraints.append(
        'EVIDENCE CHANNELS: Each dimension has exactly score, status, severity, reason, source_evidence, '
        'candidate_evidence. NEVER output a combined evidence key. source_evidence contains only s: refs; '
        'candidate_evidence contains only p: refs. Every scored/partial dimension MUST have at least one '
        'source_evidence citation, including cleanliness. For emitted navigation or feedback, cite source '
        'text in source_evidence AND emitted text in candidate_evidence. If ANY candidate title or body text '
        'exists, every scored/partial dimension also requires at least one candidate_evidence citation. '
        'When candidate title and body are both empty, candidate_evidence may be []; source evidence still '
        'required. Total citations across the two channels are at most 8. Both channels are [] for unscored '
        'dimensions. Format may be not_applicable when no relevant formatting exists. '
        'Do not invent evidence; use unscored when sufficient source evidence is unavailable.')
    policy['constraints']=constraints
    raw=json.dumps(new,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()
    audit=dict(version=VERSION,status='prepared_offline',prompt_chars=len(raw.decode()),prompt_bytes=len(raw),
               prompt_sha256=hashlib.sha256(raw).hexdigest(),model_calls=0,quality_gate_passed=False,reward_eligible=False)
    if audit['prompt_chars']>max_prompt_chars or len(raw)>max_prompt_bytes:
        return None,dict(audit,status='blocked',reason='split_evidence_prompt_limit')
    return new,audit


def validate_prompt(prompt):
    projected=deepcopy(prompt)
    projected['protocol']['version']=base.VERSION
    projected['protocol']['output']['schema_version']=4
    base.validate_prompt(projected)
    if prompt['protocol']['version']!=VERSION or prompt['protocol']['output']['schema_version']!=5:
        raise ValueError('Split evidence protocol required')
    for dimension in prompt['protocol']['output']['assessment']['dimensions'].values():
        if 'evidence' in dimension or not {'source_evidence','candidate_evidence'}<=set(dimension):
            raise ValueError('Split evidence template drift')


def validate(content,prompt):
    validate_prompt(prompt)
    value,decoding=decode(content)
    if (set(value)!={'schema_version','candidate_receipt','scope','assessment'}
            or type(value['schema_version']) is not int or value['schema_version']!=5):
        raise ValueError('Split evidence schema_version=5 required')
    combined=deepcopy(value);combined['schema_version']=4
    dimensions=combined.get('assessment',{}).get('dimensions',{})
    if not isinstance(dimensions,dict):raise ValueError('Invalid dimensions')
    emitted=not all((prompt['evidence_facts']['facts']['body_text_empty'],
                     prompt['evidence_facts']['facts']['title_field_empty']))
    for d in dimensions.values():
        if not isinstance(d,dict) or set(d)!={'score','status','severity','reason','source_evidence','candidate_evidence'}:
            raise ValueError('Explicit evidence channel fields required')
        source=d.pop('source_evidence');candidate=d.pop('candidate_evidence')
        for entries,prefix in ((source,'s:'),(candidate,'p:')):
            if (not isinstance(entries,list) or any(not isinstance(e,dict) or set(e)!={'ref','quote'}
                    or not isinstance(e['ref'],str) or not e['ref'].startswith(prefix) for e in entries)):
                raise ValueError('Wrong evidence channel')
        if d['status'] in ('scored','partial') and (not source or emitted and not candidate):
            raise ValueError('Required evidence channel empty')
        if d['status']=='unscored' and (source or candidate):
            raise ValueError('Unscored evidence must be empty')
        d['evidence']=source+candidate
    projected=deepcopy(prompt);projected['protocol']['version']=base.VERSION
    projected['protocol']['output']['schema_version']=4
    checked=base.validate(combined,projected)
    checked.update(version=VERSION,original_response=deepcopy(value),decoding=decoding,
        evidence_channels_verified=True,channel_projection='Concatenates model-supplied citations only; no additions')
    return checked


def evaluate(content,prompt):
    try:return validate(content,prompt)
    except (ValueError,KeyError,TypeError):
        return dict(version=VERSION,status='error',assessment=None,quality_gate_passed=False,reward_eligible=False,model_calls=0)
