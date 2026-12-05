"""Teacher-direct scoring with explicit text/structure normalization, shared by all policies."""
import re,math
from collections import Counter
from difflib import SequenceMatcher
from copy import deepcopy
from tools import realweb4_env as env
from tools import realweb5_worker as worker
from tools import realweb5_grpo as grpo
from src.webextractor.cluster_reward_v2 import document_quality as strict
_execute_original=env.execute
_quality_original=env.quality
_metrics_original=worker.metrics
_rollout_original=worker.rollout

def cached_quality(task,rule,indices=None):
    from tools.realweb4_env import rulekey
    if task.get('quality_precomputed'):
        from pathlib import Path
        from hashlib import sha256
        if task.get('quality_runtime_sha256')!=sha256(Path(__file__).read_bytes()).hexdigest():raise ValueError('Quality cache/runtime hash mismatch')
    chosen=list(range(len(task['pages']))) if indices is None else list(indices)
    for row in task.get('quality_precomputed',[]):
        if row['indices']==chosen and rulekey(row['rule'])==rulekey(rule):return deepcopy(row['quality'])
    return _quality_original(task,rule,indices)

def rollout_measured(task,policy,*args,**kwargs):
    import time
    started=time.monotonic()
    start=(policy.inputs,policy.outputs,policy.calls)
    row,decisions=_rollout_original(task,policy,*args,**kwargs)
    row.update(input_tokens=policy.inputs-start[0],action_tokens=policy.outputs-start[1],model_forward_calls=policy.calls-start[2],elapsed_seconds=time.monotonic()-started)
    return row,decisions

def metrics_measured(name,rows,full):
    import math
    result=_metrics_original(name,rows,full);n=max(1,len(rows))
    result.update(p95_steps=sorted(r['search_steps'] for r in rows)[math.ceil(.95*len(rows))-1] if rows else None,invalid_action_rate=sum(r['invalid_actions'] for r in rows)/max(1,sum(r['search_steps'] for r in rows)),input_tokens=sum(r.get('input_tokens',0) for r in rows),action_tokens=sum(r.get('action_tokens',0) for r in rows),model_forward_calls=sum(r.get('model_forward_calls',0) for r in rows),coverage_adjusted_score100=result['score100']*len(rows)/full,scored_cluster_count=len(rows),unsafe_publication_rate=sum(r['unsafe_publication'] for r in rows)/n)
    result.update(evaluation_seconds=sum(r.get('elapsed_seconds',0) for r in rows),mean_cluster_seconds=sum(r.get('elapsed_seconds',0) for r in rows)/n)
    return result

def execute_utf8(raw,rule):
    # Corpus HTML is saved as UTF-8; do not let lxml guess Latin-1 on pages
    # without a charset declaration. Teacher uses the same frozen encoding.
    return _execute_original(raw.decode('utf8') if isinstance(raw,bytes) else raw,rule)

def execute_visible(raw,rule):
    """Execute XPath only, preserving naked text instead of silently dropping it.

    Teacher and CPU share serialization, never article-boundary decisions.
    Noise is removed only by the selected explicit exclusion rule.
    """
    from lxml import html
    from src.webextractor.agent_rules import validate_rule,_elements,RuleExecutionError
    from src.webextractor.extractor import _title_node
    from src.webextractor.content_blocks import normalize_heading_text
    from tools.realweb6_blocks import source_blocks,canonical
    if rule is None:return dict(title='',blocks=[]),0,'rule_no_match'
    try:
        r=validate_rule(rule);tree=html.document_fromstring(raw.encode('utf8') if isinstance(raw,str) else raw,parser=html.HTMLParser(no_network=True,encoding='utf8'))
        nodes=_elements(tree,r['container_xpath'],'container')
        if len(nodes)!=1:return dict(title='',blocks=[]),len(nodes),'rule_no_match' if not nodes else 'rule_ambiguous'
        selected=nodes[0];descendants=set(selected.iterdescendants());removals=set()
        for xp in r['exclude_xpaths']:
            ns=_elements(selected,xp,'exclusion')
            if any(n not in descendants for n in ns):raise RuleExecutionError('exclusion_outside_container','Outside scope')
            removals.update(ns)
        for n in [n for n in removals if not any(a in removals for a in n.iterancestors())]:n.drop_tree()
        title_node=_title_node(selected,tree);title=normalize_heading_text(title_node) if title_node is not None else ''
        scope=deepcopy(selected)
        if title_node is not None:
            for original,copied in zip(selected.iter(),scope.iter()):
                if original is title_node and copied.getparent() is not None:copied.drop_tree();break
        # Serialize only selected scope; body wrapper avoids a second scope guess.
        if scope.tag=='body':wire=html.tostring(scope,encoding='utf8')
        else:wire=b'<html><body>'+html.tostring(scope,encoding='utf8',with_tail=False)+b'</body></html>'
        blocks=[canonical(b) for b in source_blocks(wire)]
        return dict(title=title,blocks=blocks),1,'ok'
    except RuleExecutionError as e:return dict(title='',blocks=[]),e.match_count or 0,e.status
    except Exception:return dict(title='',blocks=[]),0,'runtime_error'

def normalized(doc):
    import unicodedata
    d=deepcopy(doc);d['title']=' '.join(d['title'].split())
    for b in d['blocks']:
        b.pop('source_id',None)
        slash=chr(92);text=b['text']
        b['text']=text.replace(slash+'r'+slash+'n',slash+'n').replace(slash+'r',slash+'n').replace(chr(13)+chr(10),chr(10)).replace(chr(13),chr(10)).replace(chr(0x200b),'')
        if b['kind']!='code':b['text']=unicodedata.normalize('NFC',' '.join(b['text'].split()))
        if b['kind'] not in ('list_item','list_item_continuation') and b.get('list_type') is None:
            b.pop('depth',None);b.pop('ordinal',None);b.pop('list_type',None)
    return d
def document_quality(pred,gold,**kw):
    # Teacher and CPU can partition prose differently. Score text coverage,
    # noise, ordered typed structure and exact code, not paragraph-ID identity.
    p,g=normalized(pred),normalized(gold)
    for d in (p,g):d['title']=d['title'].rstrip('¶').strip()
    q=strict(p,g,**kw)
    tokens=lambda s:re.findall(r'\w+|[^\w\s]',s,flags=re.UNICODE)
    pt=tokens(' '.join(b['text'] for b in p['blocks']));gt=tokens(' '.join(b['text'] for b in g['blocks']))
    pc,gc=Counter(pt),Counter(gt);matched=sum((pc&gc).values())
    recall=matched/max(1,len(gt));precision=matched/max(1,len(pt))
    ordered=1. if gt==pt and gt else sum(m.size for m in SequenceMatcher(None,gt,pt,autojunk=False).get_matching_blocks())/max(1,len(gt),len(pt))
    # Typed important blocks remain exact even when prose segmentation differs.
    important=lambda d:[(b['kind'],b['text'],b.get('heading_level'),b.get('list_type'),b.get('depth',0),b.get('ordinal')) for b in d['blocks'] if b['kind'] not in ('paragraph','quote')]
    a,b=important(p),important(g);struct=1. if a==b else sum(m.size for m in SequenceMatcher(None,b,a,autojunk=False).get_matching_blocks())/max(1,len(a),len(b))
    title=SequenceMatcher(None,g['title'],p['title'],autojunk=False).ratio() if g['title'] or p['title'] else 1.
    code=lambda d:[b['text'] for b in d['blocks'] if b['kind']=='code']
    fmt=float(code(p)==code(g));structure=min(ordered,struct)
    dims=dict(completeness=recall,cleanliness=precision,structure=structure,title=title,format=fmt)
    score=100*math.prod(max(0,v)**w for v,w in zip(dims.values(),(.35,.30,.20,.075,.075)))**2
    if recall<.98 or precision<.99 or structure<.97:score=min(score,60.)
    if recall<.90 or precision<.95:score=min(score,30.)
    if title<1:score=min(score,75. if title>=.9 else 40.)
    if not fmt:score=min(score,50.)
    invalid=kw.get('match_count',1)!=1 or kw.get('runtime_error',False) or not p['blocks']
    if invalid:score=0.
    success=not invalid and recall>=.98 and precision>=.99 and structure>=.97 and title==1 and fmt==1
    q.update(version='v6-independent-direct-typed-token-rubrics',dimensions=dims,score100=score,success=success,robustness=float(success),over_deletion=1-recall)
    return q
def configure(root):
    from pathlib import Path
    worker.ROOT=Path(root);worker.EXP=Path(root)/'experiment6';worker.RUN=Path(root)/'run6'
    env.document_quality=document_quality;env.execute=execute_visible;env.quality=cached_quality
    worker.quality=env.quality;grpo.quality=env.quality
    worker.metrics=metrics_measured;worker.rollout=rollout_measured
    return worker

def smoke_with_reload(w):
    """Verify an actual adapter round trip during the bounded smoke window."""
    import gc
    import torch
    from peft import PeftModel
    captured={}
    original_adapter=w.adapter;original_load=w.load;original_dump=w.dump;original_read=w.read
    def load():
        base,tok=original_load();captured['tok']=tok;return base,tok
    def adapter(base):
        model=original_adapter(base);captured['model']=model;return model
    def pending_dump(path,value):original_dump(w.RUN/'smoke_pending.json' if path==w.RUN/'smoke.json' else path,value)
    def pending_read(path):return original_read(w.RUN/'smoke_pending.json' if path==w.RUN/'smoke.json' else path)
    w.load=load;w.adapter=adapter;w.dump=pending_dump;w.read=pending_read
    try:w.smoke()
    finally:w.load=original_load;w.adapter=original_adapter;w.dump=original_dump;w.read=original_read
    model=captured.pop('model');tok=captured.pop('tok');model.eval()
    import json
    row=json.loads((w.EXP/'train.jsonl').read_text(encoding='utf8').splitlines()[0]);policy=w.Policy(model,tok);opts=w.menu(row['state'])
    with torch.no_grad():before=policy.distribution(row['state'],opts).cpu()
    model.save_pretrained(w.RUN/'smoke-adapter');tok.save_pretrained(w.RUN/'smoke-adapter')
    del policy,model;gc.collect();torch.cuda.empty_cache()
    base,tok=original_load();model=PeftModel.from_pretrained(base,w.RUN/'smoke-adapter');model.eval();policy=w.Policy(model,tok)
    with torch.no_grad():after=policy.distribution(row['state'],opts).cpu()
    error=float((before-after).abs().max());same=int(before.argmax())==int(after.argmax())
    if not same or error>.02:raise ValueError('Adapter reload changed action distribution')
    from tools.realweb4_env import dump
    receipt=w.read(w.RUN/'smoke_pending.json');receipt.update(adapter_reload_verified=True,reload_max_logprob_difference=error,reload_same_action=same);dump(w.RUN/'smoke.json',receipt)
    print(receipt,flush=True)
if __name__=='__main__':
    from pathlib import Path
    import sys
    w=configure(Path(__file__).resolve().parents[1])
    if len(sys.argv)>1 and sys.argv[1]=='smoke':smoke_with_reload(w)
    else:
        import time,traceback
        started=time.time()
        try:w.main()
        except Exception as exc:
            traceback.print_exc()
            from tools.realweb4_env import dump
            dump(w.RUN/'interruption.json',dict(status='TRAINING_INTERRUPTED',error_type=type(exc).__name__,elapsed_seconds=time.time()-started))
            if not (w.RUN/'decision.json').exists():dump(w.RUN/'decision.json',dict(status='TRAINING_INTERRUPTED',grpo_started=(w.RUN/'grpo').exists(),error_type=type(exc).__name__))
            raise
        finally:
            from tools.realweb4_env import dump
            dump(w.RUN/'job_time.json',dict(started_at=started,elapsed_seconds=time.time()-started))
