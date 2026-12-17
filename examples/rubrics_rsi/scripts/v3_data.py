"""Frozen-snapshot feature extraction and separate calibration for reward search."""
import copy,json,sys,hashlib,random
from pathlib import Path
import v3_rules as rules
def dump(p,x):
 p.parent.mkdir(exist_ok=True,parents=True);p.write_text(json.dumps(x,ensure_ascii=False,indent=2),encoding='utf8')
class Evidence:
 def __init__(self,snapshot,scoring,out):
  self.snapshot=snapshot;self.scoring=scoring;self.out=out;self.cache={};self.features={};self.env=__import__('tools.realweb4_env',fromlist=['execute'])
 def page(self,p,rule):
  key=(p['sha256'],rules.digest(rule))
  if key in self.cache:return self.cache[key]
  raw=Path(p['local_path']).read_bytes();pred,count,status=self.env.execute(raw,rule);gold=p['silver'];f=rules.features(pred,gold,count,status)
  from tools.realweb6_blocks import source_blocks
  source=source_blocks(raw);source_map={rules.norm(b['text']):b for b in source};outtexts={rules.norm(b['text']) for b in pred.get('blocks',[])}
  witnesses=[]
  for b in gold['blocks']:
   text=rules.norm(b['text'])
   if len(text)<32 or text not in source_map:continue
   s=source_map[text];missing=text not in outtexts
   witnesses.append(dict(kind=b['kind'],text=text[:320],source_locator=s.get('source_id'),context=str(s.get('context',''))[:180],missing=missing,source_kind=s['kind']))
  witnesses.sort(key=lambda x:(not x['missing'],x['kind']!='code'))
  q=self.env.page_quality(raw,rule,gold)
  result=dict(features=f,page_sha256=p['sha256'],output_hash=rules.digest(pred),score=q['score100'],success=q['success'],severe=q['severe'],
   source_witnesses=witnesses[:4],output_excerpt=[dict(kind=b['kind'],text=b['text'][:220]) for b in pred.get('blocks',[])[:3]],reference_is_silver=True)
  self.cache[key]=result;return result
 def route(self,task,row):
  if not row['quality_observed']:return dict(penalty_features=[],values=[],observed=False)
  pages=[self.page(p,row['rule']) for p in task['pages']]
  return dict(penalty_features=[p['features'] for p in pages],pages=pages,observed=True)
 def penalty(self,task,row,candidate):
  if not row['quality_observed']:return 0.
  vals=[rules.value(candidate,self.page(p,row['rule'])['features']) for p in task['pages']]
  return sum(vals)/max(1,len(vals))
 def cases(self,natural,roles,label,limit=20):
  allcases=[];used=set()
  for task,row,ds in natural:
   if not row['quality_observed']:continue
   key=(task['id'],rules.digest(row['rule']))
   if key in used:continue
   used.add(key)
   for p in roles['discovery'][task['id']]['pages'][:2]:
    rec=self.page(p,row['rule']);rec=copy.deepcopy(rec);rec.update(case_id=label+'_'+str(len(allcases)),task_id=task['id'],rule_hash=key[1],role='discovery')
    if rec['source_witnesses']:allcases.append(rec)
  # Interleave weak and successful outputs across tasks; only discovery is sent to proposer.
  allcases.sort(key=lambda x:(x['score'],x['case_id']));selected=[]
  while allcases and len(selected)<limit:
   selected.append(allcases.pop(0))
   if allcases and len(selected)<limit:selected.append(allcases.pop())
  return selected
 def calibrate(self,candidates,natural,roles,label):
  records=[];seen=set()
  for task,row,ds in natural:
   if not row['quality_observed']:continue
   k=(task['id'],rules.digest(row['rule']))
   if k in seen:continue
   seen.add(k)
   t=roles['calibration'][task['id']];q=self.scoring.quality(t,row['rule'])
   pages=[self.page(p,row['rule']) for p in t['pages']]
   records.append(dict(task_id=t['id'],rule_hash=k[1],quality=q['score100'],pages=pages))
  reports=[];accepted=[]
  for index,candidate in enumerate(candidates[:3]):
   candidate=copy.deepcopy(candidate);candidate['id']=label+'_'+str(index);report=dict(candidate=candidate,accepted=False)
   try:
    rules.validate(candidate);zero={k:0. for k in rules.FEATURES};zero['length_ratio']=1.
    if rules.value(candidate,zero)>1e-9:raise ValueError('penalizes_exact_correct')
    rows=[];positive_pages=set();positive_tasks=set();witness_pages=set();correct_pages=set();false_positive_pages=set();all_correct_pages=set()
    for r in records:
     vals=[]
     for p in r['pages']:
      v=rules.value(candidate,p['features']);vals.append(v)
      if v>1e-6:
       positive_pages.add(p['page_sha256']);positive_tasks.add(r['task_id'])
       if any(w['missing'] or (w['kind']!=w['source_kind']) for w in p['source_witnesses']):witness_pages.add(p['page_sha256'])
      if p['success']:
       all_correct_pages.add(p['page_sha256'])
       if v<.005:correct_pages.add(p['page_sha256'])
       else:false_positive_pages.add(p['page_sha256'])
     rows.append(dict(task_id=r['task_id'],quality=r['quality'],penalty=sum(vals)/max(1,len(vals))))
    concordant=discordant=0
    for i,a in enumerate(rows):
     for b in rows[:i]:
      if a['task_id']!=b['task_id'] or abs(a['quality']-b['quality'])<.5 or abs(a['penalty']-b['penalty'])<1e-6:continue
      if (a['quality']-b['quality'])*(a['penalty']-b['penalty'])<0:concordant+=1
      else:discordant+=1
    ratio=concordant/max(1,concordant+discordant)
    report.update(concordant=concordant,discordant=discordant,agreement=ratio,positive_pages=len(positive_pages),positive_tasks=len(positive_tasks),source_witness_pages=len(witness_pages),correct_counterexample_pages=len(correct_pages),false_positive_pages=len(false_positive_pages),correct_page_denominator=len(all_correct_pages),rows=rows)
    valid=len(positive_pages)>=4 and len(positive_tasks)>=2 and len(witness_pages)>=2 and len(correct_pages)>=2 and len(false_positive_pages)/max(1,len(all_correct_pages))<=.1 and concordant>=2 and ratio>=.8
    report.update(accepted=valid,reason='calibrated' if valid else 'insufficient_or_conflicting_evidence')
    if valid:
     candidate['hash']=rules.digest(candidate);accepted.append(candidate)
   except Exception as e:report.update(reason=type(e).__name__+': '+str(e)[:200])
   reports.append(report)
  accepted.sort(key=lambda c:(len(c['expression']),c['id']))
  dump(self.out/(label+'_calibration.json'),dict(reports=reports,accepted=accepted,qualification='mechanical source/silver calibration; no human semantic gold; no optimizer data'))
  return accepted[:2]
