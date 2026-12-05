"""Isolated v9 runtime. Every operation is bounded by the shared job deadline."""
import json,time,gc,sys,traceback,math,random
from pathlib import Path
from copy import deepcopy
from tools import realweb8_protocol as protocol
from tools import realweb9_training as training
from tools import realweb7_grpo as memory
from tools.realweb4_env import dump
ROOT=Path(__file__).resolve().parents[1];RUN=ROOT/'run9';EXP=ROOT/'experiment9'
def setup():
    RUN.mkdir(exist_ok=True);w=protocol.configure(ROOT);w.EXP=EXP;w.RUN=RUN;memory.w=w
    c=w.read(EXP/'config.json');ts=w.tasks();dev=[t for t in ts if t['split']=='validation']
    start=RUN/'start.json'
    if not start.exists():dump(start,dict(started_at=time.time(),cap_seconds=28800))
    remaining=28800-(time.time()-w.read(start)['started_at'])
    if remaining<300:raise TimeoutError('Shared eight-hour deadline')
    return w,c,ts,dev,time.monotonic()+remaining
def free(*objects):
    import torch
    gc.collect();torch.cuda.empty_cache()
def policy(w,path=None,train=False):
    from peft import PeftModel
    b,t=w.load();m=PeftModel.from_pretrained(b,path,is_trainable=train) if path else w.adapter(b) if train else b
    if train:memory.prepare_training(m)
    m.eval();return b,t,m,memory.MemoryPolicy(m,t) if train else w.Policy(m,t)
def selected_sft(w):return w.read(RUN/'sft/receipt.json')['best']
def sample_opd(w,ts,round_no,deadline):
    import torch
    path=None if round_no==1 else str(RUN/'opd'/('round-'+str(round_no-1))/'adapter')
    b,t,m,p=policy(w,path);p.deadline=deadline;states=[];episodes=[]
    for task in [x for x in ts if x['split']=='train']:
        result,ds=w.rollout(task,p);episodes.append(result)
        choices=[d for d in ds if len(d['options'])>1]
        if not choices:continue
        # Rotate focus, but only use student visited states and visible feedback.
        focus=(len(states)+round_no)%3
        pool=[d for d in choices if (d['state']['rule'] is None if focus==0 else bool(d['state']['feedback'] and not d['state']['feedback']['passed']) if focus==1 else d['state']['validation'] is not None)] or choices
        d=pool[0];s=d['state'];from tools.realweb5_common import digest
        states.append(dict(state_id=digest([task['id'],s]),task_id=task['id'],site_id=task['site_id'],state=s,options=d['options'],
            bucket='initial_selection' if s['rule'] is None else 'repair_selection' if s['feedback'] and not s['feedback']['passed'] else 'workflow'))
    dump(RUN/'opd'/('states-'+str(round_no)+'.json'),states);dump(RUN/'opd'/('episodes-'+str(round_no)+'.json'),episodes)
    del b,t,m,p;free()
def update_opd(w,c,dev,round_no,deadline):
    import torch
    from tools.realweb5_common import epoch_order
    path=None if round_no==1 else str(RUN/'opd'/('round-'+str(round_no-1))/'adapter')
    b,t,m,p=policy(w,path,True);p.deadline=deadline;out=RUN/'opd'/('round-'+str(round_no));out.mkdir(parents=True,exist_ok=True)
    fresh=w.read(EXP/('opd-labels-'+str(round_no)+'.json'));history=[]
    for i in range(1,round_no):history+=w.read(EXP/('opd-labels-'+str(i)+'.json'))
    rng=random.Random(17+round_no);take=min(len(history),math.ceil(len(fresh)*.3/.7));rng.shuffle(history);rows=fresh+history[:take]
    if not rows:raise ValueError('No accepted OPD labels')
    opt=torch.optim.AdamW([v for v in m.parameters() if v.requires_grad],lr=2e-5)
    initial={n:v.detach().cpu().clone() for n,v in m.named_parameters() if v.requires_grad};steps=0
    for ep in range(2):
        order=epoch_order(rows,17,ep)
        for cursor in range(0,len(order),4):
            if steps>=60 or time.monotonic()>deadline-300:break
            batch=[rows[i] for i in order[cursor:cursor+4]];opt.zero_grad();value=0.
            for row in batch:
                loss=w.target_loss(p,row)/len(batch);loss.backward();value+=float(loss.detach())
            norm=float(torch.nn.utils.clip_grad_norm_(m.parameters(),1));opt.step();steps+=1
            w.emit(out/'loss.jsonl',dict(step=steps,loss=value,grad_norm=norm))
    cp=out/'adapter';w.save(m,t,None,cp,dict(step=steps));m.eval();stats=w.evaluate(dev,p,'OPD round '+str(round_no),out/'development.jsonl');stats['path']=str(cp)
    delta=sum(float((v.detach().cpu().float()-initial[n].float()).abs().sum()) for n,v in m.named_parameters() if n in initial)
    dump(out/'receipt.json',dict(round=round_no,labels=len(fresh),replay=take,steps=steps,parameter_delta=delta,metrics=stats))
    del loss,opt,p,m,b;free()
def main():
    mode=sys.argv[1];w,c,ts,dev,deadline=setup();started=time.time()
    try:
        if mode=='smoke':
            from tools import realweb7_runtime as sm
            # Smoke starts from a fresh base adapter, never an old trained model.
            b,t,m,p=policy(w,train=True);cp=RUN/'fresh-smoke-base';w.save(m,t,None,cp,{});del b,t,m,p;free()
            sm.RUN=RUN;sm.smoke(w,dict(path=str(cp)),min(deadline,time.monotonic()+900))
        elif mode=='baseline':
            b,t,m,p=policy(w);p.deadline=deadline;stats=w.evaluate(dev,p,'Qwen3-8B base',RUN/'development-base.jsonl');dump(RUN/'baseline.json',stats)
        elif mode=='sft':
            rows=[json.loads(s) for s in (EXP/'train.jsonl').read_text(encoding='utf8').splitlines()]
            training.run_sft(w,rows,dev,w.read(RUN/'baseline.json'),c,min(deadline,time.monotonic()+7200),RUN/'sft')
        elif mode=='grpo':
            sft=selected_sft(w)
            if not sft:dump(RUN/'grpo/receipt.json',dict(stop='no_quality_eligible_sft',skipped=True));return
            b,t,m,p=policy(w,sft['path']);p.deadline=deadline;anchors={}
            for task in [x for x in ts if x['split']=='train']:anchors[task['id']]=w.rollout(task,p)[0]
            dump(RUN/'grpo/anchors.json',anchors);del b,t,m,p;free()
            screens=[];end=min(deadline,time.monotonic()+10800)
            # Short screens need earlier measurements than the formal run.
            screen_config=deepcopy(c);screen_config['grpo']['eval_every_effective_groups']=4
            for lr in c['grpo']['lr_grid']:
                r=training.run_grpo(w,sft,ts,anchors,screen_config,min(end,time.monotonic()+1500),RUN/('screen-'+str(lr)),lr,8);screens.append(r)
            def rank(r):
                eligible=[x for x in r['checks'] if x['score100']>=sft['score100']-1 and x['unsafe_publications']<=sft['unsafe_publications']]
                return max((x['score100'] for x in eligible),default=-1e9)
            i=max(range(len(screens)),key=lambda i:rank(screens[i]));dump(RUN/'screens.json',screens)
            training.run_grpo(w,sft,ts,anchors,c,end,RUN/'grpo',c['grpo']['lr_grid'][i],64)
        elif mode=='opd-sample':sample_opd(w,ts,int(sys.argv[2]),min(deadline,time.monotonic()+1200))
        elif mode=='opd-update':update_opd(w,c,dev,int(sys.argv[2]),min(deadline,time.monotonic()+1800))
        else:raise ValueError('Unknown operation')
        dump(RUN/('done-'+mode+('-'+sys.argv[2] if len(sys.argv)>2 else '')+'.json'),dict(completed=True,seconds=time.time()-started))
    except Exception as exc:
        traceback.print_exc();dump(RUN/('error-'+mode+'.json'),dict(error_type=type(exc).__name__,seconds=time.time()-started));raise
if __name__=='__main__':main()
