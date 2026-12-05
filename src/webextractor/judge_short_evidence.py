"""Explicit short literal evidence instructions; unchanged strict validation."""
from copy import deepcopy
from . import judge_notes_fields as base

VERSION='judge-short-evidence-4.2.0-experimental'
GUIDANCE=(
    'EVIDENCE STRING LENGTH HARD LIMIT: EVERY quote in source_evidence and '
    'candidate_evidence must contain at most 400 Unicode characters, including '
    'spaces and newlines. Prefer one short exact fragment of about 60..160 '
    'characters or fewer when enough. A citation identifies a location; it '
    'does not need to reproduce the whole block. For long navigation menus, '
    'lists, paragraphs and code blocks select a short contiguous ORIGINAL '
    'substring that supports your finding. Never copy a full block longer '
    'than 400 characters. Never abbreviate inside a quote, add ellipses, '
    'normalize whitespace or synthesize text. Two long duplicate blocks need '
    'only short original fragments at their separate refs. For code indentation '
    'cite a short ORIGINAL line or contiguous lines preserving spaces and '
    'newlines; discuss the indentation difference in reason. For typed field '
    'refs keep the entire registered JSON literal, not a substring; if a '
    'necessary field literal itself exceeds 400 characters, do not emit an '
    'illegal citation: use other valid evidence if sufficient or abstain. '
    'Before returning check EACH quote length, both evidence channels and '
    'the existing citation counts. Do not change scores merely to fit length. '
    'All existing source-boundary, grounding and abstention rules still apply.'
)

def lock_prompt(prompt,receipt):
    value=base.lock_prompt(prompt,receipt)
    value['protocol']['version']=VERSION
    value['protocol']['constraints'].append(GUIDANCE)
    return value

def project(prompt):
    value=deepcopy(prompt)
    if value['protocol']['version']!=VERSION or value['protocol']['constraints'].count(GUIDANCE)!=1:
        raise ValueError('Short evidence protocol drift')
    value['protocol']['version']=base.VERSION
    value['protocol']['constraints'].remove(GUIDANCE)
    return value

def validate_locked(content,prompt,receipt):
    checked=base.validate_locked(content,project(prompt),receipt)
    checked.update(version=VERSION,short_quote_guidance_only=True)
    return checked
