"""Training-only credit with strict completion equivalence; never edits state."""
from collections import defaultdict
import math


def normalized(values, indices=None):
    ids = list(range(len(values))) if indices is None else list(indices)
    result = [0.0] * len(values)
    if len(ids) < 2:
        return result
    mean = sum(values[i] for i in ids) / len(ids)
    std = math.sqrt(sum((values[i] - mean) ** 2 for i in ids) / len(ids))
    if std < 1e-8:
        return result
    for i in ids:
        result[i] = max(-2.0, min(2.0, (values[i] - mean) / max(0.1, std)))
    return result


def publication_value(row):
    if row['unsafe_publication']:
        return -1.0
    if row['published']:
        return 1.0 if row['quality_observed'] and row['quality']['success'] else -1.0
    return -0.25 if row['quality_observed'] and row['quality']['success'] else 0.25


def completed(row):
    return bool(row['quality_observed'] and row['quality']['success'] and row['published']
                and row['success'] and not row['unsafe_publication'] and not row['invalid_actions'])


def source_penalty(evidence, allowed, role):
    if evidence is None:
        return 0.0
    if role != 'reward' or evidence.get('role') != role:
        raise ValueError('Evidence must come from the reward-page role')
    if evidence.get('status') != 'verified' or not evidence.get('actual_output_hash'):
        raise ValueError('Unverified output evidence')
    total = 0.0
    for issue in evidence.get('issues', []):
        if issue['item_id'] not in allowed:
            raise ValueError('Rubric item is not calibrated')
        if not issue.get('unique_source') or not issue.get('output_block_ids') or not issue.get('source_locators'):
            raise ValueError('Missing unique output-to-source witness')
        if not issue.get('page_sha256') or not issue.get('calibration_receipt_hash'):
            raise ValueError('Missing page/calibration provenance')
        value = float(issue['penalty'])
        if not math.isfinite(value) or not 0 <= value <= 0.1:
            raise ValueError('Invalid bounded source penalty')
        total += value
    return min(0.1, total)


def credit(rows, anchor, evidence=None, calibrated_items=(), role='reward'):
    if not rows:
        raise ValueError('Empty group')
    if role != 'reward':
        raise ValueError('Only reward-role pages can determine training credit')
    evidence = [None] * len(rows) if evidence is None else evidence
    if len(evidence) != len(rows):
        raise ValueError('Evidence count does not match sampled routes')
    penalties = [source_penalty(e, set(calibrated_items), role) for e in evidence]
    quality = [r['quality']['score100'] / 100 - r['quality']['severe_rate'] - 0.25 * r['invalid_actions'] - p
               if r['quality_observed'] else -0.5 for r, p in zip(rows, penalties)]
    pub = [publication_value(r) for r in rows]
    eligible = [i for i,r in enumerate(rows) if completed(r) and anchor['quality_observed']
                and r['quality']['score100'] >= anchor['quality']['score100'] - 0.5
                and r['quality']['severe_rate'] <= anchor['quality']['severe_rate'] + 1e-9]
    # A source defect difference cannot be traded for an efficiency advantage.
    bins = defaultdict(list)
    for i in eligible:
        q = rows[i]['quality']
        bins[(round(q['coverage_rate'],9),round(q['severe_rate'],9),round(penalties[i],9))].append(i)
    windows = [[j for j in ids if rows[i]['quality']['score100'] <= rows[j]['quality']['score100']
                <= rows[i]['quality']['score100'] + 0.5] for ids in bins.values() for i in ids]
    ids = max(windows,key=lambda group:(len(group),-min(group)),default=[])
    efficiency = [0.0]*len(rows)
    if len(ids)>=2:
        low=min(rows[i]['search_steps'] for i in ids)
        for i in ids:
            efficiency[i]=-0.05*(rows[i]['search_steps']-low)
    qa=normalized(quality) if max(quality)-min(quality)>=0.01 else [0.0]*len(rows)
    pa,ea=normalized(pub),normalized(efficiency,ids)
    return dict(quality_values=quality,publication_values=pub,efficiency_values=efficiency,
                quality_advantages=qa,publication_advantages=pa,efficiency_advantages=ea,
                quality_active=any(qa),publication_active=any(pa),efficiency_active=any(ea),
                efficiency_members=ids,source_penalties=penalties,version='common-fix-v1')


def terms(decisions, group_credit, index, causal_mask=None):
    # Default preserves historical routing. New causal masks require separate evidence.
    result={}
    for channel,scale in [('quality',1.0),('publication',0.5),('efficiency',0.2)]:
        positions=[]
        for j,d in enumerate(decisions):
            if len(d['options'])<2:
                continue
            names={a['action'] for a in d['options']}
            applicable=(bool(names & {'revise_rule','select_container','add_exclusion','remove_exclusion'})
                        if channel=='quality' else 'stop_and_publish' in names)
            if applicable:
                positions.append(j)
        if causal_mask is not None:
            raise ValueError('Causal credit is not calibrated; use a separate registered implementation')
        for j in positions:
            result[j]=result.get(j,0.0)+scale*group_credit[channel+'_advantages'][index]/len(positions)
    return {j:v for j,v in result.items() if abs(v)>1e-9}
