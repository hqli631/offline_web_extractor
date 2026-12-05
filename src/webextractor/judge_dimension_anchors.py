"""Dimension attribution anchors for new calls, preserving every model score."""
from copy import deepcopy
import json

from . import judge_attributed_contract as base
from .judge_pilot import digest

VERSION = 'judge-dimension-anchors-2.7.0-experimental'
ANCHORS = [
    'COMPLETENESS SEVERITY ANCHORS: distinguish numerical coverage score from severity. '
    'When a meaningful source article exists and candidate body is empty OR contains no relevant '
    'article content, completeness is 0/critical. A title alone does not count as article body. '
    'When at least one substantive article paragraph, list item, or code fragment survives but most '
    'content is missing, score completeness 0..2 with severity=major, NOT critical merely because '
    'coverage is low. Score 0 can therefore have severity major. Small local omissions are minor. '
    'Use exact source/candidate evidence and meaning to distinguish substantive content from noise; '
    'do not infer completeness from the number of candidate blocks alone.',
    'STRUCTURE ATTRIBUTION ANCHORS: missing paragraphs/headings/list items are completeness defects. '
    'Do not count omission alone as reordered or mistyped retained blocks. Assess structure on '
    'source-aligned surviving blocks: kind, heading level, list type/depth/ordinal, footnote labels, '
    'and relative order among surviving blocks. When surviving blocks preserve these properties '
    'but much source content is absent, return structure score=4, status=partial, severity=none; '
    'explain limited coverage and cite the surviving source and candidate blocks. A lone correctly '
    'typed list item without its omitted heading is limited coverage, not a fabricated order defect. '
    'Actual reversal of retained blocks or incorrect list numbering/type/depth is major; a single '
    'footnote label typo is minor. If no relevant retained block can be aligned, use structure '
    'unscored/null/unknown with empty evidence channels. Empty body always uses this unscored branch.',
    'FORMAT ATTRIBUTION ANCHORS: formatting concerns surviving code indentation, preformatted text '
    'and table layout. Missing whole code blocks belong to completeness, not invented indentation '
    'damage. If source formatting exists but none survives for comparison, use format '
    'unscored/null/unknown with both evidence channels empty. If neither source nor candidate has '
    'applicable formatting and body is nonempty, format may be not_applicable. Surviving Python '
    'indentation that changes or breaks program structure is major even if words match. '
    'These anchors do not relax exact quotes, source scope, title fidelity, or cleanliness checks.'
]


def project(prompt):
    old = deepcopy(prompt)
    old['protocol']['version'] = base.VERSION
    old['protocol']['constraints'] = [c for c in old['protocol']['constraints'] if c not in ANCHORS]
    return old


def upgrade(prompt, *, max_prompt_chars=500000, max_prompt_bytes=2097152):
    base.validate_prompt(prompt)
    new = deepcopy(prompt)
    new['protocol']['version'] = VERSION
    new['protocol']['constraints'].extend(ANCHORS)
    raw = json.dumps(new, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()
    receipt = dict(version=VERSION, prompt_chars=len(raw.decode()), prompt_bytes=len(raw),
                   prompt_sha256=digest(new), model_calls=0, quality_gate_passed=False, reward_eligible=False)
    if receipt['prompt_chars'] > max_prompt_chars or len(raw) > max_prompt_bytes:
        return None, dict(receipt, status='blocked', reason='dimension_anchor_prompt_limit')
    return new, dict(receipt, status='prepared_offline')


def validate_prompt(prompt):
    if prompt['protocol']['version'] != VERSION:
        raise ValueError('Dimension anchor protocol required')
    base.validate_prompt(project(prompt))
    if any(prompt['protocol']['constraints'].count(c) != 1 for c in ANCHORS):
        raise ValueError('Dimension anchor drift')


def validate(content, prompt):
    validate_prompt(prompt)
    checked = base.validate(content, project(prompt))
    checked.update(version=VERSION, dimension_anchors_are_prompt_only=True,
                   scores_not_programmatically_reclassified=True)
    return checked
