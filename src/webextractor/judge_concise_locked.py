"""Concise evidence/order guidance for a future frozen-scope protocol.

Only new prompts change. Validation delegates to unchanged source/evidence
checks; no trimming, rescoring, or historical response repair is performed.
"""
from copy import deepcopy
from . import judge_source_evidence_ids as base
from .judge_source_scope import project as source_project

VERSION='judge-concise-locked-3.6.0-experimental'
GUIDANCE=(
    'FINAL RESPONSE CHECK: For each scored/partial dimension select only 1 or 2 '
    'exact source citations AND only 1 or 2 exact candidate citations when candidate '
    'text exists. Use representative evidence, not an inventory of every paragraph. '
    'This is at most 4 citations per dimension, within the existing total maximum 8. '
    'Do not omit either required channel to reduce length. For unscored or '
    'not_applicable dimensions both channels stay empty as already required. '
    'Check the number of citations before returning; do not summarize or normalize '
    'quoted text. Evidence limits do not justify an unsupported score. '
    'ORDER SEVERITY: A swap or reversal of distinct retained article paragraphs '
    'is an actual relative-order defect, including a swap of the first two '
    'paragraphs. Judge structure 0..2 with severity major (or critical for extreme '
    'damage); do not label a verified swap 3/minor just because words remain. '
    'A different order of formatting attributes alone is not a paragraph swap. '
    'Omission alone still belongs to completeness; correctly ordered surviving '
    'blocks can retain structure 4/partial/none. Cite the source and candidate '
    'locations establishing the order. Never change locked_source_scope or '
    'assign scores without evidence.'
)


def lock_prompt(prompt,receipt):
    value=base.lock_prompt(prompt,receipt)
    value['protocol']['version']=VERSION
    value['protocol']['constraints'].append(GUIDANCE)
    return value


def project(prompt):
    value=deepcopy(prompt)
    if value['protocol']['version']!=VERSION or value['protocol']['constraints'].count(GUIDANCE)!=1:
        raise ValueError('Concise locked protocol drift')
    from .judge_source_scope import LOCKED_VERSION
    value['protocol']['version']=LOCKED_VERSION
    value['protocol']['constraints'].remove(GUIDANCE)
    return value


def validate_locked(content,prompt,receipt):
    original=project(prompt)
    if prompt!=lock_prompt(source_project(original),receipt):raise ValueError('Concise prompt drift')
    checked=base.validate_locked(content,original,receipt)
    checked.update(version=VERSION,prompt_guidance_only=True,scores_not_programmatically_reclassified=True)
    return checked
