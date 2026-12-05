"""Source-only evidence selection by exact registered fragment ID.

The model selects fragments; expansion copies their original bytes as Unicode
text. No inferred citations, normalized quotes or historical response repair.
"""
from copy import deepcopy

from . import judge_source_scope as base
from .judge_pilot import digest
from .judge_response_protocol import decode

VERSION='judge-source-evidence-ids-3.4.0-experimental'
CONSTRAINT=(
    'Return exactly schema_version=2, scope, source_evidence_ids. scope follows '
    'the selection_id protocol. source_evidence_ids is a list of 1..8 distinct '
    'e:N IDs from source_evidence_catalog; do not copy or rewrite quote text. '
    'Each catalog entry names an exact original source node fragment. Select '
    'evidence for the chosen title and retained substantive body as required. '
    'For uncertain scope the list may be empty. IDs are evidence locations, '
    'not article labels or a semantic correctness guarantee. Never output '
    'source_evidence or invent an ID. Existing instructions referring to '
    'source_evidence quotes describe the exact fragments your selected IDs '
    'will expand to; they are not additional response fields.'
)


def constraints():
    return [c.replace('Return exactly schema_version=1, scope, source_evidence.',
                      'Return exactly schema_version=2, scope, source_evidence_ids.')
            for c in base.SOURCE_CONSTRAINTS]+[CONSTRAINT]


def catalog(source):
    rows=[]
    for node in source['nodes']:
        text=node['text']
        if text:
            # A bounded original prefix is enough to identify a location; the
            # full source text remains in source.nodes. Never fold whitespace.
            rows.append(dict(evidence_id='e:'+str(len(rows)),ref=node['ref'],quote=text[:240]))
    return rows


def prepare_source(prompt):
    old=base.prepare_source(prompt)
    old['protocol']['version']=VERSION
    old['protocol']['schema_version']=2
    old['protocol']['constraints']=constraints()
    old['source_evidence_catalog']=catalog(old['source'])
    return old


def project_source(prompt):
    if (set(prompt)!={'protocol','source','article_scope_options','scope_selections','source_evidence_catalog'}
            or prompt['protocol']!=dict(version=VERSION,schema_version=2,
                constraints=constraints())
            or prompt['source_evidence_catalog']!=catalog(prompt['source'])):
        raise ValueError('Source evidence-ID request drift')
    old=deepcopy(prompt);old.pop('source_evidence_catalog')
    old['protocol']=dict(version=base.VERSION,schema_version=1,constraints=deepcopy(base.SOURCE_CONSTRAINTS))
    return old


def validate_source(content,prompt):
    source=project_source(prompt);value,_=decode(content)
    if (set(value)!={'schema_version','scope','source_evidence_ids'}
            or type(value['schema_version']) is not int or value['schema_version']!=2):
        raise ValueError('Evidence-ID source schema2 required; no historical quote repair')
    ids=value['source_evidence_ids']
    entries={r['evidence_id']:r for r in prompt['source_evidence_catalog']}
    if (not isinstance(ids,list) or len(ids)>8 or any(type(x) is not str or x not in entries for x in ids)
            or len(set(ids))!=len(ids)):
        raise ValueError('Invalid source evidence IDs')
    expanded=dict(schema_version=1,scope=deepcopy(value['scope']),
        source_evidence=[dict(ref=entries[x]['ref'],quote=entries[x]['quote']) for x in ids])
    receipt=base.validate_source(expanded,source)
    return dict(version=VERSION,source_request_sha256=digest(prompt),
        source_response_sha256=digest(value),original_response=deepcopy(value),
        expanded_receipt=receipt,scope=deepcopy(receipt['scope']),
        candidate_blind=True,boundary_is_semantic_gold=False,
        quality_gate_passed=False,reward_eligible=False)


def lock_prompt(prompt,receipt):
    checked=validate_source(receipt['original_response'],prepare_source(prompt))
    if checked!=receipt:raise ValueError('Evidence-ID source receipt drift')
    return base.lock_prompt(prompt,checked['expanded_receipt'])


def validate_locked(content,prompt,receipt):
    original=base.project(prompt)
    checked=validate_source(receipt['original_response'],prepare_source(original))
    if checked!=receipt:raise ValueError('Evidence-ID source receipt drift')
    return base.validate_locked(content,prompt,receipt['expanded_receipt'])
