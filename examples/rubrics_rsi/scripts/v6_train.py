"""Continuous latest-Actor charter GRPO chain, initialized from SFT once."""
import copy,hashlib,json,math,os,random,sys,time,gc
from pathlib import Path
sys.dont_write_bytecode=True
os.environ.update(PYTHONDONTWRITEBYTECODE='1',HF_HUB_OFFLINE='1',TRANSFORMERS_OFFLINE='1',TOKENIZERS_PARALLELISM='false')
from baseline_precheck import validate
from v6_evidence import Evidence
from v3_data import dump
import v3_rules as rules
import reward_core
from charter_revision import propose as charter_propose, load_charter, witnessed, select_revision
ROOT=Path(__file__).resolve().parents[1]
ATTEMPT=os.getenv('V3_ATTEMPT','')
OUT=ROOT/'run'
def emit(p,x):
 p.parent.mkdir(exist_ok=True,parents=True)
 with p.open('a',encoding='utf8') as f:f.write(json.dumps(x,ensure_ascii=False)+chr(10));f.flush()
def event(stage,**x):
 d=dict(stage=stage,epoch=time.time(),**x);dump(ROOT/'progress.json',d);print(json.dumps(d,ensure_ascii=False),flush=True)
def clone(x):
 import torch
 if torch.is_tensor(x):return x.detach().cpu().clone()
 if isinstance(x,dict):return {k:clone(v) for k,v in x.items()}
 if isinstance(x,list):return [clone(v) for v in x]
 if isinstance(x,tuple):return tuple(clone(v) for v in x)
 return copy.deepcopy(x)
def tensor_hash(x):
 import torch
 h=hashlib.sha256()
 def visit(v):
  if torch.is_tensor(v):
   q=v.detach().cpu().contiguous();h.update(str((q.dtype,q.shape)).encode());h.update(q.reshape(-1).view(torch.uint8).numpy().tobytes())
  elif isinstance(v,dict):
   for k in sorted(v,key=str):h.update(str(k).encode());visit(v[k])
  elif isinstance(v,(list,tuple)):
   for a in v:visit(a)
  else:h.update(repr(v).encode())
 visit(x);return h.hexdigest()
def main():
 import torch
 from transformers import AutoTokenizer,AutoModelForCausalLM,BitsAndBytesConfig
 from peft import PeftModel,prepare_model_for_kbit_training,set_peft_model_state_dict
 from safetensors.torch import load_file
 cfg=json.loads((ROOT/'configs/rsi_v6.json').read_bytes());ledger=json.loads((ROOT/'wall_ledger.json').read_bytes());end=ledger['start']+ledger['cap'];remaining=lambda:end-time.time()
 OUT.mkdir(exist_ok=False);prep=Path(cfg['prep']);snap=prep/'snapshot'
 w,common,scoring,dev=validate(prep)
 def tasks(role):
  ts=json.loads((snap/'data'/(role+'.json')).read_bytes())
  for t in ts:
   for p in t['pages']:p['local_path']=str(snap/p['local_path'])
  return ts
 train=tasks('reward');roles={r:{t['id']:t for t in tasks(r)} for r in ('discovery','calibration','selection')}
 ranked=sorted(train,key=lambda t:hashlib.sha256(('v3-heldout|'+t['id']).encode()).hexdigest());heldout=ranked[:6];train=ranked[6:];trainmap={t['id']:t for t in train}
 dump(OUT/'roles.json',dict(training_clusters=[t['id'] for t in train],heldout_clusters=[t['id'] for t in heldout],development_clusters=[t['id'] for t in dev],qualification='heldout from this run only; historical corpus not new sites'))
 evidence=Evidence(snap,scoring,OUT)
 natural=[]
 def propose(rnd,nat,parent=None):
  cases=evidence.cases(nat,roles,'r'+str(rnd),limit=10000)
  charter=json.loads((ROOT/'configs/revision_charter_v6.json').read_bytes());charter['methods']=[m for m in charter['methods'] if m['available_round']<=rnd];candidates,decisions=charter_propose(cases,charter)
  dump(OUT/('R'+str(rnd)+'_proposal.json'),dict(cases=cases,candidates=candidates,decisions=decisions,api_calls=0))
  evidence.calibrate(candidates,nat,roles,'R'+str(rnd))
  report=json.loads((OUT/('R'+str(rnd)+'_calibration.json')).read_bytes());accepted=[];specific=[]
  for r in report['reports']:
   c=r['candidate'];pages=set();clusters=set()
   for task,row,ds in nat:
    if not row['quality_observed']:continue
    for p in roles['calibration'][task['id']]['pages']:
     obs=evidence.page(p,row['rule'])
     if rules.value(c,obs['features'])>1e-6 and witnessed(obs,c['witness_kind']):pages.add(p['sha256']);clusters.add(task['id'])
   ok=r['accepted'] and len(pages)>=4 and len(clusters)>=2
   specific.append(dict(expression=c['expression'],pages=len(pages),clusters=len(clusters),accepted=ok))
   if ok:c['hash']=rules.digest(c);accepted.append(c)
  reach=[]
  for i,(task,a,ds) in enumerate(nat):
   if not a['quality_observed']:continue
   for other,b,dds in nat[:i]:
    if task['id']!=other['id'] or not b['quality_observed'] or abs(a['quality']['score100']-b['quality']['score100'])<.5:continue
    s=ds[0]['state'] if ds else {};ss=dds[0]['state'] if dds else {}
    if rules.digest(s)!=rules.digest(ss) or a['rule'] not in s.get('candidates',[]) or b['rule'] not in s.get('candidates',[]):continue
    for c in accepted:
     pa,pb=evidence.penalty(task,a,c),evidence.penalty(task,b,c)
     if (a['quality']['score100']-b['quality']['score100'])*(pa-pb)<-1e-6:reach.append(dict(expression=c['expression'],task_id=task['id'],quality_pair=[a['quality']['score100'],b['quality']['score100']],penalty_pair=[pa,pb]))
  eligible=[c for c in accepted if c['expression'] in {r['expression'] for r in reach}]
  byexpr={r['candidate']['expression']:r for r in report['reports']}
  eligible.sort(key=lambda c:(-byexpr[c['expression']]['positive_tasks'],-byexpr[c['expression']]['agreement'],len(c['expression'])))
  winner=eligible[0] if eligible else None
  if winner:result=dict(action='keep' if parent and (winner['expression'],winner['credit'])==(parent['expression'],parent['credit']) else 'trial_only',candidate=winner,reason='calibrated_reachable_cluster_breadth_then_agreement_then_complexity')
  else:result=dict(action='keep' if parent else 'abstain',candidate=parent,reason='no_supported_replacement')
  dump(OUT/('R'+str(rnd)+'_decision.json'),result);dump(OUT/('R'+str(rnd)+'_reachability.json'),reach);dump(OUT/('R'+str(rnd)+'_specific.json'),specific)
  return result['candidate']
 candidates=[]
 event('LOAD_ACTOR',candidate_count='pending_current_SFT',remaining=remaining())
 w.seed(cfg['train_seed']);tok=AutoTokenizer.from_pretrained(cfg['base_model'],local_files_only=True);tok.pad_token=tok.eos_token
 base=AutoModelForCausalLM.from_pretrained(cfg['base_model'],local_files_only=True,device_map={'':0},torch_dtype=torch.bfloat16,attn_implementation='sdpa',quantization_config=BitsAndBytesConfig(load_in_4bit=True,bnb_4bit_quant_type='nf4',bnb_4bit_compute_dtype=torch.bfloat16,bnb_4bit_use_double_quant=True))
 base=prepare_model_for_kbit_training(base,use_gradient_checkpointing=True)
 model=PeftModel.from_pretrained(base,cfg['sft_adapter'],is_trainable=True,adapter_name='policy',local_files_only=True);model.load_adapter(cfg['sft_adapter'],adapter_name='reference',is_trainable=False,local_files_only=True)
 model.enable_input_require_grads();model.gradient_checkpointing_enable(gradient_checkpointing_kwargs={'use_reentrant':False})
 for module in model.modules():
  if isinstance(module,torch.nn.Dropout):module.p=0.
 def active(name='policy',grad=False):
  model.set_adapter(name)
  for n,v in model.named_parameters():v.requires_grad_(grad and '.policy.' in n and 'lora_' in n)
  model.train(grad)
 active(grad=True);params={n:v for n,v in model.named_parameters() if v.requires_grad};initial=clone(params);refhash=tensor_hash({n:v for n,v in model.named_parameters() if '.reference.' in n})
 class Policy(w.Policy):
  menu_seed=17
  def pick(self,state,sample=False):
   opts=common.menu(state,seed=self.menu_seed)
   with torch.no_grad():lp=self.distribution(state,opts,cfg['temperature'] if sample else 1.)
   index=int(torch.multinomial(lp.exp(),1)) if sample else int(lp.argmax());self.outputs+=1
   return opts[index],dict(options=opts,index=index,old_logp=float(lp[index]),old_logps=lp.cpu().tolist())
 policy=Policy(model,tok);policy.deadline=time.monotonic()+max(1,remaining()-90)
 def restore(weights):
  with torch.no_grad():
   for n,v in params.items():v.copy_(weights[n].to(v.device))
  active()
 def sample(t,sampled=False):
  active();start=time.monotonic();a,b=policy.inputs,policy.outputs;r,ds=w.rollout(t,policy,sample=sampled)
  r.update(input_tokens=policy.inputs-a,action_tokens=policy.outputs-b,elapsed_seconds=time.monotonic()-start);return r,ds
 def evaluate(name,ts,role='direct',seed=17):
  policy.menu_seed=seed;rows=[]
  for t in ts:
   if remaining()<100:raise TimeoutError('final_save_reserve')
   r,_=sample(t)
   if role!='direct' and r['quality_observed']:
    r=copy.deepcopy(r);r['quality']=scoring.quality(roles[role][t['id']],r['rule']);r['success']=r['published'] and r['quality']['success'];r['unsafe_publication']=r['published'] and not r['quality']['success']
   rows.append(r);emit(OUT/name/('episodes_'+role+'_'+str(seed)+'.jsonl'),r)
  m=scoring.metrics(name,rows,27 if ts is dev else len(ts));m['execute_reference_mean']=sum(sum(x['action']['action']=='run_rule' and x['action']['params'].get('tool')=='execute_reference' for x in r['trace']) for r in rows)/max(1,len(rows))
  dump(OUT/name/('metrics_'+role+'_'+str(seed)+'.json'),m);policy.menu_seed=17;return m
 def safe(m,b):return m['score100']>=b['score100']-.25 and m['page_coverage']>=b['page_coverage']-.01 and m['unsafe_publications']<=b['unsafe_publications'] and m['severe_rate']<=b['severe_rate']+1e-9
 def credit(t,rows,anchor,candidate):
  c=reward_core.credit(rows,anchor)
  if candidate:
   penalties=[evidence.penalty(t,r,candidate) for r in rows];adv=reward_core.normalized([-p for p in penalties]);c.update(source_penalties=penalties,source_advantages=adv,source_active=any(adv),rubric_hash=candidate['hash'])
  return c
 def action_terms(ds,c,i,candidate):return rules.terms(ds,c,i,candidate) if candidate else reward_core.terms(ds,c,i)
 def save(name,opt,extra):
  active();p=OUT/name;model.save_pretrained(p,selected_adapters=['policy']);tok.save_pretrained(p/'policy')
  dump(p/'checkpoint_receipt.json',extra)
  return p/'policy'
 event('SFT_REPRODUCTION',remaining=remaining());baseline=evaluate('SFT',dev);dump(OUT/'baseline.json',baseline)
 expected=cfg['historical_sft']
 if abs(baseline['score100']-expected['quality_score'])>.05 or abs(baseline['mean_steps']-expected['mean_steps'])>1e-6:raise ValueError('SFT_baseline_drift')
 baseline_selection=evaluate('SFT',train,'selection');heldbaseline=evaluate('SFT_heldout',heldout)
 order=sorted(train,key=lambda x:hashlib.sha256(('v5-full-coverage|'+x['id']).encode()).hexdigest())
 schedule=(order+order)[:cfg['attempts_per_arm']];dump(OUT/'schedule.json',[x['id'] for x in schedule]);anchors={}
 event('SFT_FRESH_DISCOVERY',clusters=len(order),remaining=remaining())
 for task in order:
  row,ds=sample(task);anchors[task['id']]=copy.deepcopy(row);natural.append((task,row,ds));emit(OUT/'SFT_discovery.jsonl',dict(task_id=task['id'],result=row,decisions=ds))
  for _ in range(2):
   row,ds=sample(task,True);natural.append((task,row,ds));emit(OUT/'SFT_discovery.jsonl',dict(task_id=task['id'],result=row,decisions=ds))
 candidate=propose(1,natural);candidates=[candidate] if candidate else []
 event('CHARTER_R1_READY',candidate=candidate,remaining=remaining())
 reports={};paths={};states={};selection={};frozen_rng=None
 def train_arm(name,candidate,parent_weights=None,parent_opt=None,seed=None,comparison=None):
  if remaining()<cfg['final_reserve_seconds']+600:return None
  restore(initial if parent_weights is None else parent_weights);w.seed(seed or cfg['train_seed']);opt=torch.optim.AdamW(list(params.values()),lr=cfg['learning_rate'])
  if parent_opt is not None:opt.load_state_dict(clone(parent_opt))
  arm_end=min(end-cfg['final_reserve_seconds'],time.time()+cfg['arm_seconds'])
  start=clone(params);opt_start=clone(opt.state_dict());start_hash=dict(parameters=tensor_hash(params),optimizer=tensor_hash(opt.state_dict()),rng=tensor_hash(dict(torch=torch.get_rng_state(),cuda=torch.cuda.get_rng_state_all())))
  dump(OUT/name/'start_hashes.json',start_hash);updated=source_groups=0;history=[];rollbacks=0;stop='attempt_cap';source_norms=[]
  before=baseline_selection if parent_weights is None else evaluate(name+'_parent',train,'selection');best=None;beststate=None;bestmetrics=None;current_candidate=candidate
  for attempt,t in enumerate(schedule,1):
   if attempt>cfg['attempts_per_arm']:stop='attempt_cap';break
   if time.time()>arm_end:stop='arm_time_cap';break
   if remaining()<cfg['final_reserve_seconds']+600:stop='final_reserve';break
   candidate=current_candidate
   members=[]
   for _ in range(cfg['group_size']):
    r,ds=sample(t,True);members.append(dict(result=r,decisions=ds))
   rows=[m['result'] for m in members]
   anchor=anchors.get(t['id'],rows[0]);c=credit(t,rows,anchor,candidate);ts=[action_terms(m['decisions'],c,i,candidate) for i,m in enumerate(members)]
   flat=[(m['decisions'][j],a,len(v)) for m,v in zip(members,ts) for j,a in v.items()]
   norm=lossval=kl=source_norm=old_diff=0.;applied=False;reason='zero_advantage'
   if flat:
    active('reference')
    with torch.no_grad():refs=[policy.distribution(d['state'],d['options'],cfg['temperature']).detach() for d,a,n in flat]
    active()
    with torch.no_grad():old=[policy.distribution(d['state'],d['options'],cfg['temperature']).detach() for d,a,n in flat]
    old_diff=max(abs(float(lp[d['index']])-d['old_logp']) for lp,(d,a,n) in zip(old,flat))
    if old_diff>1e-5:raise ValueError('old_logp_mismatch')
    saved=clone(params);saved_opt=clone(opt.state_dict());rng=(random.getstate(),torch.get_rng_state(),torch.cuda.get_rng_state_all());active(grad=True);opt.zero_grad()
    if candidate and c.get('source_active'):
     against=credit(t,rows,anchor,comparison) if comparison else reward_core.credit(rows,anchor)
     for i,m in enumerate(members):
      aa=action_terms(m['decisions'],c,i,candidate);bb=action_terms(m['decisions'],against,i,comparison)
      for j in set(aa)|set(bb):
       delta=aa.get(j,0.)-bb.get(j,0.)
       if abs(delta)<1e-9:continue
       d=m['decisions'][j];lp=policy.distribution(d['state'],d['options'],cfg['temperature']);(-((lp[d['index']]-d['old_logp']).exp())*delta/4).backward()
     source_norm=math.sqrt(sum(float((p.grad.float()**2).sum()) for p in params.values() if p.grad is not None));opt.zero_grad()
    for (d,a,n),ref in zip(flat,refs):
     lp=policy.distribution(d['state'],d['options'],cfg['temperature']);ratio=(lp[d['index']]-d['old_logp']).exp();exact=(lp.exp()*(lp-ref)).sum()
     loss=(-torch.minimum(ratio*a,ratio.clamp(1-cfg['clip'],1+cfg['clip'])*a)+cfg['kl_coefficient']*exact/n)/cfg['group_size']
     if not torch.isfinite(loss):raise ValueError('nonfinite_loss')
     loss.backward();lossval+=float(loss.detach())
    norm=float(torch.nn.utils.clip_grad_norm_(list(params.values()),1.));assert math.isfinite(norm) and norm>0;opt.step();active()
    with torch.no_grad():post=[policy.distribution(d['state'],d['options'],cfg['temperature']).detach() for d,a,n in flat]
    kl=sum(float((lp.exp()*(lp-ref)).sum()) for lp,ref in zip(post,refs))/len(flat)
    for (d,a,n),ref,oldlp,postlp in zip(flat,refs,old,post):d.update(reference_logps=ref.cpu().tolist(),recomputed_old_logps=oldlp.cpu().tolist(),post_logps=postlp.cpu().tolist(),assigned_advantage=a)
    if not math.isfinite(kl) or kl>cfg['max_kl']:
     restore(saved);opt.load_state_dict(saved_opt);random.setstate(rng[0]);torch.set_rng_state(rng[1]);torch.cuda.set_rng_state_all(rng[2]);rollbacks+=1;reason='KL_rollback'
    else:updated+=1;applied=True;reason='applied';source_groups+=bool(source_norm>0);source_norms.append(source_norm)
    del saved,saved_opt,refs,old,post
   emit(OUT/name/'rollouts.jsonl',dict(attempt=attempt,task_id=t['id'],reward_page_sha256=[p['sha256'] for p in t['pages']],members=members,credit=c,updated=applied,effective=updated,reason=reason,loss=lossval,gradient_norm=norm,source_gradient_norm=source_norm,post_kl=kl,old_logp_difference=old_diff))
   event('TRAIN_UPDATE',arm=name,attempt=attempt,updates=updated,source_groups=source_groups,kl=kl,remaining=remaining())
   if attempt in cfg['checkpoints']:
    cm=evaluate(name+'_check_'+str(attempt),train,'selection');ok=safe(cm,before);history.append(dict(attempt=attempt,updates=updated,metrics=cm,safe=ok,candidate=candidate,parameter_hash=tensor_hash(params),optimizer_hash=tensor_hash(opt.state_dict())))
    if ok and (bestmetrics is None or (cm['score100'],-cm['mean_steps'])>(bestmetrics['score100'],-bestmetrics['mean_steps'])):best=clone(params);beststate=clone(opt.state_dict());bestmetrics=cm
    event('SELECTION_CHECKPOINT',arm=name,attempt=attempt,safe=ok,quality=cm['score100'],steps=cm['mean_steps'],remaining=remaining())
   if attempt==cfg['revision_after_attempt'] and remaining()>cfg['final_reserve_seconds']+1800:
    fresh=[];chain_boundary=dict(parameters=tensor_hash(params),optimizer=tensor_hash(opt.state_dict()),updates=updated);dump(OUT/'revision_boundary_before.json',chain_boundary)
    for ft in order:
     for _ in range(2):
      fr,fd=sample(ft,True);fresh.append((ft,fr,fd));emit(OUT/'R2_discovery.jsonl',dict(task_id=ft['id'],result=fr,decisions=fd))
    revised=propose(2,fresh,candidate);current_candidate=revised if revised else candidate
    after=dict(parameters=tensor_hash(params),optimizer=tensor_hash(opt.state_dict()),updates=updated);assert after==chain_boundary;dump(OUT/'revision_boundary_after.json',after)
    arm_end=min(end-cfg['final_reserve_seconds'],time.time()+cfg['second_round_seconds'])
    event('CHARTER_R2_DECISION',candidate=current_candidate,remaining=remaining())
   if rollbacks>=3:stop='KL_cap';break
  lastmetrics=evaluate(name+'_last_selection',train,'selection')
  if safe(lastmetrics,before) and (bestmetrics is None or (lastmetrics['score100'],-lastmetrics['mean_steps'])>(bestmetrics['score100'],-bestmetrics['mean_steps'])):best=clone(params);beststate=clone(opt.state_dict());bestmetrics=lastmetrics
  lastdelta=sum(float((p.detach().cpu()-start[n]).abs().sum()) for n,p in params.items())
  terminal_path=save(name+'/terminal',opt,dict(updates=updated,role='latest_actor_terminal'));torch.save(dict(optimizer=clone(opt.state_dict()),updates=updated,parameter_hash=tensor_hash(params)),terminal_path.parent/'training_state.pt');paths[name+'_terminal']=terminal_path;states[name+'_terminal']=(clone(params),clone(opt.state_dict()))
  if best is not None:restore(best);opt.load_state_dict(beststate);m=bestmetrics;selected_status='safe_trained_checkpoint'
  else:m=lastmetrics;selected_status='rejected_last_candidate'
  path=save(name+'/selected',opt,dict(updates=updated,selection_status=selected_status,last_parameter_delta=lastdelta));weights=clone(params);state=clone(opt.state_dict())
  assert tensor_hash({n:v for n,v in model.named_parameters() if '.reference.' in n})==refhash
  report=dict(attempts=attempt,scheduled_clusters=len(schedule),updates=updated,source_active_updated_groups=source_groups,source_gradient_norms=source_norms,stop=stop,history=history,terminal_path=str(terminal_path),selection_status=selected_status,last_selection=lastmetrics,last_parameter_delta=lastdelta,start_hashes=start_hash,path=str(path),selection=m,safe=safe(m,before),parameter_delta=sum(float((p.detach().cpu()-start[n]).abs().sum()) for n,p in params.items()),candidate=candidate)
  dump(OUT/name/'receipt.json',report);reports[name]=report;paths[name]=path;states[name]=(weights,state);selection[name]=m;del opt;gc.collect();torch.cuda.empty_cache();return name
 train_arm('CHAIN',candidates[0] if candidates else None)
 chosen='CHAIN' if 'CHAIN' in reports and reports['CHAIN']['safe'] else None
 event('FINAL_EVALUATION',arms=list(reports),remaining=remaining());metrics={'SFT':{17:baseline}};heldmetrics={'SFT':heldbaseline};reloads={}
 for name,path in paths.items():
  # Load disk adapter and compare to saved actual arm state before measuring.
  set_peft_model_state_dict(model,load_file(str(path/'adapter_model.safetensors')),adapter_name='policy');active();error=max(float((p.detach().cpu()-states[name][0][n]).abs().max()) for n,p in params.items());assert error==0;reloads[name]=error
  metrics[name]={17:evaluate(name+'_final',dev)};heldmetrics[name]=evaluate(name+'_heldout',heldout)
 for seed in (19,23):
  if remaining()<500:break
  restore(initial);metrics['SFT'][seed]=evaluate('SFT_final',dev,seed=seed)
  for name,path in paths.items():
   if remaining()<180:break
   restore(states[name][0]);metrics[name][seed]=evaluate(name+'_final',dev,seed=seed)
 def adopt(m):return safe(m,baseline) and ((m['score100']>=baseline['score100']+1 and m['mean_steps']<=baseline['mean_steps']*1.05) or (m['mean_steps']<=baseline['mean_steps']*.9 and m['score100']>=baseline['score100']-.25))
 result=dict(status='COMPLETED',metrics=metrics,heldout=heldmetrics,reload_max_errors=reloads,arms=reports,selected_R1_arm=chosen,revision_reassessment_completed=(OUT/'R2_decision.json').exists(),reward_revision_changed=bool((OUT/'R2_decision.json').exists() and json.loads((OUT/'R2_decision.json').read_bytes())['action']=='trial_only'),adoptable=[n for n,m in metrics.items() if n!='SFT' and adopt(m[17])],wall_seconds=18000-remaining(),api_calls=0,continuous_actor_chain=True,init='original_SFT_step100',historical_comparison=cfg['historical_comparison'],qualification='fixed silver evaluation; no new-site independent generalization')
 dump(OUT/'result.json',result);dump(OUT/'source_hashes.json',{str(p.relative_to(ROOT)):hashlib.sha256(p.read_bytes()).hexdigest() for folder in ('scripts','configs','plans') for p in (ROOT/folder).glob('*') if p.is_file()});event('COMPLETED',wall_seconds=result['wall_seconds'],adoptable=result['adoptable'],loop=result['revision_reassessment_completed'])
if __name__=='__main__':
 try:main()
 except Exception as e:event('FAILED',error_type=type(e).__name__,detail=str(e)[:1000]);raise
