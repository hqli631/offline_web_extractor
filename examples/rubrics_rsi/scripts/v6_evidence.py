"""Output-specific source witnesses for historical structural reward methods."""
from pathlib import Path
import copy
import v3_rules as rules
from v3_data import Evidence as PriorEvidence, dump
class Evidence(PriorEvidence):
 def calibrate(self,candidates,natural,roles,label):
  import json
  reports=[];accepted=[]
  for i,c in enumerate(candidates[:4]):
   sublabel=label+'_item'+str(i)
   accepted.extend(super().calibrate([c],natural,roles,sublabel))
   reports.extend(json.loads((self.out/(sublabel+'_calibration.json')).read_bytes())['reports'])
  accepted.sort(key=lambda c:(len(c['expression']),c['id']))
  dump(self.out/(label+'_calibration.json'),dict(reports=reports,accepted=accepted,qualification='all four frozen historical methods; source/silver, not semantic gold'))
  return accepted
 def page(self,p,rule):
  key=(p['sha256'],rules.digest(rule))
  if key in self.cache:return self.cache[key]
  result=copy.deepcopy(super().page(p,rule))
  raw=Path(p['local_path']).read_bytes();pred,count,status=self.env.execute(raw,rule)
  from tools.realweb6_blocks import source_blocks
  src={}
  for b in source_blocks(raw):src.setdefault(rules.norm(b['text']),[]).append(b)
  out={}
  for b in pred.get('blocks',[]):out.setdefault(rules.norm(b['text']),[]).append(b)
  witnesses=[]
  for b in p['silver']['blocks']:
   text=rules.norm(b['text']);sources=src.get(text,[])
   if len(text)<32 or len(sources)!=1:continue
   source=sources[0];outputs=out.get(text,[])
   typed=lambda x:(x['kind'],x.get('heading_level'),x.get('list_type'))
   same_source=typed(source)==typed(b)
   mismatch=bool(outputs and same_source and all(typed(o)!=typed(b) for o in outputs))
   witnesses.append(dict(kind=b['kind'],text=text[:320],source_locator=source['source_id'],source_kind=source['kind'],context=source.get('context','')[:180],missing=not outputs,output_type_verified=same_source and bool(outputs),output_kind=outputs[0]['kind'] if outputs else None,structure_loss_verified=same_source and b['kind'] not in ('paragraph','quote') and (not outputs or mismatch)))
  # Full witnesses for the revision engine; Actor observations are unchanged.
  result['source_witnesses']=witnesses;self.cache[key]=result;return result
