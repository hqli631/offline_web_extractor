"""Continuous quality, coverage gates and representative-only feedback."""
import math,json,hashlib,re
from collections import Counter
from copy import deepcopy
from pathlib import Path
from difflib import SequenceMatcher
from tools import realweb6_runtime as legacy
from tools import realweb4_env as env
from tools import realweb5_common as common
WEIGHTS=dict(completeness=.35,cleanliness=.30,structure=.20,title=.075,format=.075)
PAGE_THRESHOLDS=dict(completeness=.90,cleanliness=.95,structure=.85,title=.80,format=.80)
CLUSTER_COVERAGE=.90
def page_score(pred,gold,**kw):
    p,g=legacy.normalized(pred),legacy.normalized(gold)
    tokens=lambda d:re.findall(r'\w+|[^\w\s]',' '.join(b['text'] for b in d['blocks']),flags=re.UNICODE)
    pt,gt=tokens(p),tokens(g);common=sum((Counter(pt)&Counter(gt)).values())
    completeness=common/max(1,len(gt));purity=common/max(1,len(pt))
    # Long repetitive documents otherwise make Python matching quadratic.
    ordered=1. if pt==gt and gt else sum(x.size for x in SequenceMatcher(None,gt,pt,autojunk=max(len(pt),len(gt))>5000).get_matching_blocks())/max(1,len(pt),len(gt))
    important=lambda d:[(b['kind'],b['text'],b.get('heading_level'),b.get('list_type'),b.get('depth',0),b.get('ordinal')) for b in d['blocks'] if b['kind'] not in ('paragraph','quote')]
    pi,gi=important(p),important(g)
    typed=1. if pi==gi else sum(x.size for x in SequenceMatcher(None,gi,pi,autojunk=False).get_matching_blocks())/max(1,len(pi),len(gi))
    title=SequenceMatcher(None,g['title'].rstrip('¶').strip(),p['title'].rstrip('¶').strip(),autojunk=False).ratio() if p['title'] or g['title'] else 1.
    code=lambda d:'\n'.join(b['text'] for b in d['blocks'] if b['kind']=='code')
    pc,gc=code(p),code(g)
    fmt=1. if pc==gc else SequenceMatcher(None,gc,pc,autojunk=max(len(pc),len(gc))>10000).ratio()
    invalid=kw.get('match_count',1)!=1 or kw.get('runtime_error',False) or not p['blocks']
    dims=dict(completeness=completeness,cleanliness=purity,structure=min(ordered,typed),title=title,format=fmt)
    q=dict(dimensions=dims,over_deletion=1-completeness,empty=float(not p['blocks']),multiple=float(kw.get('match_count',1)>1),runtime_error=float(kw.get('runtime_error',False)),no_match=float(kw.get('match_count',1)==0))
    q['score100']=0. if invalid else 100*sum(WEIGHTS[k]*dims[k] for k in WEIGHTS)
    q['success']=not invalid and all(dims[k]>=v for k,v in PAGE_THRESHOLDS.items())
    q['severe']=bool(invalid or dims['completeness']<.5 or dims['cleanliness']<.7 or (gc and dims['format']<.5))
    q['version']='v8-continuous-page-coverage';q['quality_caps']=[]
    return q
def aggregate(rows):
    if not rows:raise ValueError('No pages')
    n=len(rows);scores=sorted(r['score100'] for r in rows);p10=scores[max(0,math.ceil(.1*n)-1)]
    coverage=sum(r['success'] for r in rows)/n;severe=sum(r['severe'] for r in rows)/n
    return dict(dimensions={k:sum(r['dimensions'][k] for r in rows)/n for k in WEIGHTS},score100=.8*sum(scores)/n+.2*p10,
        page_mean_score100=sum(scores)/n,p10_score100=p10,robustness=coverage,coverage_rate=coverage,severe_rate=severe,
        success=coverage>=CLUSTER_COVERAGE and severe<=.05,over_deletion=sum(r['over_deletion'] for r in rows)/n,
        **{k:max(r[k] for r in rows) for k in ('empty','multiple','runtime_error','no_match')},
        page_scores=scores,page_count=n,qualified_pages=sum(r['success'] for r in rows),severe_pages=sum(r['severe'] for r in rows))
def quality(task,rule,indices=None):
    chosen=list(range(len(task['pages']))) if indices is None else list(indices)
    key=(env.rulekey(rule),tuple(chosen));cache=task.setdefault('_cache8',{})
    if key in cache:return deepcopy(cache[key])
    for x in task.get('quality8',[]):
        if x['indices']==chosen and env.rulekey(x['rule'])==key[0]:return deepcopy(x['quality'])
    rows=[env.page_quality(Path(task['pages'][i]['local_path']).read_bytes(),rule,task['pages'][i]['silver']) for i in chosen]
    q=aggregate(rows);cache[key]=q;return deepcopy(q)
def score_row(row):
    return row['quality']['score100'] if row['quality_observed'] else 0.
def proposals(s):
    # Identical tool interface for base, SFT and GRPO; no answer-dependent filter.
    out=env.proposals(s)
    if s['validation'] is not None:return out
    if s['execution'] is None:
        return [a for a in out if a['action']!='stop_and_publish']
    if s['feedback'] is None:return [env.action('inspect_feedback')]
    return out
class Episode(env.Episode):
    def step(self,a,tokens=0):
        if a['action']=='run_rule' and a['params'].get('tool')=='registry_validation':
            # All-page assessment is withheld until the episode ends.
            s=self.state;before=deepcopy(s);error=None;obs=None
            if not s['feedback'] or not s['feedback']['passed']:error='feedback required';self.invalid+=1
            else:
                q=quality(self.task,s['rule'],self.task['reference_indices'])
                s['validation']=dict(reference=q['success'],representative_consistency=q['success']);obs=deepcopy(s['validation'])
            s['steps_remaining']-=1;self.tokens+=tokens;self.trace.append(dict(state=before,action=a,tool_observation=obs,error=error,output_tokens=tokens))
            if s['steps_remaining']<=0:self.done=True
        else:super().step(a,tokens)
    def result(self):
        q=quality(self.task,self.state['rule'])
        executed=[x for x in self.trace if x['action']['action']=='run_rule' and x['action']['params'].get('tool')=='execute_reference' and x['error'] is None and x['state']['rule']==self.state['rule']]
        observed=bool(executed)
        if not observed:
            q=deepcopy(q);q['score100']=0.;q['coverage_rate']=q['robustness']=0.;q['success']=False
        steps=len(self.trace);initial=self.task.get('initial_score8',0.)
        # Terminal potential improvement: one payment, no repeated edit bonuses.
        components=dict(quality=4*q['score100']/100 if observed else 0.,coverage=2*q['coverage_rate'] if observed else 0.,
            improvement=.5*(q['score100']-initial)/100 if observed else 0.,
            steps=-.02*steps*max(0.,(q['score100']-60)/40)*q['coverage_rate'] if observed else 0.,tokens=-.0002*self.tokens,
            invalid=-self.invalid,severe=-4*q['severe_rate'] if observed else -2.,unexecuted=-2. if not observed else 0.,
            publication=.5 if self.published and q['success'] else -.5 if q['success'] and not self.published else 0.)
        if self.published and not q['success']:components['unsafe_publication']=-3.
        reward=dict(value=sum(components.values()),components=components,version='v8-continuous-quality-first',qualification='Teacher per-page silver; not human gold')
        return dict(task_id=self.task['id'],cluster_id=self.task['cluster_id'],published=self.published,success=self.published and q['success'],
            search_steps=steps,quality=q,reward=reward,invalid_actions=self.invalid,output_tokens=self.tokens,
            unsafe_publication=self.published and not q['success'],rule=self.state['rule'],trace=self.trace,quality_observed=observed)
def configure(root):
    w=legacy.configure(root)
    env.document_quality=page_score;env.quality=quality;w.quality=quality
    common.Episode=Episode;w.Episode=Episode;common.proposals=proposals
    # No reward or scoring in prompt; no task-specific correct-action hints.
    w.metrics=metrics
    return w
def metrics(name,rows,full):
    n=max(1,len(rows));steps=sorted(r['search_steps'] for r in rows);ok=[r for r in rows if r['quality_observed'] and r['quality']['success']]
    return dict(method=name,score100=sum(score_row(r) for r in rows)/n,
        page_coverage=sum(r['quality']['coverage_rate'] for r in rows)/n,severe_rate=sum(r['quality']['severe_rate'] for r in rows)/n,
        mean_steps=sum(steps)/n,p95_steps=steps[math.ceil(.95*len(steps))-1] if steps else None,
        successful_mean_steps=sum(r['search_steps'] for r in ok)/len(ok) if ok else None,
        successes=sum(r['success'] for r in rows),success_rate=sum(r['success'] for r in rows)/full,
        scored_clusters=len(rows),fixed_clusters=full,unsafe_publications=sum(r['unsafe_publication'] for r in rows),
        fallback_rate=sum(not r['published'] for r in rows)/n,execution_rate=sum(r['quality_observed'] for r in rows)/n,
        invalid_actions=sum(r['invalid_actions'] for r in rows),input_tokens=sum(r.get('input_tokens',0) for r in rows),
        action_tokens=sum(r.get('action_tokens',0) for r in rows),evaluation_seconds=sum(r.get('elapsed_seconds',0) for r in rows))
