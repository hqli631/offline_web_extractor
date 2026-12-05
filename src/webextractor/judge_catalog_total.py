"""Model-selected bounded evidence IDs, exactly expanded before strict checks.

Full source/candidate remain visible. Catalog entries are locations, not labels.
No scores, reasons, or missing/invalid IDs are inferred or repaired.
"""
from copy import deepcopy
from . import judge_notes_fields as base
from .judge_evidence_facts import registry
from .judge_response_protocol import decode
from .judge_pilot import digest

VERSION='judge-catalog-total-eight-4.5.0-experimental'
GUIDANCE=(
    'EVIDENCE ID RESPONSE PROTOCOL OVERRIDE: Return top-level schema_version=8 '
    'with unchanged candidate_receipt and locked scope. Each assessment dimension '
    'contains score, status, severity, reason, source_evidence_ids and '
    'candidate_evidence_ids ONLY. Both evidence fields are lists of IDs from '
    'candidate_judge_evidence_catalog. Do NOT output source_evidence, '
    'candidate_evidence, ref, quote or literal quoted text in evidence fields. '
    'Earlier instructions about exact quotes and typed values describe the '
    'catalog entries your selected IDs expand to, not additional output fields. '
    'Prefer 1 or 2 representative IDs per channel; this is a brevity suggestion, '
    'NOT a per-channel hard limit. The HARD LIMIT is at most 8 IDs in TOTAL '
    'across both evidence channels of EACH dimension. Scored/partial dimensions '
    'still require the evidence channels under the existing rules; '
    'unscored/not_applicable require both lists empty. Source IDs must name s: '
    'entries and candidate IDs p: entries. Read full source and candidate meaning '
    'before selecting representative evidence. An entry is a literal original '
    'fragment at its recorded offset, never a label or a score. Entries cover '
    'overlapping contiguous windows of original text; structured fields use '
    'their entire JSON literal. No s:html entry is provided; use registered '
    'source nodes or fields. If available evidence is insufficient, abstain; '
    'never invent IDs. Existing scoring, scope and severity rules still apply. '
    'This schema8 and evidence-ID output template supersede earlier literal '
    'schema6/evidence output examples. Scores and reasons remain your judgment.'
)

def catalog(prompt):
    refs=registry(prompt)
    fields={e['ref'] for e in prompt['evidence_facts']['evidence_entries']}
    entries=[]
    for ref,text in refs.items():
        if ref=='s:html' or not text.strip():continue
        if ref in fields:
            spans=[(0,text)] if len(text)<=400 else []
        else:
            spans=[(i,text[i:i+240]) for i in range(0,len(text),200)]
        for offset,quote in spans:
            if quote.strip():entries.append(dict(evidence_id='j:'+str(len(entries)),ref=ref,offset=offset,quote=quote))
    return entries

def lock_prompt(prompt,receipt):
    value=base.lock_prompt(prompt,receipt)
    value['protocol']['version']=VERSION
    value['protocol']['constraints'].append(GUIDANCE)
    value['protocol']['output']['schema_version']=8
    for d in value['protocol']['output']['assessment']['dimensions'].values():
        d.pop('source_evidence');d.pop('candidate_evidence')
        d['source_evidence_ids']=['j:N'];d['candidate_evidence_ids']=['j:N']
    value['candidate_judge_evidence_catalog']=catalog(value)
    return value

def project(prompt):
    value=deepcopy(prompt)
    if value['protocol']['version']!=VERSION or value['protocol']['constraints'].count(GUIDANCE)!=1:
        raise ValueError('Catalog protocol drift')
    if value['candidate_judge_evidence_catalog']!=catalog(value):raise ValueError('Evidence catalog drift')
    value.pop('candidate_judge_evidence_catalog')
    value['protocol']['version']=base.VERSION
    value['protocol']['constraints'].remove(GUIDANCE)
    if value['protocol']['output']['schema_version']!=8:raise ValueError('Catalog schema drift')
    value['protocol']['output']['schema_version']=6
    for d in value['protocol']['output']['assessment']['dimensions'].values():
        if d.pop('source_evidence_ids')!=['j:N'] or d.pop('candidate_evidence_ids')!=['j:N']:raise ValueError('Catalog template drift')
        d['source_evidence']=[dict(quote='exact registered source quote',ref='s:N or typed s: field ref or s:html')]
        d['candidate_evidence']=[dict(quote='exact registered candidate quote',ref='p:N or p:title or typed p: field ref')]
    return value

def expand(content,prompt):
    value,decoding=decode(content)
    if set(value)!={'schema_version','candidate_receipt','scope','assessment'} or type(value['schema_version']) is not int or value['schema_version']!=8:
        raise ValueError('Catalog schema8 required; no historical migration')
    expanded=deepcopy(value);expanded['schema_version']=6
    if set(value['assessment'])!={'schema_version','dimensions'}:raise ValueError('Assessment fields drift')
    entries={e['evidence_id']:e for e in prompt['candidate_judge_evidence_catalog']}
    for d in expanded['assessment']['dimensions'].values():
        if set(d)!={'score','status','severity','reason','source_evidence_ids','candidate_evidence_ids'}:
            raise ValueError('Catalog dimension fields required')
        if not isinstance(d['source_evidence_ids'],list) or not isinstance(d['candidate_evidence_ids'],list) or len(d['source_evidence_ids'])+len(d['candidate_evidence_ids'])>8:raise ValueError('Evidence total exceeds eight')
        for channel,prefix in (('source','s:'),('candidate','p:')):
            ids=d.pop(channel+'_evidence_ids')
            if not isinstance(ids,list) or len(ids)>8 or any(type(i) is not str or i not in entries for i in ids) or len(set(ids))!=len(ids):raise ValueError('Invalid evidence IDs')
            if any(not entries[i]['ref'].startswith(prefix) for i in ids):raise ValueError('Evidence channel mismatch')
            d[channel+'_evidence']=[dict(ref=entries[i]['ref'],quote=entries[i]['quote']) for i in ids]
    return value,expanded,decoding

def validate_locked(content,prompt,receipt):
    projected=project(prompt)
    original,expanded,decoding=expand(content,prompt)
    checked=base.validate_locked(expanded,projected,receipt)
    checked.update(version=VERSION,catalog_response=deepcopy(original),
        catalog_sha256=digest(prompt['candidate_judge_evidence_catalog']),catalog_decoding=decoding,
        evidence_expansion_is_exact_catalog_lookup=True,scores_not_programmatically_reclassified=True)
    return checked
