"""3B QLoRA worker, same bounded action interface in SFT and GRPO."""
import os,sys,json
from pathlib import Path
from copy import deepcopy
from tools import realweb4_core as w
from tools import realweb4_env as env
ROOT=Path(__file__).resolve().parents[1]
def summary(rows):
    stats=w._original_summary(rows)
    from tools.realweb4_score import episode_score,model_score
    scores=[r['quality'].get('score100',0.) for r in rows]
    stats.update(score100=sum(model_score(r) for r in rows)/max(1,len(rows)),candidate_quality100=sum(scores)/max(1,len(scores)),delivered_score100=sum(episode_score(r) for r in rows)/max(1,len(rows)),fallback_rate=sum(not r['published'] for r in rows)/max(1,len(rows)),score_basis='70% executed quality +30% delivered quality minus harm; candidate quality separate')
    return stats
def proposals(s):
    out=[env.action('stop_and_publish',decision='reject')]
    if s['validation'] is not None:
        if all(s['validation'].values()):out.append(env.action('stop_and_publish',decision='publish'))
        return out
    if s['rule'] is None:
        out += [env.action('revise_rule',rule=r) for r in s['candidates']]
    elif s['execution'] is None:
        out.append(env.action('run_rule',tool='execute_reference'))
        for r in s['candidates']:
            if r['container_xpath']==s['rule']['container_xpath']:
                out += [env.action('add_exclusion',xpath=x) for x in r['exclude_xpaths'] if x not in s['rule']['exclude_xpaths']]
        out += [env.action('remove_exclusion',xpath=x) for x in s['rule']['exclude_xpaths']]
    elif s['feedback'] is None:out.append(env.action('inspect_feedback'))
    elif s['feedback']['passed']:out.append(env.action('run_rule',tool='registry_validation'))
    elif s['repairs']<2:
        out += [env.action('revise_rule',rule=r) for r in s['candidates'] if env.rulekey(r) not in s['tried']]
    return list({json.dumps(a,sort_keys=True):a for a in out}.values())
def load_base():
    import torch
    from transformers import AutoTokenizer,AutoModelForCausalLM,BitsAndBytesConfig
    tok=AutoTokenizer.from_pretrained(str(ROOT/'model'),local_files_only=True);tok.pad_token=tok.eos_token
    quant=BitsAndBytesConfig(load_in_4bit=True,bnb_4bit_quant_type='nf4',bnb_4bit_compute_dtype=torch.bfloat16,bnb_4bit_use_double_quant=True)
    model=AutoModelForCausalLM.from_pretrained(str(ROOT/'model'),local_files_only=True,quantization_config=quant,device_map={'':0},torch_dtype=torch.bfloat16,attn_implementation='sdpa')
    from peft import prepare_model_for_kbit_training
    model=prepare_model_for_kbit_training(model,use_gradient_checkpointing=True);model.config.use_cache=False
    return model,tok
def configure():
    w.ROOT=ROOT;w.EXP=ROOT/'experiment';w.RUN=ROOT/'run';w.load_base=load_base;w.proposals=proposals;env.proposals=proposals
    if not hasattr(w,'_original_summary'):w._original_summary=w.summary
    w.summary=summary
def gate():
    m=json.loads((ROOT/'experiment/manifest.json').read_bytes())
    if not m['ready'] or not m['reward_audit_passed']:raise ValueError('Teacher data/cluster/reward prerequisites not passed; formal training blocked')
    for n,h in m['files_sha256'].items():
        if env.sha((ROOT/'experiment'/n).read_bytes())!=h:raise ValueError('training artifact changed')
def final():
    """Reload selected GRPO adapter; all scored development cases, no new API."""
    import time,torch
    from peft import PeftModel
    start=time.monotonic();out=ROOT/'run/final';out.mkdir(exist_ok=True)
    if (out/'receipt.json').exists():raise ValueError('Final evaluation already completed')
    receipt=w.read(ROOT/'run/grpo/receipt.json');base,tok=load_base()
    model=PeftModel.from_pretrained(base,receipt['selected_adapter'],local_files_only=True)
    model.eval();policy=w.Policy(model,tok);policy.deadline=start+900
    tasks=[t for t in w.load_tasks() if t['split']=='validation']
    stats=w.evaluate(tasks,policy,out/'development-selected-grpo.jsonl')
    env.dump(out/'metrics.json',stats)
    env.dump(out/'receipt.json',dict(reloaded=True,selected_adapter=receipt['selected_adapter'],
        seconds=time.monotonic()-start,input_tokens_scored=policy.inputs,output_tokens_scored=policy.outputs,
        api_calls=0,peak_memory_bytes=torch.cuda.max_memory_allocated()))
def smoke():
    import torch,time
    from peft import LoraConfig,get_peft_model
    start=time.monotonic();model,tok=load_base();model=get_peft_model(model,LoraConfig(r=16,lora_alpha=32,lora_dropout=.05,target_modules=['q_proj','k_proj','v_proj','o_proj'],task_type='CAUSAL_LM'))
    policy=w.Policy(model,tok);s=env.Episode(dict(id='smoke',candidates=[dict(version=1,container_xpath='//main',exclude_xpaths=[])],observation=dict(representative_count=3))).state
    a=env.action('select_container',container_xpath='//main');ids,n=policy.encode(s,a);x=torch.tensor([ids],device='cuda');labels=x.clone();labels[:,:n]=-100
    model.train();opt=torch.optim.AdamW([p for p in model.parameters() if p.requires_grad],lr=2e-4);loss=model(input_ids=x,labels=labels,use_cache=False).loss;loss.backward();norm=float(torch.nn.utils.clip_grad_norm_(model.parameters(),1));opt.step()
    env.dump(ROOT/'smoke.json',dict(ok=bool(torch.isfinite(loss)) and norm>0,loss=float(loss.detach()),grad_norm=norm,peak_memory_bytes=torch.cuda.max_memory_allocated(),seconds=time.monotonic()-start,model='Qwen3-8B',formal_training=False,synthetic_protocol_check_only=True))
if __name__=='__main__':
    configure();mode=sys.argv[1]
    if mode=='smoke':smoke()
    else:
        gate()
        if mode=='final':final()
        else:getattr(w,mode)()
