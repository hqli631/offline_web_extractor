"""Typed field/text distinction guidance; no response rewriting or score inference."""
from copy import deepcopy
from . import judge_scope_inventory as base
from .judge_concise_locked import project as project_concise
from .judge_source_scope import project as project_source_candidate

VERSION='judge-field-evidence-3.9.0-experimental'
GUIDANCE=(
    'TEXT AND FIELD EVIDENCE: candidate block text and structured fields are '
    'separate observations. A footnote_label, ordinal, depth, heading_level, '
    'list_type or kind value does not replace characters in block text. For a '
    'field defect cite its registered evidence_facts.evidence_entries ref and '
    'the ENTIRE JSON-encoded text value from that entry, including JSON string '
    'quotes when present. Under a plain p:N or s:N ref quote only literal '
    'characters actually in that text; never synthesize a changed field into '
    'a text quote. Inspect both text and field if they disagree. An isolated '
    'footnote label typo with unchanged body, order and associations otherwise '
    'preserved is structure 3/minor under the existing rubric. Reserve '
    'structure 0..2/major for substantial association, order, hierarchy or '
    'list numbering damage; a different note number alone does not establish '
    'that substantial damage. Cite exact source marker text and candidate '
    'field evidence supporting the classification. Do not invent references, '
    'rewrite quotes, change locked_source_scope, or infer scores from facts '
    'without evaluating the supplied source meaning.'
)


def lock_prompt(prompt,receipt):
    value=base.lock_prompt(prompt,receipt)
    value['protocol']['version']=VERSION
    value['protocol']['constraints'].append(GUIDANCE)
    return value


def project(prompt):
    value=deepcopy(prompt)
    if value['protocol']['version']!=VERSION or value['protocol']['constraints'].count(GUIDANCE)!=1:
        raise ValueError('Field evidence prompt drift')
    value['protocol']['version']=base.VERSION
    value['protocol']['constraints'].remove(GUIDANCE)
    return value


def validate_locked(content,prompt,receipt):
    value=project(prompt)
    original=project_source_candidate(project_concise(base.project(value)))
    if prompt!=lock_prompt(original,receipt):raise ValueError('Field evidence request drift')
    checked=base.validate_locked(content,value,receipt)
    checked.update(version=VERSION,field_guidance_only=True,scores_not_programmatically_reclassified=True)
    return checked
