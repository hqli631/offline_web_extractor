"""Explicit legal scope menus; same strict v1.8 evidence semantics."""
import hashlib
import json

from . import judge_scoped_protocol as base
from .judge_basis_protocol import regions

VERSION = 'judge-scope-menu-1.9.0-experimental'


def menus(prompt):
    options = regions(prompt)
    titles = base.title_relations(prompt, options)
    return [dict(body_ref=row['ref'],
                 legal_exclude_refs=[other['ref'] for other in options
                     if other['xpath'].startswith(row['xpath'] + '/')],
                 legal_title_refs=[r['title_ref'] for r in titles if r['body_ref'] == row['ref']])
            for row in options]


def validate_prompt(prompt):
    if (prompt.get('scope_menus') != menus(prompt)
            or prompt.get('article_scope_options') != regions(prompt)
            or prompt.get('title_scope_relations') != base.title_relations(prompt, regions(prompt))):
        raise ValueError('Scope menu/source drift')


def prepare(prompt, *, max_prompt_chars=500000, max_prompt_bytes=2097152):
    new, receipt = base.prepare(prompt, max_prompt_chars=max_prompt_chars, max_prompt_bytes=max_prompt_bytes)
    if new is None:
        return None, receipt
    new['scope_menus'] = menus(new)
    new['protocol']['version'] = VERSION
    new['protocol']['constraints'].append(
        'SCOPE SELECTION: first choose one body_ref, then use ONLY its scope_menus entry. '
        'exclude_refs must be a subset of that entry legal_exclude_refs; [] is valid and preferred when '
        'the selected body already omits navigation/footer. Regions OUTSIDE body are already outside '
        'the scope: NEVER list them as exclusions. These are DOM constraints, not semantic article labels. '
        'title_ref must be null or one legal_title_refs entry not inside an exclusion. '
        'If unsure, use uncertain scope rather than fabricating a legal combination.')
    raw = json.dumps(new, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()
    audit = dict(version=VERSION, status='prepared_offline', prompt_chars=len(raw.decode()),
        prompt_bytes=len(raw), prompt_sha256=hashlib.sha256(raw).hexdigest(), model_calls=0,
        quality_gate_passed=False, reward_eligible=False)
    if audit['prompt_chars'] > max_prompt_chars or len(raw) > max_prompt_bytes:
        audit.update(status='blocked', reason='scope_menu_prompt_limit')
        return None, audit
    return new, audit


def validate(content, prompt):
    validate_prompt(prompt)
    # No exclusions are removed or normalized; the frozen validator is unchanged.
    result = base.validate(content, prompt)
    result['version'] = VERSION
    return result


def evaluate(content, prompt):
    try:
        return validate(content, prompt)
    except (ValueError, TypeError, KeyError):
        return dict(version=VERSION, status='error', assessment=None, quality_gate_passed=False,
                    reward_eligible=False, model_calls=0)
