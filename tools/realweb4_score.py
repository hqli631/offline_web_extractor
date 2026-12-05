"""Strict continuous rubric score; exact page pass rate stays separate."""
import math
from collections import Counter
from difflib import SequenceMatcher
from src.webextractor.cluster_reward_v2 import document_quality as legacy,DIMENSIONS,_structure
VERSION='strict-rubrics-v4.1'
WEIGHTS=dict(completeness=.35,cleanliness=.30,structure=.20,title=.075,format=.075)
def document_quality(pred,gold,*,match_count=1,runtime_error=False):
    q=legacy(pred,gold,match_count=match_count,runtime_error=runtime_error)
    pb,gb=pred['blocks'],gold['blocks'];pc=Counter((b['kind'],b['text']) for b in pb);gc=Counter((b['kind'],b['text']) for b in gb)
    weights={k:max(1,len(k[1])) for k in pc.keys()|gc.keys()};common=pc&gc
    rec=sum(common[k]*weights[k] for k in common)/max(1,sum(gc[k]*weights[k] for k in gc))
    prec=sum(common[k]*weights[k] for k in common)/max(1,sum(pc[k]*weights[k] for k in pc))
    completeness=min(rec,q['dimensions']['completeness']);cleanliness=min(prec,q['dimensions']['cleanliness'])
    pk=[(b['kind'],b['text'],_structure(b)) for b in pb];gk=[(b['kind'],b['text'],_structure(b)) for b in gb]
    ordered=sum(m.size for m in SequenceMatcher(None,gk,pk,autojunk=False).get_matching_blocks())/max(1,len(gk),len(pk))
    title=SequenceMatcher(None,gold['title'],pred['title'],autojunk=False).ratio() if gold['title'] or pred['title'] else 1.
    codes=lambda bs:[b['text'] for b in bs if b['kind']=='code']
    gcodes,pcodes=codes(gb),codes(pb)
    formatting=1. if gcodes==pcodes else SequenceMatcher(None,chr(10).join(gcodes),chr(10).join(pcodes),autojunk=False).ratio()
    dims=dict(completeness=completeness,cleanliness=cleanliness,structure=ordered,title=title,format=formatting)
    score=100*math.prod(max(0,v)**WEIGHTS[k] for k,v in dims.items())**2;caps=[]
    if completeness<.95:caps.append(60.)
    if completeness<.80:caps.append(30.)
    if cleanliness<.98:caps.append(60.)
    if cleanliness<.90:caps.append(30.)
    if ordered<.95:caps.append(60.)
    if gold['title']!=pred['title']:caps.append(75. if title>=.8 else 40.)
    if gcodes!=pcodes:caps.append(50.)
    if match_count!=1 or runtime_error or not pb:score=0.
    if caps:score=min(score,*caps)
    q.update(version=VERSION,dimensions=dims,score100=score,quality_caps=caps,over_deletion=1-completeness)
    return q
def reward(q,*,published,steps,output_tokens,invalid,regressions):
    score=q.get('score100',100*sum(q['dimensions'].values())/5)/100
    components=dict(quality=2*score,robustness=2*q['robustness'],publication=6. if published and q['success'] else -1.,steps=-.08*max(0,steps-5) if published and q['success'] else 0.,tokens=0.,empty=-2*q['empty'],multiple=-2*q['multiple'],over_deletion=-3*q['over_deletion'],regression=-2*regressions,invalid=-invalid,runtime_error=-2*q.get('runtime_error',0),no_match=-2*q.get('no_match',0))
    if published and not q['success']:components['unsafe_publication']=-12.
    return dict(version=VERSION,value=sum(components.values()),components=components,qualification='executable Teacher silver, not human semantic gold')
def episode_score(row):
    if not row['published']:return 0.
    s=row['quality'].get('score100',0.)
    return max(0,s-30) if row['unsafe_publication'] else s
def model_score(row):
    """70% executed output quality,30% delivered quality; penalize harmful actions."""
    observations=[s.get('tool_observation') for s in row['trace'] if s['action']['action']=='run_rule' and s['action']['params'].get('tool')=='execute_reference']
    executed=next((q['score100'] for q in reversed(observations) if isinstance(q,dict) and 'score100' in q),0.)
    delivered=episode_score(row)
    return max(0,.7*executed+.3*delivered-30*int(row['unsafe_publication'])-min(10,2*row['invalid_actions']))
