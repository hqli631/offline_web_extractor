"""Separate quality/publication/quality-guarded efficiency categorical GRPO."""
import math

def normalized(values,indices=None):
    out=[0.]*len(values);ids=list(range(len(values))) if indices is None else list(indices)
    if len(ids)<2:return out
    mean=sum(values[i] for i in ids)/len(ids)
    std=math.sqrt(sum((values[i]-mean)**2 for i in ids)/len(ids))
    if std<1e-8:return out
    for i in ids:out[i]=max(-2.,min(2.,(values[i]-mean)/max(.1,std)))
    return out

def publication_value(r):
    if r['unsafe_publication']:return -1.
    if r['published']:return 1. if r['quality_observed'] and r['quality']['success'] else -1.
    return -.25 if r['quality_observed'] and r['quality']['success'] else .25

def credit(rs,anchor):
    q=[r['quality']['score100']/100-r['quality']['severe_rate']-.25*r['invalid_actions'] if r['quality_observed'] else -.5 for r in rs]
    pub=[publication_value(r) for r in rs]
    eligible=[i for i,r in enumerate(rs) if r['quality_observed'] and anchor['quality_observed']
        and r['quality']['score100']>=anchor['quality']['score100']-.5
        and r['quality']['severe_rate']<=anchor['quality']['severe_rate']
        and not r['unsafe_publication'] and not r['invalid_actions']]
    # Largest deterministic equivalence window; never compare incomparable failures.
    subsets=[[j for j in eligible if rs[i]['quality']['score100']<=rs[j]['quality']['score100']<=rs[i]['quality']['score100']+.5] for i in eligible]
    ids=max(subsets,key=lambda x:(len(x),-min(x)),default=[])
    eff=[0.]*len(rs)
    if len(ids)>=2:
        low=min(rs[i]['search_steps'] for i in ids)
        for i in ids:eff[i]=-.05*(rs[i]['search_steps']-low)
    qa=normalized(q) if max(q)-min(q)>=.01 else [0.]*len(rs)
    pa=normalized(pub);ea=normalized(eff,ids)
    return dict(quality_values=q,publication_values=pub,efficiency_values=eff,
        quality_advantages=qa,publication_advantages=pa,efficiency_advantages=ea,
        quality_active=any(qa),publication_active=any(pa),efficiency_active=any(ea),efficiency_members=ids)

def terms(ds,c,index):
    out={}
    for kind,key,scale in [('quality','quality_advantages',1.),('publication','publication_advantages',.5),('efficiency','efficiency_advantages',.2)]:
        ids=[]
        for j,d in enumerate(ds):
            if len(d['options'])<2:continue
            names={a['action'] for a in d['options']}
            if kind=='quality' and names&{'revise_rule','select_container','add_exclusion','remove_exclusion'}:ids.append(j)
            if kind in ('publication','efficiency') and 'stop_and_publish' in names:ids.append(j)
        for j in ids:out[j]=out.get(j,0.)+scale*c[key][index]/len(ids)
    return {j:v for j,v in out.items() if abs(v)>1e-9}
