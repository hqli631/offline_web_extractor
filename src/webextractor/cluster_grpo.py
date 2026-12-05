"""Stage-six controlled HTML environment and bounded action proposals.

Exact source-generated labels are an oracle, never a live/human Judge. Real
webpages are evaluation-only. The neural policy scores all proposed JSON actions.
"""
from copy import deepcopy
import json
from lxml import html
from .cluster_episode import execute_page
from .search_policy import messages

DIMENSIONS=('completeness','cleanliness','structure','title','format')


def action(name,**params):return dict(action=name,params=params)


def proposals(state):
    """Same deterministic proposal vocabulary for frozen SFT and GRPO."""
    out=[action('stop_and_publish',decision='reject')]
    if state['validation'] is not None:
        if len(state['validation'])==3 and all(state['validation'].values()):
            out.append(action('stop_and_publish',decision='publish'))
        return out
    for rule in state['candidates']:
        out.append(action('select_container',container_xpath=rule['container_xpath']))
        out.append(action('revise_rule',rule=rule))
    if state['rule'] is not None:
        for rule in state['candidates']:
            for ex in rule['exclude_xpaths']:
                if ex not in state['rule']['exclude_xpaths']:out.append(action('add_exclusion',xpath=ex))
        for ex in state['rule']['exclude_xpaths']:out.append(action('remove_exclusion',xpath=ex))
        out.append(action('run_rule',tool='execute_reference'))
        if state['execution'] is not None:out.append(action('inspect_feedback'))
        if state.get('feedback',{} ) and state['feedback']['passed']:
            out.append(action('run_rule',tool='registry_validation'))
    unique={json.dumps(a,sort_keys=True,separators=(',',':')):a for a in out}
    return list(unique.values())


def make_task(index,split):
    """Six HTML pages per synthetic cluster, unique content across splits."""
    tags=('main','article');tag=tags[index%2];selector='//'+tag
    ex=['.//nav','.//footer'][:index%3]
    rule=dict(version=1,container_xpath=selector,exclude_xpaths=ex)
    pages=[];expected=[]
    for page in range(6):
        token=f'{split}_{index}_{page}'
        body=f'<h1>Guide {token}</h1><p>Introduction {token}.</p><h2>Result</h2><p>Complete result {token}.</p><pre>if ready:\n    print("{token}")</pre>'
        noise=''.join('<'+n[3:]+'><p>Unrelated promotion '+token+'</p></'+n[3:]+'>' for n in ex)
        source=f'<html><body><nav>Outside menu</nav><{tag}>{body}{noise}</{tag}></body></html>'.encode()
        pages.append(source);expected.append(execute_page(source,rule)['extraction'])
    initial=None
    defect=index%5
    if defect==1:initial=dict(version=1,container_xpath='//missing',exclude_xpaths=[])
    elif defect==2:initial=dict(rule,exclude_xpaths=ex+['.//p'])
    elif defect==3:initial=dict(version=1,container_xpath='//p',exclude_xpaths=[])
    elif defect==4:initial=dict(version=1,container_xpath='//section',exclude_xpaths=[])
    state=dict(candidates=[rule],rule=initial,execution=None,feedback=None,validation=None,steps_remaining=10,
               observation=dict(representative_count=2,paragraph_counts=[2,2]))
    return dict(id=f'{split}-{index}',split=split,pages=pages,expected=expected,state=state)


def quality(task,rule,indices):
    indices=tuple(indices);key=(json.dumps(rule,sort_keys=True),indices)
    cache=task.setdefault('_quality_cache',{})
    if key in cache:return deepcopy(cache[key])
    if rule is None:return dict(dimensions={k:0. for k in DIMENSIONS},robustness=0.,empty=1.,multiple=0.,over_deletion=1.,success=False)
    dimensions={k:[] for k in DIMENSIONS};empty=[];multiple=[];passed=[]
    for i in indices:
        row=execute_page(task['pages'][i],rule);pred=row['extraction'];gold=task['expected'][i]
        pb=pred.get('blocks',[]);gb=gold.get('blocks',[])
        pk=[(b['kind'],b['text']) for b in pb];gk=[(b['kind'],b['text']) for b in gb]
        coverage=sum(k in pk for k in gk)/len(gk)
        purity=sum(k in gk for k in pk)/len(pk) if pk else 0.
        dimensions['completeness'].append(coverage);dimensions['cleanliness'].append(purity)
        dimensions['structure'].append(float(pk==gk))
        dimensions['title'].append(float(pred.get('title')==gold.get('title')))
        dimensions['format'].append(float([k for k in pk if k[0]=='code']==[k for k in gk if k[0]=='code']))
        empty.append(float(not pb));multiple.append(float(row['status']=='rule_ambiguous'))
        passed.append(pk==gk and pred.get('title')==gold.get('title'))
    dims={k:sum(v)/len(v) for k,v in dimensions.items()}
    result=dict(dimensions=dims,robustness=sum(passed)/len(passed),empty=max(empty),multiple=max(multiple),
                over_deletion=1.-dims['completeness'],success=all(passed))
    cache[key]=result
    return deepcopy(result)


def reward(q,*,published,steps,output_tokens,invalid,regressions):
    """Frozen weights. Invalid/empty publication cannot win via length bonuses."""
    components={k:0.4*q['dimensions'][k] for k in DIMENSIONS}
    components.update(robustness=q['robustness'],publication=1. if published and q['success'] else -1.,
        steps=-.06*steps,tokens=-.0002*output_tokens,empty=-q['empty'],multiple=-q['multiple'],
        over_deletion=-q['over_deletion'],regression=-float(regressions),invalid=-.2*invalid)
    if published and not q['success']:components['unsafe_publication']=-5.
    return dict(value=sum(components.values()),components=components)


class SyntheticEpisode:
    def __init__(self,task):
        self.task=task;self.state=deepcopy(task['state']);self.trace=[];self.done=False;self.published=False
        self.invalid=0;self.regressions=0;self.output_tokens=0;self.best_quality=0.

    def step(self,a,tokens=0):
        before=deepcopy(self.state);s=self.state;n=a['action'];p=a['params'];error=None;obs=None
        if self.done:raise ValueError('Episode already terminated')
        try:
            if s['validation'] is not None and n!='stop_and_publish':raise ValueError('Holdout consumed')
            if n=='select_container':s.update(rule=dict(version=1,container_xpath=p['container_xpath'],exclude_xpaths=[]),execution=None,feedback=None,validation=None)
            elif n in ('revise_rule','add_exclusion','remove_exclusion'):
                if n=='revise_rule':r=deepcopy(p['rule'])
                else:
                    if s['rule'] is None:raise ValueError('No rule')
                    r=deepcopy(s['rule'])
                    if n=='add_exclusion':
                        if p['xpath'] in r['exclude_xpaths']:raise ValueError('Duplicate exclusion')
                        r['exclude_xpaths'].append(p['xpath'])
                    else:r['exclude_xpaths'].remove(p['xpath'])
                # Executed in lxml by quality, without mutating page data.
                s.update(rule=r,execution=None,feedback=None,validation=None)
            elif n=='run_rule':
                if s['rule'] is None:raise ValueError('No rule')
                if p['tool']=='execute_reference':
                    q=quality(self.task,s['rule'],range(2));obs=q
                    current=sum(q['dimensions'].values())/5
                    if current+1e-9<self.best_quality:self.regressions+=1
                    self.best_quality=max(self.best_quality,current)
                    s['execution']=dict(passed=q['success'],status='ok' if q['success'] else 'quality_fail');s['feedback']=None
                elif p['tool']=='registry_validation':
                    if not s['feedback'] or not s['feedback']['passed']:raise ValueError('Reference feedback gate required')
                    s['validation']={name:quality(self.task,s['rule'],range(i,i+2))['success'] for name,i in [('reference',0),('development',2),('holdout',4)]}
                    obs=deepcopy(s['validation'])
                else:raise ValueError('Unknown tool')
            elif n=='inspect_feedback':
                if s['execution'] is None:raise ValueError('No execution')
                desired=s['candidates'][0];r=s['rule'];extra=[x for x in r['exclude_xpaths'] if x not in desired['exclude_xpaths']]
                repair=action('remove_exclusion',xpath=extra[-1]) if extra and r['container_xpath']==desired['container_xpath'] else action('revise_rule',rule=desired)
                s['feedback']=dict(passed=s['execution']['passed'],repair=None if s['execution']['passed'] else repair)
            elif n=='stop_and_publish':
                if p['decision']=='publish':
                    if not s['validation'] or not all(s['validation'].values()):raise ValueError('Three gates required')
                    self.published=True
                elif p['decision']!='reject':raise ValueError('Invalid decision')
                self.done=True
            else:raise ValueError('Unknown action')
        except (ValueError,KeyError,TypeError) as e:error=str(e);self.invalid+=1
        self.output_tokens+=tokens;s['steps_remaining']-=1
        self.trace.append(dict(state=before,action=a,observation=obs,error=error,output_tokens=tokens))
        if s['steps_remaining']<=0:self.done=True

    def result(self):
        q=quality(self.task,self.state['rule'],range(6))
        r=reward(q,published=self.published,steps=len(self.trace),output_tokens=self.output_tokens,invalid=self.invalid,regressions=self.regressions)
        return dict(task_id=self.task['id'],published=self.published,search_steps=len(self.trace),quality=q,reward=r,
                    invalid_actions=self.invalid,output_tokens=self.output_tokens,regressions=self.regressions,trace=self.trace)
