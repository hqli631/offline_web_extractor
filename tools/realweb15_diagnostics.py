"""Read-only remote diagnostics and algebraic GRPO regrouping check."""
import json, shlex
from tools.stage5_ssh import connect
from tools.realweb_remote import command
from tools.realweb15_prepare import OUT, dump

CODE = r'''
import json,time
from pathlib import Path
import torch
torch.manual_seed(19)
initial=torch.randn(3,5,dtype=torch.float64)
reference=torch.log_softmax(torch.randn(3,5,dtype=torch.float64),-1)
events=[(0,1,.6),(0,3,-1.2),(1,2,.4),(2,4,-.9),(0,1,1.1),(2,0,.2)]
old=torch.log_softmax(initial,-1).detach()-.07
def evaluate(grouped):
    x=initial.clone().requires_grad_();total=0.
    groups={}
    for state,choice,adv in events:groups.setdefault(state,[]).append((choice,adv))
    if not grouped:groups={i:[(state,choice,adv)] for i,(state,choice,adv) in enumerate(events)}
    for key,items in groups.items():
        state=key if grouped else items[0][0]
        lp=torch.log_softmax(x[state],-1);kl=(lp.exp()*(lp-reference[state])).sum();loss=0.
        for item in items:
            choice,adv=item if grouped else item[1:]
            ratio=(lp[choice]-old[state,choice]).exp()
            loss=loss+(-torch.minimum(ratio*adv,ratio.clamp(.85,1.15)*adv)+.04*kl)/17
        loss.backward();total+=float(loss.detach())
    return total,x.grad
a,ag=evaluate(False);b,bg=evaluate(True)
receipt=dict(passed=abs(a-b)<1e-12 and bool(torch.allclose(ag,bg,atol=1e-12,rtol=1e-12)),loss_difference=abs(a-b),max_gradient_difference=float((ag-bg).abs().max()),scope="categorical clipped objective; repeated deterministic state forward regrouping, not bitwise GPU guarantee")
assert receipt["passed"]
root=Path("/root/project3-realweb-v15")
receipt["remote_epoch"]=time.time()
receipt["completed"]=len(list((root/"run15").glob("*/complete.json")))
receipt["wall_seconds"]=time.time()-json.loads((root/"run15/start.json").read_bytes())["started"]
print(json.dumps(receipt))
'''

def main():
    c=connect()
    try:
        r=command(c, "/data/project3-stage5/venv/bin/python -c "+shlex.quote(CODE), 30)
        if r["exit_code"]:raise RuntimeError(r)
        result=json.loads(r["stdout"]);dump(OUT/"grouping_equivalence.json",result);print(json.dumps(result))
        print(command(c,"pgrep -af '[p]ython -u -m tools.realweb15_runtime'; df -h /root; find /root/project3-realweb-v15/run15 -name error.json -print; tail -n 1 /root/project3-realweb-v15/training.log",20))
    finally:c.close()
if __name__=="__main__":main()
