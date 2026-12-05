"""Fail-closed development response audit; no network, labels or live dispatch."""
from decimal import Decimal
from itertools import combinations

from .judge_pilot import request_for, digest, registry_for
from .judge_response_protocol import assess
from .rubrics_judge import validate_assessment
from .rubrics_v2 import DIMENSIONS


def _rate(num, den):
    return num / den if den else None


def audit(planned, packets, reviews, responses, limits):
    """Compare exact scheduled responses with assistant reference assessments.

    Missing/invalid responses remain failures in coverage/rejection denominators.
    Guard findings are deliberately not substituted for model assessments.
    This is a development signal, never independent human accuracy or RL reward.
    Raw transport error text is not accepted or propagated.
    """
    ids = [c['call_index'] for c in planned]
    if ids != list(range(1, len(planned)+1)) or len(ids) > limits['max_calls']:
        raise ValueError('Invalid planned call indices')
    codes = set(c['case_id'] for c in planned)
    if codes != set(packets) or codes != set(reviews):
        raise ValueError('Case coverage mismatch')
    expected = {c['call_index']: c for c in planned}
    seen = set()
    rows = {}
    inputs = outputs = 0
    unknown_usage = False
    stop_seen = False
    for response in responses:
        i = response.get('call_index')
        if type(i) is not int or i not in expected or i in seen:
            raise ValueError('Unknown or repeated call index')
        # Failures consume a slot and halt the batch; there is no automatic retry.
        if i != len(seen)+1 or stop_seen:
            raise ValueError('Nonsequential response or response after circuit stop')
        seen.add(i)
        call = expected[i]
        code = call['case_id']
        request_sha = digest(request_for(packets[code]))
        if call['request_sha256'] != request_sha or response.get('request_sha256') != request_sha:
            raise ValueError('Request binding mismatch')
        row = dict(call_index=i, case_id=code, status='error', assessment=None, error=None)
        usage = response.get('usage')
        valid_usage = (isinstance(usage, dict) and all(type(usage.get(k)) is int and usage[k]>=0
                         for k in ('prompt_tokens','completion_tokens','total_tokens'))
                       and usage['total_tokens']==usage['prompt_tokens']+usage['completion_tokens'])
        if not valid_usage:
            unknown_usage = True
            row['error'] = 'missing_or_invalid_usage'
        else:
            inp, out = usage['prompt_tokens'], usage['completion_tokens']
            inputs += inp
            outputs += out
            if (inp > limits['max_input_tokens_per_call']
                    or inp > call['local_input_tokens']+2000
                    or out > limits['max_output_tokens_per_call']):
                row['error'] = 'reported_token_limit'
            elif response.get('model') != limits['model']:
                row['error'] = 'model_mismatch'
            elif response.get('finish_reason') != 'stop':
                row['error'] = 'incomplete_response'
            else:
                try:
                    checked, _ = assess(response.get('content'), registry_for(packets[code]))
                except (ValueError, TypeError, KeyError):
                    row['error'] = 'invalid_schema_or_evidence'
                else:
                    row.update(status='accepted', assessment=checked)
        known_cost = (Decimal(inputs)*Decimal(limits['input_price_cny_per_million'])
                      + Decimal(outputs)*Decimal(limits['output_price_cny_per_million']))/1000000
        if (inputs > limits['max_total_input_tokens'] or outputs > limits['max_total_output_tokens']
                or known_cost > Decimal(limits['max_cost_cny'])):
            row.update(status='error', error='cumulative_budget_exceeded', assessment=None)
        boundary_reached = valid_usage and (
            usage['prompt_tokens'] >= limits['max_input_tokens_per_call']
            or usage['completion_tokens'] >= limits['max_output_tokens_per_call']
            or inputs >= limits['max_total_input_tokens'] or outputs >= limits['max_total_output_tokens']
            or known_cost >= Decimal(limits['max_cost_cny']))
        stop_seen = row['status'] != 'accepted' or boundary_reached
        rows[i] = row
    first = {}
    groups = {c: [] for c in codes}
    for call in planned:
        code = call['case_id']
        row = rows.get(call['call_index'])
        first.setdefault(code, row)
        groups[code].append(row)
    pairs = []
    severe_ref = misses = undetermined = clean_ref = alarms = unscored_cases = 0
    for code in sorted(codes):
        reference = reviews[code]
        validate_assessment(reference, registry_for(packets[code]))
        dims = reference['dimensions']
        row = first[code]
        model = row['assessment']['dimensions'] if row and row['status']=='accepted' else None
        refused = model is None
        for name in DIMENSIONS:
            ref = dims[name]
            md = model[name] if model else None
            ref_scored = ref['status'] in ('scored','partial')
            comparable = ref_scored and md is not None and md['status'] in ('scored','partial')
            is_severe = ref_scored and ref['severity'] in ('major','critical')
            severe_ref += is_severe
            clean_ref += ref_scored and ref['severity']=='none'
            if ref_scored and not comparable:
                refused = True
                undetermined += is_severe
            if comparable:
                model_severe = md['severity'] in ('major','critical')
                misses += is_severe and not model_severe
                alarms += ref['severity']=='none' and model_severe
                pairs.append(dict(case_id=code, dimension=name,
                                  score_equal=ref['score']==md['score'],
                                  severity_equal=ref['severity']==md['severity'],
                                  severe_equal=is_severe==model_severe))
        unscored_cases += refused
    stability = []
    for code, group in sorted(groups.items()):
        if len(group) < 3:
            continue
        complete = all(r and r['status']=='accepted' for r in group)
        agreements = 0
        comparisons = len(list(combinations(group,2)))*len(DIMENSIONS)
        if complete:
            for left,right in combinations(group,2):
                for name in DIMENSIONS:
                    a=left['assessment']['dimensions'][name]
                    b=right['assessment']['dimensions'][name]
                    agreements += (a['score'],a['severity'],a['status'])==(b['score'],b['severity'],b['status'])
        stability.append(dict(case_id=code,expected_calls=len(group),complete=complete,
                              agreement_rate=_rate(agreements,comparisons) if complete else None))
    all_complete = len(rows)==len(planned) and all(r['status']=='accepted' for r in rows.values())
    comparable_count = len(pairs)
    rejection_rate = _rate(unscored_cases,len(codes))
    severe_agreement = _rate(sum(p['severe_equal'] for p in pairs),comparable_count)
    false_alarm_rate = _rate(alarms,clean_ref)
    stable = len(stability)>=3 and all(s['complete'] and s['agreement_rate']>=.9 for s in stability)
    # This signal is explicitly limited to the assistant-reviewed development
    # set. It never upgrades the independent-validation or reward eligibility.
    development_signal = (all_complete and severe_ref>0 and clean_ref>0 and misses==0
                          and undetermined==0 and false_alarm_rate<=.1
                          and rejection_rate<=.1 and severe_agreement is not None
                          and severe_agreement>=.9 and stable)
    cost = (Decimal(inputs)*Decimal(limits['input_price_cny_per_million'])
            + Decimal(outputs)*Decimal(limits['output_price_cny_per_million']))/1000000
    return dict(status='DEVELOPMENT_SIGNAL_PASS' if development_signal else 'DEVELOPMENT_PENDING_OR_FAILED',
                planned_calls=len(planned), observed_calls=len(rows), missing_calls=len(planned)-len(rows),
                accepted=sum(r['status']=='accepted' for r in rows.values()), rows=list(rows.values()),
                reported_input_tokens=inputs,reported_output_tokens=outputs,known_cost_cny=str(cost),
                actual_cost_cny=None if unknown_usage else str(cost),unknown_usage=unknown_usage,
                comparison_basis='assistant_source_review_not_human_gold',
                severe_reference_dimensions=severe_ref,severe_misses=misses,
                severe_undetermined=undetermined,false_alarms=alarms,clean_reference_dimensions=clean_ref,
                false_alarm_rate=false_alarm_rate,rejected_or_unscored_case_rate=rejection_rate,
                comparable_dimensions=comparable_count,severe_agreement_rate=severe_agreement,
                pairs=pairs,stability=stability,development_signal_passed=development_signal,
                independent_quality_gate_passed=False,reward_eligible=False,model_calls=0)
