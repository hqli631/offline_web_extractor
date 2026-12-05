"""Source-boundary exclusion guidance; no rule inference or response repair."""
from copy import deepcopy
import json

from . import judge_atomic_scope as base
from .judge_pilot import digest

VERSION = 'judge-exclusion-anchors-3.2.0-experimental'
ANCHOR = (
    'EXCLUSION MEANING: exclude_refs removes the entire SOURCE subtree from the '
    'article boundary, including all descendant paragraphs, lists, headings and code. '
    'DOM wrappers nesting the same content are NOT duplicate article content. Never '
    'exclude a wrapper solely to avoid double counting, prevent duplicate serialization, '
    'or because candidate blocks are flat. Output deduplication and source boundary '
    'selection are separate concerns. Empty exclusions are correct when the chosen '
    'body already contains only article content. Select exclusions only for source '
    'regions you determine are irrelevant (such as actual navigation or footer), '
    'using source meaning rather than matching candidate coverage. Before returning, '
    'trace every exclusion through article_scope_options.source_refs. If a proposed '
    'exclusion contains paragraphs/list items/code you cite as retained substantive '
    'article evidence, that boundary contradicts your evidence: revise the selection '
    'or exclusions, or abstain with uncertain scope. Do not alter the candidate, '
    'invent a scope, inflate a score, or drop relevant source merely to hide omissions. '
    'Source evidence outside the selected article can still establish emitted noise; '
    'this is not a blanket ban on outside-scope evidence. No scores are assigned by '
    'the executor from scope membership or lexical matches.'
)


def project(prompt):
    old = deepcopy(prompt)
    old['protocol']['version'] = base.VERSION
    old['protocol']['constraints'] = [c for c in old['protocol']['constraints'] if c != ANCHOR]
    return old


def upgrade(prompt, *, max_prompt_chars=500000, max_prompt_bytes=2097152):
    base.validate_prompt(prompt)
    new = deepcopy(prompt)
    new['protocol']['version'] = VERSION
    new['protocol']['constraints'].append(ANCHOR)
    data = json.dumps(new, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()
    receipt = dict(version=VERSION, prompt_sha256=digest(new), prompt_chars=len(data.decode()),
        prompt_bytes=len(data), model_calls=0, quality_gate_passed=False, reward_eligible=False)
    if receipt['prompt_chars'] > max_prompt_chars or len(data) > max_prompt_bytes:
        return None, dict(receipt,status='blocked',reason='exclusion_anchor_prompt_limit')
    validate_prompt(new)
    return new, dict(receipt,status='prepared_offline')


def validate_prompt(prompt):
    if prompt['protocol']['version'] != VERSION or prompt['protocol']['constraints'].count(ANCHOR) != 1:
        raise ValueError('Exclusion anchor protocol drift')
    base.validate_prompt(project(prompt))


def validate(content,prompt):
    validate_prompt(prompt)
    checked = base.validate(content,project(prompt))
    checked.update(version=VERSION,exclusion_anchors_are_prompt_only=True,
                   scores_not_programmatically_reclassified=True)
    return checked
