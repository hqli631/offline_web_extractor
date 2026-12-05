"""Read-only candidate/reason consistency checks, with no inferred scores.

An exact source substring outside model-selected scope is a review signal,
not proof of noise. Reason-pattern checks are deliberately finite coverage.
"""
from copy import deepcopy
from collections import defaultdict
import re

from .judge_scope_menu import validate as validate_menu
from .judge_evidence_facts import registry
from .judge_pilot import digest
from .judge_correspondence import fold

VERSION = 'judge-candidate-guard-1.0.0-experimental'
EMPTY_CLAIMS = (
    r'(?:^|[.;:]\s*|\b(?:as|because|while)\s+)(?:the\s+)?(?:candidate\s+)?body\s+is\s+empty\b',
    r'\b(?:the\s+)?candidate\s+(?:output\s+)?is\s+empty\b',
    r'\bno\s+(?:body\s+)?(?:text|content|blocks?)\s+(?:was|were|is)\s+emitted\b',
    r'(?:候选|提取结果|输出)(?:正文|内容)?(?:为|是)空(?:的|白)?',
)


def facts(prompt, selected_source_refs):
    registry(prompt)  # Rebind text, attributes, node paths and ancestors to full HTML.
    blocks = prompt['candidate']['blocks']
    source = prompt['source']['nodes']
    selected = set(selected_source_refs)
    if not selected <= {n['ref'] for n in source}:
        raise ValueError('Unknown selected source reference')
    nonempty = [b for b in blocks if b['text'].strip()]
    exact_index = defaultdict(list)
    for node in source:
        exact_index[fold(node['text'])].append(node['ref'])
    matches = []
    for block in nonempty:
        text = fold(block['text'])
        # Retain literal merged-block correspondences missed by exact-block matching.
        for node in source:
            needle = fold(node['text'])
            if len(needle) < 12 or needle not in text:
                continue
            same_text = exact_index[needle]
            matches.append(dict(candidate_ref=block['ref'], source_ref=node['ref'],
                source_xpath=node['xpath'], source_tag=node['tag'],
                normalized_text=needle, normalized_offset=text.index(needle),
                selected_occurrences=[r for r in same_text if r in selected],
                all_occurrences_outside_selected_scope=not any(r in selected for r in same_text),
                semantic_noise_proven=False))
    return dict(version=VERSION, candidate_block_count=len(blocks),
        nonempty_block_count=len(nonempty), body_text_empty=not nonempty,
        candidate_title_empty=not prompt['candidate']['title'].strip(),
        nonempty_block_refs=[b['ref'] for b in nonempty],
        candidate_sha256=digest(prompt['candidate']), substring_locations=matches,
        short_texts_not_checked=True, scoring_authority=False)


def inspect(prompt, checked):
    observations = facts(prompt, checked['scope_selected_source_refs'])
    findings = []
    for name, dimension in checked['assessment']['dimensions'].items():
        if not observations['body_text_empty']:
            matched = [pattern for pattern in EMPTY_CLAIMS
                       if re.search(pattern, dimension['reason'], re.IGNORECASE)]
            if matched:
                findings.append(dict(code='nonempty_candidate_claimed_empty', dimension=name,
                    disposition='literal_reason_conflict', matched_patterns=matched,
                    locations=observations['nonempty_block_refs'], corrected_score=None))
    cleanliness = checked['assessment']['dimensions']['cleanliness']
    scope = checked['original_response']['scope']
    if scope['body_ref'] is not None and scope['status'] == 'resolved' and cleanliness['score'] == 4:
        outside = [r for r in observations['substring_locations']
                   if r['all_occurrences_outside_selected_scope']]
        if outside:
            findings.append(dict(code='emitted_text_outside_selected_scope_given_full_cleanliness',
                dimension='cleanliness', disposition='unresolved_scope_membership',
                locations=outside, corrected_score=None))
    return dict(version=VERSION, status='blocked' if findings else 'no_supported_conflict_observed',
        findings=findings, facts=observations, assessment_sha256=digest(checked['assessment']),
        assessment_unchanged=True, allowed_for_trusted_quality=False, reward_eligible=False,
        coverage=dict(reason_patterns=list(EMPTY_CLAIMS),
            limitation='Pattern matching cannot prove free-text entailment; outside-scope text may be legitimate.',
            absence_of_findings_is_quality_pass=False), model_calls=0)


def evaluate(content, prompt):
    try:
        checked = validate_menu(content, prompt)
        guard = inspect(prompt, checked)
    except (ValueError, KeyError, TypeError):
        return dict(version=VERSION, status='error', assessment=None,
            error='invalid_schema_evidence_scope_or_candidate', model_calls=0,
            quality_gate_passed=False, reward_eligible=False)
    return dict(version=VERSION,
        status='fail' if checked['status'] == 'fail' else 'uncertain',
        assessment=deepcopy(checked['assessment']), candidate_guard=guard,
        schema_accepted=True, consistency_blocked=bool(guard['findings']),
        quality_gate_passed=False, reward_eligible=False, model_calls=0)
