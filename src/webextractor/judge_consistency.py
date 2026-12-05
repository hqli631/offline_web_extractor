"""Opt-in fact/assessment consistency gate. Never changes a model score.

This gate does not certify semantic correctness. It separates literal conflicts,
unresolved source interpretation, and observations a model has acknowledged.
"""
from copy import deepcopy

from .judge_evidence_facts import inspect, registry, assess, VERSION as EVIDENCE_VERSION
from .judge_pilot import digest
from .rubrics_judge import validate_assessment

VERSION = 'judge-consistency-1.0.0-experimental'


def inspect_assessment(prompt, assessment):
    """Pure diagnostic for already evidence-validated schema-v1 dimensions.

    Historical callers must validate with the original registry before calling.
    New typed callers use evaluate(). The registry here only proves membership,
    not that the old request used the new evidence protocol.
    """
    facts = inspect(prompt)['facts']
    # Defend direct callers against malformed schema, forged refs and NaN scores.
    refs = registry(prompt) if 'evidence_facts' in prompt else None
    if refs is None:
        from .judge_pilot import registry_for
        refs = registry_for(prompt)
    bare = {k: deepcopy(assessment[k]) for k in ('schema_version', 'dimensions')}
    valid = validate_assessment(bare, refs)
    findings = []

    def scored(name):
        return valid['dimensions'][name]['status'] in ('scored', 'partial')

    def full(name):
        d = valid['dimensions'][name]
        return scored(name) and d['score'] == 4 and d['severity'] == 'none'

    def finding(code, dimension, disposition, evidence, detail):
        findings.append(dict(code=code, dimension=dimension, disposition=disposition,
                             locations=evidence, detail=detail, corrected_score=None))

    title_refs = facts['title_candidate_source_refs']
    if facts['title_field_empty'] and full('title'):
        finding('empty_title_given_full_score', 'title',
                'unresolved_interpretation' if title_refs else 'insufficient_basis',
                ['p:title', *title_refs],
                'Empty title field scored faithful. Source title candidates need explicit resolution; no source title is selected automatically.')
    if facts['body_text_empty']:
        for name in ('structure', 'format'):
            if scored(name):
                finding('empty_body_scored_structure_or_format', name, 'protocol_conflict', [],
                        'Current source-only protocol requires unscored structure/format for empty emitted body.')
        if full('completeness'):
            finding('empty_body_given_full_coverage', 'completeness', 'unresolved_interpretation', [],
                    'Empty output cannot establish article coverage; meaningful source-body status remains unproven here.')
    inversions = facts['unique_anchor_adjacent_inversions']
    if inversions and full('structure'):
        finding('dom_order_inversion_given_full_structure', 'structure', 'unresolved_interpretation',
                inversions, 'Unambiguous text anchors invert DOM order. Article membership, rendered order and narrative effect are not automatically established.')
    elif inversions and scored('structure') and valid['dimensions']['structure']['severity'] == 'minor':
        finding('dom_order_inversion_minor_requires_effect_check', 'structure', 'unresolved_interpretation',
                inversions, 'Determine whether the inversion crosses substantive sections before applying a major-order anchor.')
    for observation in facts['observations']:
        if observation['kind'] == 'ordered_list_values' and observation['values_equal'] is False and full('structure'):
            finding('ordinal_difference_given_full_structure', 'structure', 'unresolved_interpretation',
                    [observation], 'Source ordinal differs from candidate. Semantic step identifiers and presentation-only numbering remain distinct.')
        if observation['kind'] == 'leading_note_marker_and_label' and observation['values_equal'] is False and full('structure'):
            finding('note_marker_difference_given_full_structure', 'structure', 'unresolved_interpretation',
                    [observation], 'Leading source marker differs from candidate label; association still needs resolution.')
        if observation['kind'] == 'exact_text_in_explicit_navigation_or_form' and full('cleanliness'):
            finding('navigation_text_given_full_cleanliness', 'cleanliness', 'unresolved_interpretation',
                    [observation], 'Exact text has explicit navigation/form provenance; this does not independently prove semantic noise.')
    unknown = [k for k, d in valid['dimensions'].items() if d['status'] in ('unscored', 'partial')]
    return dict(version=VERSION,
        status='consistency_blocked' if findings else 'no_supported_conflict_observed',
        findings=findings, unresolved_dimensions=unknown,
        input_assessment_sha256=digest(assessment), original_assessment=deepcopy(assessment),
        assessment_unchanged=True, facts_sha256=digest(facts),
        allowed_for_trusted_quality=False, reward_eligible=False, semantic_quality_proven=False,
        model_calls=0, human_case_review_required=False,
        coverage=dict(literal_or_protocol_checks=['empty_title_full_score','empty_body_structure_format'],
            conditional_checks=['DOM_order','ordered_list_values','leading_note_marker','explicit_navigation_text'],
            not_verified=['article_boundary','semantic_coverage','class_based_navigation','merged_tables',
                          'free_text_reason_entailment','code_semantics','overall_severity_calibration'],
            absence_of_findings_is_quality_pass=False))


def evaluate(content, prompt):
    """Typed opt-in entry point; schema errors stay errors, never repaired."""
    try:
        checked = assess(content, prompt)
    except (ValueError, TypeError, KeyError):
        return dict(version=VERSION, status='error', error='invalid_schema_evidence_or_fact_binding',
            assessment=None, consistency=None, allowed_for_trusted_quality=False,
            reward_eligible=False, model_calls=0, human_case_review_required=False)
    result = inspect_assessment(prompt, checked['assessment'])
    severe = any(d['severity'] in ('major', 'critical') for d in checked['assessment']['dimensions'].values())
    return dict(version=VERSION, evidence_protocol=EVIDENCE_VERSION,
        status='fail' if severe else 'uncertain', calibration_status='uncalibrated',
        assessment=checked['assessment'], consistency=result,
        allowed_for_trusted_quality=False, reward_eligible=False,
        model_calls=0, human_case_review_required=False)
