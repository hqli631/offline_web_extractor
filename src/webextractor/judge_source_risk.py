"""Source-only advisory risks; never rewrite a boundary or assign a score."""
from .judge_source_semantics import checked_receipt,prepare_source
from .judge_pilot import digest

VERSION='judge-source-risk-1.0.0-offline'


def inspect_source(prompt,receipt):
    """Explicit article notes excluded by a model need further boundary validation.

    The role is a source assertion, not semantic truth. A warning blocks this
    advisory check from claiming readiness; retaining a note never proves quality.
    Candidate blocks and expected scores are not consulted.
    """
    base=checked_receipt(prompt,receipt)
    expanded=base['expanded_receipt']['expanded_scope']
    regions={r['ref']:r for r in prompt['article_scope_options']}
    selected=set(regions[expanded['body_ref']]['source_refs']) if expanded['body_ref'] else set()
    removed={s for r in expanded['exclude_refs'] for s in regions[r]['source_refs']}
    warnings=[]
    for node in prompt['source']['nodes']:
        roles=set()
        for owner in [node,*node.get('ancestors',[])]:
            roles.update(owner.get('attributes',{}).get('role','').split())
        if node['ref'] in selected & removed and roles & {'doc-footnote','doc-endnote'}:
            warnings.append(dict(code='excluded_explicit_article_note',source_ref=node['ref'],
                                 xpath=node['xpath'],roles=sorted(roles)))
    return dict(version=VERSION,source_request_sha256=digest(prepare_source(prompt)),
        receipt_sha256=digest(receipt),warnings=warnings,
        boundary_ready_for_validation=receipt['scope']['status']=='resolved' and not warnings,
        semantic_quality_proven=False,scoring_authority=False,receipt_modified=False,
        model_validated=False,offline_advisory_only=True)
