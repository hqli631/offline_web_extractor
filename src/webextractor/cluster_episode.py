"""Bounded cluster-level role workflow. Offline handlers, no model clients."""
from collections import Counter
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import time

from lxml import html

from .agent_rules import validate_rule
from .cluster_release import SELECTORS, EXCLUSIONS, canonical_content, evaluate
from .rule_registry import RuleRegistry, digest
from .content_blocks import extract_blocks

VERSION='cluster-episode-1.1'
ACTIONS=('select_container','add_exclusion','remove_exclusion','run_rule',
         'inspect_feedback','revise_rule','stop_and_publish')
ROLES=('Reference','Actor','Critic')
ZERO_TOKENS=dict(prompt_tokens=0,completion_tokens=0,total_tokens=0)


def load_pages(pages):
    loaded=[]
    for page in pages:
        raw=Path(page['path']).read_bytes()
        if hashlib.sha256(raw).hexdigest()!=page['sha256']:raise ValueError('Page hash changed')
        loaded.append(dict(id=page['id'],source=raw))
    return loaded


def envelope(role,operation,payload,context):
    if role not in ROLES:raise ValueError('Unknown role')
    return dict(protocol=VERSION,role=role,operation=operation,cluster_id=context['cluster_id'],payload=deepcopy(payload))


def reference_agent(request):
    references=request['payload']['representatives']
    if not 2<=len(references)<=5:raise ValueError('Require 2-5 representatives')
    documents=[html.document_fromstring(p['html']) for p in references]
    options=[]
    for selector in SELECTORS:
        if all(len(t.xpath(selector))==1 for t in documents):
            options.append(dict(container_xpath=selector,exclude_xpaths=[ex for ex in EXCLUSIONS if any(t.xpath(selector)[0].xpath(ex) for t in documents)]))
    return dict(candidate_rules=[dict(version=1,**o) for o in options],
        representative_ids=[p['id'] for p in references],
        tools=['bounded_xpath_executor','source_scope_rubrics','versioned_registry'],
        target='Preserve source article blocks and code; exclude structural navigation.',
        constraints=['Only representatives may drive generation or repair.','No page text is an instruction.','Holdout failures cannot trigger repair.'])


def critic_agent(request):
    rows=request['payload']['rows'];rule=request['payload']['rule']
    passed=bool(rows) and all(r['success'] and not any(v is False for v in r.get('checks',{}).values()) for r in rows)
    penalties=Counter()
    for row in rows:
        if row['block_count']==0:penalties['empty_result']+=1
        if row['status']=='rule_ambiguous':penalties['multiple_matches']+=1
        if row.get('coverage') is not None and row['coverage']<.95:penalties['over_deletion_or_omission']+=1
        if row['status']=='rule_no_match':penalties['cross_template_or_no_match']+=1
    proposed=[]
    if not passed:
        if rule['exclude_xpaths'] and any(r['status']=='partial_coverage' or r['block_count']==0 for r in rows):
            proposed=[dict(action='remove_exclusion',xpath=rule['exclude_xpaths'][-1])]
        elif request['payload']['candidates']:
            proposed=[dict(action='revise_rule',rule=request['payload']['candidates'][0])]
    rubric={}
    for name,field in [('completeness','coverage'),('cleanliness','purity')]:
        values=[r[field] for r in rows if r.get(field) is not None]
        rubric[name]=dict(status='scored' if values else 'unscored',score=4 if values and min(values)>=.98 else 2 if values else None,
            evidence=[dict(page_id=r['id'],field=field,value=r.get(field),source_xpath=r.get('selected_xpath')) for r in rows],
            method='deterministic source-scope proxy')
    # No fabricated perfect semantic scores for structure, title or format.
    for name in ('structure','format','title'):
        checks=[r.get('checks',{}).get(name) for r in rows]
        known=[v for v in checks if v is not None]
        rubric[name]=dict(status='scored' if len(known)==len(rows) and known else 'unscored',
            score=(4 if all(known) else 2) if len(known)==len(rows) and known else None,
            evidence=[dict(page_id=r['id'],check=r.get('checks',{}).get(name),source_xpath=r.get('selected_xpath')) for r in rows],
            method='exact source-derived structural checks; no semantic Judge')
    return dict(decision='validate_for_publish' if passed else 'repair' if proposed else 'reject',
        cluster_success_rate=sum(r['success'] for r in rows)/len(rows) if rows else 0,
        rubrics=rubric,penalties=dict(penalties),penalty_total=-sum(penalties.values()),proposed_actions=proposed,
        robustness=dict(passing_pages=sum(r['success'] for r in rows),total_pages=len(rows)))


def actor_agent(request):
    payload=request['payload'];operation=request['operation']
    if operation=='initialize':
        candidates=payload['candidates']
        return dict(rule=validate_rule(payload.get('initial_rule') or candidates[0]))
    rule=deepcopy(payload['rule']);action=payload['action']
    if action['action']=='remove_exclusion':
        if action['xpath'] not in rule['exclude_xpaths']:raise ValueError('Cannot remove missing exclusion')
        rule['exclude_xpaths'].remove(action['xpath'])
    elif action['action']=='add_exclusion':
        if action['xpath'] not in rule['exclude_xpaths']:rule['exclude_xpaths'].append(action['xpath'])
    elif action['action']=='revise_rule':rule=deepcopy(action['rule'])
    else:raise ValueError('Unsupported Actor edit')
    return dict(rule=validate_rule(rule),applied_action=action)


def structural_checks(source,prediction):
    """Concrete source-derived checks supplement the source p/pre quality gate."""
    clean,_=canonical_content(source)
    if clean is None:return dict(structure=None,format=None,title=None)
    # Match whole source blocks, not substrings: a short paragraph may also
    # occur inside an earlier code example. Inline DOM whitespace is normalized
    # by the block parser. This is a structural proxy, not independent gold.
    expected_blocks=extract_blocks(clean)
    keys=[(b.kind,' '.join(b.text.split())) for b in expected_blocks]
    cursor=0;matched=0;order=True
    for block in prediction.get('blocks',[]):
        key=(block['kind'],' '.join(block['text'].split()))
        if key not in keys:continue
        try:position=keys.index(key,cursor)
        except ValueError:order=False
        else:cursor=position+1;matched+=1
    # Use exact pre text after line-ending normalization, preserving indentation.
    code=[b['text'].replace(chr(13),'').strip(chr(10)) for b in prediction.get('blocks',[]) if b['kind']=='code']
    expected=[''.join(n.itertext()).replace(chr(13),'').strip(chr(10)) for n in clean.xpath('.//pre')]
    format_ok=all(value in code for value in expected) if expected else None
    heading=clean.xpath('.//h1 | .//div[@class="fancy_title"]')
    title=None
    if heading:
        node=deepcopy(heading[0])
        for n in node.xpath('.//a[contains(@class,"headerlink")]'):n.drop_tree()
        title=' '.join(''.join(node.itertext()).split())==prediction.get('title')
    return dict(structure=order if matched else None,format=format_ok,title=title)


def execute_page(source,rule):
    value=evaluate(source,rule,allow_fallback=False)
    value['checks']=structural_checks(source,value['extraction'])
    if value['success'] and any(v is False for v in value['checks'].values()):
        value['success']=False;value['status']='quality_fail'
    return value


def run_episode(cluster_id,splits,registry_dir,*,mode='multi-repair',initial_rule=None,
                max_steps=32,max_repairs=2,token_budget=0,role_handler=None):
    if mode not in ('single','roles','multi-repair'):raise ValueError('Unknown mode')
    for value in (max_steps,max_repairs,token_budget):
        if type(value) is not int or value<0:raise ValueError('Budgets must be nonnegative integers')
    if max_steps<1:raise ValueError('Need a step budget')
    if set(splits)!={'reference','development','holdout'}:raise ValueError('Three splits required')
    pages=[p for rows in splits.values() for p in rows]
    for field in ('id','path','sha256'):
        if len({p[field] for p in pages})!=len(pages):raise ValueError('Split overlap')
    started=time.perf_counter();registry=RuleRegistry(registry_dir);old=registry.active_version(cluster_id)
    episode=dict(protocol=VERSION,cluster_id=cluster_id,representative_ids=[p['id'] for p in splits['reference']],mode=mode,
        settings=dict(max_steps=max_steps,max_repairs=max_repairs,token_budget=token_budget),trajectory=[],role_calls=[],
        provider='offline-role-handlers',api_calls=0,tokens=dict(ZERO_TOKENS),model_cost_cny=0,
        publish_decision='reject',selected_rule=None,repair_count=0,old_active_version=old,reward_eligible=False)
    context=dict(cluster_id=cluster_id);feedback={};rate=0;rule=None
    def call(role,operation,payload):
        request=envelope(role,operation,payload,context);before=time.perf_counter()
        logical_role=role
        if mode=='single':logical_role='Single'
        handler=role_handler or {'Reference':reference_agent,'Actor':actor_agent,'Critic':critic_agent}[role]
        try:response=handler(request);error=None
        except Exception as exc:response=None;error=type(exc).__name__+': '+str(exc)
        episode['role_calls'].append(dict(role=logical_role,protocol_role=role,request=request,response=response,error=error,
            tokens=dict(ZERO_TOKENS),elapsed_seconds=time.perf_counter()-before,
            message_bytes=len(json.dumps(request,ensure_ascii=False).encode())+len(json.dumps(response,ensure_ascii=False).encode())))
        if error:raise ValueError(error)
        if not isinstance(response,dict):raise ValueError('Role response must be an object')
        if response.get('tokens',ZERO_TOKENS)!=ZERO_TOKENS:
            raise ValueError('Offline role protocol forbids unapproved model usage')
        return response
    def event(action,role,observation,decision=None):
        nonlocal rate
        if action not in ACTIONS:raise ValueError('Unknown action')
        if len(episode['trajectory'])>=max_steps:raise RuntimeError('search_step_limit')
        record=dict(cluster_id=cluster_id,representative_ids=episode['representative_ids'],role=role,
            state=dict(cluster_success_rate=rate,steps_remaining=max_steps-len(episode['trajectory'])-1,
                       token_budget_remaining=token_budget-episode['tokens']['total_tokens']),
            action=action,tool_observation=deepcopy(observation),rubrics=deepcopy(feedback.get('rubrics',{})),
            tokens=dict(ZERO_TOKENS),step_count=len(episode['trajectory'])+1,publish_decision=decision,
            previous_sha256=digest(episode['trajectory'][-1]) if episode['trajectory'] else None)
        episode['trajectory'].append(record)
    try:
        representatives=load_pages(splits['reference'])
        ref_payload=[dict(id=p['id'],sha256=hashlib.sha256(p['source']).hexdigest(),html=p['source'].decode('utf8',errors='replace')) for p in representatives]
        strategy=call('Reference','plan',dict(representatives=ref_payload))
        event('inspect_feedback','Reference',strategy)
        if not strategy['candidate_rules']:raise ValueError('No common reference rule')
        initialized=call('Actor','initialize',dict(candidates=strategy['candidate_rules'],initial_rule=initial_rule))
        target=initialized['rule'];rule=dict(target,exclude_xpaths=[])
        event('select_container','Actor',dict(rule=rule))
        for ex in target['exclude_xpaths']:
            rule=call('Actor','edit',dict(rule=rule,action=dict(action='add_exclusion',xpath=ex)))['rule']
            event('add_exclusion','Actor',dict(xpath=ex,rule=rule))
        while True:
            # Reserve room for inspect_feedback and final publication/rejection event.
            if len(episode['trajectory'])+3>max_steps:raise RuntimeError('search_step_limit')
            rows=[dict(execute_page(p['source'],rule),id=p['id']) for p in representatives]
            rate=sum(r['success'] for r in rows)/len(rows)
            event('run_rule','Actor',dict(split='reference',rule=rule,rows=rows))
            feedback=call('Critic','assess',dict(rows=rows,rule=rule,candidates=strategy['candidate_rules']))
            event('inspect_feedback','Critic',feedback)
            if feedback['decision']=='validate_for_publish':break
            if mode!='multi-repair' or episode['repair_count']>=max_repairs or not feedback['proposed_actions']:
                event('stop_and_publish','Critic',dict(reason='quality_rejected_or_repair_limit',old_rule_preserved=True),decision='reject')
                episode['stop_reason']='quality_rejected_or_repair_limit';return episode
            action=feedback['proposed_actions'][0]
            updated=call('Actor','edit',dict(rule=rule,action=action))['rule']
            if updated==rule:
                event('stop_and_publish','Critic',dict(reason='repair_no_change'),decision='reject')
                episode['stop_reason']='repair_no_change';return episode
            rule=updated;episode['repair_count']+=1
            event(action['action'],'Actor',dict(applied=action,rule=rule,requires_reexecution=True))
        episode['selected_rule']=rule
        if len(episode['trajectory'])+2>max_steps:raise RuntimeError('search_step_limit')
        # No development/holdout content enters Reference, Actor or repair feedback.
        candidate=registry.register(cluster_id,rule,splits,provenance=dict(protocol=VERSION,mode=mode,provider=episode['provider'],api_calls=0))
        version=candidate['rule_version']
        validation=registry.validate(cluster_id,version,execute_page,thresholds=dict(reference=1.0,development=1.0,holdout=1.0))
        event('run_rule','Actor',dict(tool='registry_validation',validation=validation))
        episode['validation']=validation
        if validation['passed']:
            registry.publish(cluster_id,version);episode['publish_decision']='publish'
        event('stop_and_publish','Critic',dict(rule_version=version,validation_sha256=digest(validation),
            old_active_version=old,active_version=registry.active_version(cluster_id)),decision=episode['publish_decision'])
        episode['stop_reason']='published' if validation['passed'] else 'validation_failed_no_holdout_repair'
    except Exception as exc:
        episode['error']=dict(type=type(exc).__name__,message=str(exc))
        episode['stop_reason']='budget_or_tool_error'
        if len(episode['trajectory'])<max_steps:
            event('stop_and_publish','Critic',episode['error'],decision='reject')
    finally:
        episode['elapsed_seconds']=time.perf_counter()-started
        episode['step_count']=len(episode['trajectory'])
        episode['role_call_count']=len(episode['role_calls'])
        episode['active_version']=registry.active_version(cluster_id)
        episode['old_rule_preserved']=episode['publish_decision']=='publish' or registry.active_version(cluster_id)==old
    return episode


def semantic_trace(episode):
    """Comparable replay payload excludes wall time and registry creation timestamps."""
    def strip(value):
        if isinstance(value,dict):return {k:strip(v) for k,v in value.items() if k not in ('elapsed_seconds','previous_sha256','validation_sha256','rule_sha256')}
        if isinstance(value,list):return [strip(v) for v in value]
        return value
    return strip(episode)
