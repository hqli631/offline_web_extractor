"""Deterministic, bounded reward proposer. No API/model/network dependency."""
import copy
import json
from pathlib import Path
import v3_rules as rules

ROOT = Path(__file__).resolve().parents[1]

def load_charter():
    return json.loads((ROOT / 'configs/revision_charter_v1.json').read_bytes())

def witnessed(case, kind):
    witnesses = case.get('source_witnesses', [])
    valid = [w for w in witnesses if w.get('source_locator') and len(w.get('text', '')) >= 32]
    if kind == 'missing_source_code':
        return any(w.get('missing') and w['kind'] == w['source_kind'] == 'code' for w in valid)
    if kind == 'missing_source_block':
        return any(w.get('missing') and w['kind'] == w['source_kind'] for w in valid)
    if kind == 'source_type_mismatch':
        # Reference/source disagreement alone is a possible reference defect.
        # Require output-specific type metadata; historical witnesses lack it.
        return any(not w.get('missing') and w['kind'] == w['source_kind']
                   and w.get('output_type_verified') is True
                   and w.get('output_kind') is not None and w['output_kind'] != w['kind'] for w in valid)
    if kind == 'verified_structure_loss':
        return any(w.get('structure_loss_verified') is True for w in valid)
    return False

def propose(cases, charter=None):
    charter = charter or load_charter()
    candidates, decisions = [], []
    minimum = charter['minimum_discovery']
    for method in charter['methods']:
        probe = dict(expression=method['expression'], credit=charter['credit'])
        rules.validate(probe)
        # Deduplicate correlated repeated outputs on the same page.
        positives, correct = {}, {}
        for case in cases:
            if case.get('role') != 'discovery':
                raise ValueError('Proposer accepts discovery role only')
            value = rules.value(probe, case['features'])
            if value > 1e-6 and witnessed(case, method['witness']):
                positives.setdefault(case['page_sha256'], case)
            if case.get('success') and value < 1e-9:
                correct.setdefault(case['page_sha256'], case)
        stats = dict(positive_pages=len(positives), positive_clusters=len({c['task_id'] for c in positives.values()}),
                     correct_pages=len(correct), correct_clusters=len({c['task_id'] for c in correct.values()}))
        supported = all(stats[k] >= v for k, v in minimum.items())
        decisions.append(dict(method=method['id'], supported=supported, evidence=stats,
                              reason='supported' if supported else 'insufficient_specific_evidence'))
        if supported:
            candidates.append(dict(id=method['id'], hypothesis='Charter method supported by source-linked discovery differences.',
                                   expression=method['expression'], credit=charter['credit'],
                                   evidence_ids=sorted(c['case_id'] for c in positives.values()),
                                   counterexample_ids=sorted(c['case_id'] for c in correct.values()),
                                   witness_kind=method['witness'], charter_version=charter['version'],
                                   abstain='Silver is not semantic gold; sampled-edit credit is not causal proof. Unknown defects abstain.'))
    return candidates[:charter['max_candidates_per_round']], decisions

def select_revision(accepted, reachable_expressions, parent=None, prior_signatures=()):
    eligible = [c for c in accepted if c['expression'] in reachable_expressions]
    eligible.sort(key=lambda c: (len(c['expression']), c['expression']))
    if not eligible:
        return dict(action='abstain', reason='no_calibrated_reachable_candidate', candidate=parent)
    winner = copy.deepcopy(eligible[0])
    signature = (winner['expression'], winner['credit'])
    if parent and signature == (parent['expression'], parent['credit']):
        return dict(action='keep', reason='same_supported_supplement', candidate=parent)
    if signature in prior_signatures:
        return dict(action='abstain', reason='cycle_detected_requires_review', candidate=parent)
    return dict(action='trial_only', reason='requires_on_policy_learning_and_fixed_selection', candidate=winner)
