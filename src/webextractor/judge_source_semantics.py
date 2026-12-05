"""Source-only editorial boundary guidance; no automatic scope correction."""
from copy import deepcopy
from . import judge_source_evidence_ids as source
from . import judge_concise_locked as candidate
from .judge_source_scope import project as project_candidate
from .judge_pilot import digest

VERSION='judge-source-semantics-3.7.0-experimental'
GUIDANCE=(
    'EDITORIAL BOUNDARY CHECK: Determine article membership from the meaning and '
    'placement of source content. Retain article-related footnotes, explanatory '
    'notes, warnings, attribution required to understand the article, in-article '
    'references and further-reading sections when they belong to the article. '
    'An aside tag, doc-footnote role, note label, or small font alone is not a '
    'reason to exclude a subtree. A note about the procedure or subject under '
    'the article heading can be substantive article content. Conversely an aside '
    'can be unrelated promotions or navigation; inspect its meaning rather than '
    'including all asides. Before choosing exclude_refs, read the full text of '
    'each excluded source region and explain why it is outside the article. '
    'Do not exclude related footnotes simply because they are auxiliary or '
    'because main paragraphs would remain readable without them. If the source '
    'does not support a confident boundary, return uncertain. No candidate '
    'extraction or expected label is available; do not infer one or alter scores.'
)


def prepare_source(prompt):
    value=source.prepare_source(prompt)
    value['protocol']['version']=VERSION
    value['protocol']['constraints'].append(GUIDANCE)
    return value


def project_source(prompt):
    value=deepcopy(prompt)
    if value['protocol']['version']!=VERSION or value['protocol']['constraints'].count(GUIDANCE)!=1:
        raise ValueError('Source semantics prompt drift')
    value['protocol']['version']=source.VERSION
    value['protocol']['constraints'].remove(GUIDANCE)
    return value


def validate_source(content,prompt):
    base=source.validate_source(content,project_source(prompt))
    return dict(version=VERSION,source_request_sha256=digest(prompt),
        original_response=deepcopy(base['original_response']),base_receipt=base,
        scope=deepcopy(base['scope']),candidate_blind=True,boundary_is_semantic_gold=False,
        quality_gate_passed=False,reward_eligible=False,semantic_guidance_only=True)


def checked_receipt(prompt,receipt):
    checked=validate_source(receipt['original_response'],prepare_source(prompt))
    if checked!=receipt:raise ValueError('Source semantics receipt drift')
    return checked['base_receipt']


def lock_prompt(prompt,receipt):
    return candidate.lock_prompt(prompt,checked_receipt(prompt,receipt))


def validate_locked(content,prompt,receipt):
    original=project_candidate(candidate.project(prompt))
    return candidate.validate_locked(content,prompt,checked_receipt(original,receipt))
