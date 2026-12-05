"""Whole-block source anchors disambiguate shared outside substrings; no scores."""
from copy import deepcopy

from . import judge_candidate_guard as base
from .judge_correspondence import fold

VERSION = 'judge-guard-attribution-2.6.0-experimental'


def inspect(prompt, checked):
    original = base.inspect(prompt, checked)
    result = deepcopy(original)
    selected = set(checked['scope_selected_source_refs'])
    full_matches = {b['ref']: [n['ref'] for n in prompt['source']['nodes']
                    if n['ref'] in selected and fold(n['text']) == fold(b['text'])]
                    for b in prompt['candidate']['blocks'] if b['text'].strip()}
    findings = []
    disambiguated = []
    for finding in result['findings']:
        if finding['code'] != 'emitted_text_outside_selected_scope_given_full_cleanliness':
            findings.append(finding)
            continue
        retained = []
        for location in finding['locations']:
            anchors = full_matches.get(location['candidate_ref'], [])
            if anchors:
                disambiguated.append(dict(location=location, exact_selected_block_refs=anchors,
                    basis='Whole candidate block occurs in selected source; outside substring alone cannot establish provenance'))
            else:
                retained.append(location)
        if retained:
            findings.append(dict(finding, locations=retained))
    result.update(version=VERSION, findings=findings,
        status='blocked' if findings else 'no_supported_conflict_observed',
        shared_substring_disambiguation=disambiguated,
        whole_block_matches_are_semantic_quality_proof=False)
    return result
