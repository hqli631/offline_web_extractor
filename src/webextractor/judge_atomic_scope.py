"""Atomic body/title selection; same score and exact-evidence semantics as v2.7.

Only model-selected catalog IDs are expanded. No nearest-ID repair, boundary
inference, score changes or migration of historical responses is permitted.
"""
from copy import deepcopy
import json

from . import judge_dimension_anchors as base
from .judge_pilot import digest
from .judge_response_protocol import decode

VERSION = 'judge-atomic-scope-3.0.0-experimental'
CONSTRAINT = (
    'ATOMIC SCOPE: Return schema_version=6. scope contains exactly selection_id, '
    'exclude_refs, status, reason, never body_ref or title_ref. Choose one selection_id '
    'from scope_selections. Each ID binds BOTH body_ref and title_ref; do not invent '
    'a combination or choose a title from another entry. Exclusions must be a subset '
    'of the selected entry legal_exclude_refs. Select a meaningful article boundary; '
    'catalog entries describe structural legality, NOT article quality. If the desired '
    'title is not paired with a narrow body, inspect a wider catalog body with relevant '
    'exclusions; never claim an unsupported title relation. If unresolved, selection_id '
    'must be null, exclude_refs=[], status=uncertain. Source headings need not be copied '
    'into body blocks when already present in candidate.title. All existing score, '
    'severity and exact evidence requirements remain in effect. Before returning, '
    'check the selected ID and every exclusion against the SAME entry. Do not emit '
    'the expanded scope; the executor expands exactly your selected entry.'
)
REPLACEMENTS = {
    'Return exactly schema_version=5, candidate_receipt, scope, assessment.':
    'Return exactly schema_version=6, candidate_receipt, scope, assessment.',
    'scope has exactly body_ref, exclude_refs, title_ref, status, reason. Select body_ref from article_scope_options; '
    'exclude_refs are up to 8 distinct strict descendant region refs. If unresolved use body_ref=null, '
    'exclude_refs=[], title_ref=null, status=uncertain. DOM locations are not trusted article labels.':
    'scope has exactly selection_id, exclude_refs, status, reason. Select one scope_selections ID; '
    'body_ref/title_ref in catalogs are observations only. Exclusions are up to 8 distinct refs allowed '
    'by the chosen ID. Unresolved uses selection_id=null, exclude_refs=[], status=uncertain.',
    'SCOPE SELECTION: first choose one body_ref, then use ONLY its scope_menus entry.':
    'SCOPE SELECTION: choose one selection_id; its body_ref identifies the ONLY scope_menus entry to consult.',
}


def transform_constraints(constraints, *, reverse=False):
    pairs = [(v,k) for k,v in REPLACEMENTS.items()] if reverse else list(REPLACEMENTS.items())
    result = []
    for text in constraints:
        for old,new in pairs:
            text = text.replace(old,new)
        result.append(text)
    return result


def selections(prompt):
    rows = []
    regions = {r['ref']:r for r in prompt['article_scope_options']}
    for menu in prompt['scope_menus']:
        for title in [None, *menu['legal_title_refs']]:
            forbidden = {ref for ref in menu['legal_exclude_refs']
                         if title is not None and title in regions[ref]['source_refs']}
            rows.append(dict(selection_id='q:' + str(len(rows)), body_ref=menu['body_ref'],
                title_ref=title, legal_exclude_refs=[ref for ref in menu['legal_exclude_refs']
                                                    if ref not in forbidden]))
    return rows


def project(prompt):
    old = deepcopy(prompt)
    old.pop('scope_selections', None)
    old['protocol']['version'] = base.VERSION
    old['protocol']['constraints'] = transform_constraints(
        [c for c in old['protocol']['constraints'] if c != CONSTRAINT], reverse=True)
    old['protocol']['output']['schema_version'] = 5
    old['protocol']['output']['scope'] = dict(body_ref='d:N|null', exclude_refs=['d:N'],
        title_ref='s:N|null', status='resolved|uncertain', reason='brief source-based boundary reason')
    return old


def upgrade(prompt, *, max_prompt_chars=500000, max_prompt_bytes=2097152):
    base.validate_prompt(prompt)
    new = deepcopy(prompt)
    new['scope_selections'] = selections(prompt)
    new['protocol']['version'] = VERSION
    new['protocol']['output']['schema_version'] = 6
    new['protocol']['output']['scope'] = dict(selection_id='q:N|null', exclude_refs=['d:N'],
        status='resolved|uncertain', reason='brief source-based boundary reason')
    new['protocol']['constraints'] = transform_constraints(new['protocol']['constraints'])
    new['protocol']['constraints'].append(CONSTRAINT)
    raw = json.dumps(new, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()
    receipt = dict(version=VERSION, prompt_sha256=digest(new), prompt_chars=len(raw.decode()),
        prompt_bytes=len(raw), model_calls=0, quality_gate_passed=False, reward_eligible=False)
    if receipt['prompt_chars'] > max_prompt_chars or len(raw) > max_prompt_bytes:
        return None, dict(receipt, status='blocked', reason='atomic_scope_prompt_limit')
    validate_prompt(new)
    return new, dict(receipt, status='prepared_offline')


def validate_prompt(prompt):
    if prompt['protocol']['version'] != VERSION or prompt['protocol']['output']['schema_version'] != 6:
        raise ValueError('Atomic scope protocol required')
    if prompt['protocol']['constraints'].count(CONSTRAINT) != 1:
        raise ValueError('Atomic scope instruction drift')
    expected_scope = dict(selection_id='q:N|null', exclude_refs=['d:N'],
        status='resolved|uncertain', reason='brief source-based boundary reason')
    if prompt['protocol']['output']['scope'] != expected_scope:
        raise ValueError('Atomic scope output template drift')
    old = project(prompt)
    base.validate_prompt(old)
    if prompt.get('scope_selections') != selections(old):
        raise ValueError('Atomic scope catalog drift')


def expand(scope, prompt):
    if not isinstance(scope, dict) or set(scope) != {'selection_id','exclude_refs','status','reason'}:
        raise ValueError('Atomic scope fields required')
    key = scope['selection_id']; excluded = scope['exclude_refs']
    if (not isinstance(excluded, list) or any(type(x) is not str for x in excluded)
            or len(excluded) > 8 or len(set(excluded)) != len(excluded)):
        raise ValueError('Invalid atomic exclusions')
    if key is None:
        if excluded or scope['status'] != 'uncertain':
            raise ValueError('Unresolved atomic scope must abstain')
        body = title = None
    else:
        if type(key) is not str:
            raise ValueError('Unknown atomic selection')
        entry = next((r for r in prompt['scope_selections'] if r['selection_id'] == key), None)
        if entry is None:
            raise ValueError('Unknown atomic selection')
        if any(x not in entry['legal_exclude_refs'] for x in excluded):
            raise ValueError('Atomic exclusion not allowed for selected pair')
        body, title = entry['body_ref'], entry['title_ref']
    return dict(body_ref=body, title_ref=title, exclude_refs=deepcopy(excluded),
                status=scope['status'], reason=scope['reason'])


def validate(content, prompt):
    validate_prompt(prompt)
    value, _ = decode(content)
    if (set(value) != {'schema_version','candidate_receipt','scope','assessment'}
            or type(value['schema_version']) is not int or value['schema_version'] != 6):
        raise ValueError('Atomic schema_version=6 required; no historical response migration')
    converted = deepcopy(value)
    converted['schema_version'] = 5
    converted['scope'] = expand(value['scope'], prompt)
    checked = base.validate(converted, project(prompt))
    checked.update(version=VERSION, original_response=deepcopy(value),
        scope_expansion_is_exact_selected_catalog_entry=True, scores_not_programmatically_reclassified=True)
    return checked
