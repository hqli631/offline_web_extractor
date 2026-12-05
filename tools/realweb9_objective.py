"""Pure offline reward/credit helpers; no GPU launch or hidden evaluation inputs."""
import math

def standardize(values):
    if not values:return []
    if not all(math.isfinite(v) for v in values):raise ValueError('Nonfinite reward')
    mean=sum(values)/len(values)
    std=math.sqrt(sum((v-mean)**2 for v in values)/len(values))
    return [(v-mean)/(std+1e-6) for v in values]

def quality_value(result):
    if not result['quality_observed']:return -.5-.25*result['invalid_actions']
    q=result['quality']
    return q['score100']/100-q['severe_rate']-.75*result['unsafe_publication']-.25*result['invalid_actions']

def group_credit(results,anchors):
    """Comparable on-policy members only; do not force a teacher rollout into GRPO.

    Quality credit applies to selection/repair decisions. Efficiency applies only
    to stop/continue choices when ALL compared trajectories preserve anchor quality.
    Mixed-quality groups receive no efficiency credit, avoiding a bad-result bonus.
    """
    if not results or len(results)!=len(anchors):raise ValueError('Unpaired anchors')
    qualities=[r['quality']['score100'] if r['quality_observed'] else 0. for r in results]
    qvalues=[quality_value(r) for r in results]
    qactive=max(qvalues)-min(qvalues)>=.01
    eligible=all(r['quality_observed'] and a['quality_observed']
        and r['quality']['score100']>=a['quality']['score100']-.5
        and r['quality']['severe_rate']<=a['quality']['severe_rate']
        and not r['unsafe_publication'] and not r['invalid_actions'] for r,a in zip(results,anchors))
    steps=[r['search_steps'] for r in results]
    comparable=max(qualities)-min(qualities)<=.5
    eactive=eligible and comparable and max(steps)>min(steps)
    efficiency=[max(-.3,-.05*(s-min(steps))) for s in steps] if eactive else [0.]*len(results)
    return dict(quality_values=qvalues,quality_advantages=standardize(qvalues) if qactive else [0.]*len(results),
        efficiency_values=efficiency,efficiency_advantages=standardize(efficiency) if eactive else [0.]*len(results),
        quality_active=qactive,efficiency_active=eactive,update=qactive or eactive)

def eligible_decisions(decisions,kind):
    if kind not in ('quality','efficiency'):raise ValueError('Unknown credit kind')
    selected=[]
    for i,d in enumerate(decisions):
        if len(d['options'])<2:continue
        names={x['action'] for x in d['options']}
        edits={'select_container','revise_rule','add_exclusion','remove_exclusion'}
        if kind=='quality' and names&edits:selected.append(i)
        if kind=='efficiency' and 'stop_and_publish' in names:selected.append(i)
    return selected

def decision_weights(decisions,kind):
    selected=eligible_decisions(decisions,kind)
    return {i:1/len(selected) for i in selected}

def sft_bucket_weights(rows):
    """Equal aggregate weight per bucket without copying initial states."""
    from collections import Counter
    counts=Counter(r['bucket'] for r in rows)
    return {name:len(rows)/(len(counts)*count) for name,count in counts.items()}

def sft_checkpoint_eligible(stats,base):
    return (stats['score100']>=base['score100']-.5
        and stats['page_coverage']>=base['page_coverage']-.02
        and stats['severe_rate']<=base['severe_rate']
        and stats['unsafe_publications']<=base['unsafe_publications'])
