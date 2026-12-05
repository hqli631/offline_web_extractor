"""Explicit selected-source membership facts, without quality labels or score repair."""
from copy import deepcopy
from . import judge_source_semantics as base
from .judge_candidate_guard import facts
from .judge_correspondence import fold
from .judge_pilot import digest
from .judge_concise_locked import project as project_concise
from .judge_source_scope import project as project_source_candidate

VERSION='judge-scope-inventory-3.8.0-experimental'
GUIDANCE=(
    'FIXED SCOPE INVENTORY: locked_scope_inventory is a deterministic observation '
    'derived from the source-only boundary, not gold or an assigned quality score. '
    'Read the retained and excluded source refs and inspect candidate matches '
    'outside that boundary before judging cleanliness. A candidate block can '
    'contain excluded content even if all other blocks are correct. Do not claim '
    'every block belongs to the article without resolving these locations. '
    'Inspect the original texts and duplicate occurrences; substring matches alone '
    'do not prove noise. If you think excluded content is legitimate article '
    'material, the provisional boundary may be wrong: do not change the boundary '
    'or silently treat its exclusions as retained. Abstain on unsupported '
    'dimensions using unscored/null/unknown with empty evidence as allowed. '
    'An abstention does not pass a quality target. If scoring against the fixed '
    'boundary is supported, supply your own score and exact source/candidate '
    'evidence for that judgment. Missing content is not emitted pollution. '
    'No automatic scoring, inferred citations, or replacement of source meaning '
    'by lexical matching is authorized.'
)


def inventory(prompt,receipt):
    base.checked_receipt(prompt,receipt)
    expanded=receipt['base_receipt']['expanded_receipt']['expanded_scope']
    regions={r['ref']:r for r in prompt['article_scope_options']}
    removed={s for r in expanded['exclude_refs'] for s in regions[r]['source_refs']}
    selected=set(regions[expanded['body_ref']]['source_refs'])-removed if expanded['body_ref'] else set()
    observed=facts(prompt,selected)
    full_matches={b['ref']:[n['ref'] for n in prompt['source']['nodes']
        if n['ref'] in selected and fold(n['text'])==fold(b['text'])]
        for b in prompt['candidate']['blocks'] if b['text'].strip()}
    outside=[dict(r,exact_selected_block_refs=full_matches.get(r['candidate_ref'],[]))
        for r in observed['substring_locations'] if r['all_occurrences_outside_selected_scope']]
    return dict(source_receipt_sha256=digest(receipt),
        retained_source_refs=sorted(selected),excluded_source_refs=sorted(removed),
        candidate_outside_scope_locations=outside,short_texts_not_checked=True,
        scoring_authority=False,semantic_noise_proven=False)


def lock_prompt(prompt,receipt):
    value=base.lock_prompt(prompt,receipt)
    value['protocol']['version']=VERSION
    value['protocol']['constraints'].append(GUIDANCE)
    value['locked_scope_inventory']=inventory(prompt,receipt)
    return value


def project(prompt):
    value=deepcopy(prompt)
    if value['protocol']['version']!=VERSION or value['protocol']['constraints'].count(GUIDANCE)!=1:
        raise ValueError('Scope inventory prompt drift')
    from .judge_concise_locked import VERSION as CONCISE_VERSION
    value['protocol']['version']=CONCISE_VERSION
    value['protocol']['constraints'].remove(GUIDANCE)
    value.pop('locked_scope_inventory')
    return value


def validate_locked(content,prompt,receipt):
    projected=project(prompt)
    original=project_source_candidate(project_concise(projected))
    if prompt!=lock_prompt(original,receipt):raise ValueError('Scope inventory facts drift')
    checked=base.validate_locked(content,projected,receipt)
    checked.update(version=VERSION,scope_inventory_sha256=digest(prompt['locked_scope_inventory']),
        inventory_has_scoring_authority=False)
    return checked
