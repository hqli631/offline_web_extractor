"""Sequential development-only Judge run under the separate 15-call approval.

No network or credentials here. Old four-call pilot/budget stay frozen.
"""
from decimal import Decimal
import json
from pathlib import Path

from .judge_call_budget import JudgeCallBudget
from .judge_pilot import MODEL, request_for, digest, registry_for
from .judge_response_protocol import assess
from .qwen_provider import _valid_usage


class DefectBudget:
    def __init__(self):
        self.calls=0;self.inputs=0;self.outputs=0;self.cost=Decimal('0')
        self.pending=False;self.halted=False;self.unknown=False;self.reason=None
        self.reserved=None

    def halt(self, reason, unknown=False):
        self.pending=False;self.halted=True;self.reason=reason
        self.unknown=self.unknown or unknown
        return False

    def begin(self, local):
        if self.pending or self.halted:raise ValueError('Budget already pending or halted')
        if type(local) is not int or not 0<local<=98000:raise ValueError('Local input over limit')
        reserve=local+2000
        if (self.calls>=15 or self.inputs+reserve>188357 or self.outputs+2200>33000
            or self.cost+JudgeCallBudget.price(reserve,2200)>Decimal('0.97')):
            self.halt('reservation_exceeds_budget');raise ValueError(self.reason)
        self.calls+=1;self.pending=True;self.reserved=reserve

    def finish(self, model, finish, usage):
        if not self.pending:raise ValueError('No pending request')
        if (not isinstance(usage,dict) or any(type(usage.get(k)) is not int or usage[k]<0
            for k in ('input_tokens','output_tokens','total_tokens'))
            or usage['total_tokens']!=usage['input_tokens']+usage['output_tokens']):
            return self.halt('missing_or_invalid_usage',True)
        inp=usage['input_tokens'];out=usage['output_tokens']
        self.inputs+=inp;self.outputs+=out;self.cost+=JudgeCallBudget.price(inp,out)
        self.pending=False
        if (inp>100000 or inp>self.reserved or out>2200 or self.inputs>188357
            or self.outputs>33000 or self.cost>Decimal('0.97')):
            return self.halt('reported_usage_exceeds_limit')
        if model!=MODEL:return self.halt('returned_model_mismatch')
        if finish!='stop':return self.halt('incomplete_model_response')
        if (self.calls>=15 or inp>=100000 or out>=2200 or self.inputs>=188357
            or self.outputs>=33000 or self.cost>=Decimal('0.97')):
            self.halt('budget_limit_reached')
        return True

    def snapshot(self):
        return dict(attempted_calls=self.calls,reported_input_tokens=self.inputs,
            reported_output_tokens=self.outputs,known_cost_cny=str(self.cost),
            total_cost_cny=None if self.unknown else str(self.cost),unknown_spend=self.unknown,
            pending=self.pending,halted=self.halted,stop_reason=self.reason,
            invoice_verified=False)


def save(path, report):
    temp=path.with_suffix('.pending.tmp')
    temp.write_text(json.dumps(report,ensure_ascii=False,indent=2)+chr(10),encoding='utf-8')
    temp.replace(path)


def execute(cases, counter, transport, *, output, lock, binding):
    if output.exists() or lock.exists():raise ValueError('Output or approval already consumed')
    if (len(cases)!=15 or [c['blind_code'] for c in cases]
        !=[f'D{i:02d}' for i in range(1,14)]+['D02','D02']):
        raise ValueError('Expected exact approved case order')
    prepared=[]
    for c in cases:
        prompt=c['prompt_data']
        if ('gold' in prompt or prompt['protocol']['mode']!='source_only'
            or prompt['source']['truncated']):raise ValueError('Prompt boundary violation')
        req=request_for(prompt);count=counter(req)
        if (count.get('verified') is not True or count['request_sha256']!=digest(req)
            or count['local_input_tokens']!=c['local_input_tokens']
            or count!=c['local_count_receipt']):raise ValueError('Frozen local count mismatch')
        if type(count['local_input_tokens']) is not int or not 0<count['local_input_tokens']<=98000:
            raise ValueError('Local input over limit')
        prepared.append((c,req,count,registry_for(prompt)))
    if sum(x[2]['local_input_tokens'] for x in prepared)!=158357:
        raise ValueError('Approved count total mismatch')
    lock.parent.mkdir(parents=True,exist_ok=True)
    with lock.open('x',encoding='utf-8') as f:
        json.dump(dict(state='consumed_no_retry_no_resume',binding=binding),f)
    b=DefectBudget()
    report=dict(status='running',model=MODEL,thinking=False,cases=[],binding=binding,
        quality_gate_passed=False,reward_eligible=False,holdout_processed=False,budget=b.snapshot())
    output.parent.mkdir(parents=True,exist_ok=True);save(output,report)
    for c,req,count,registry in prepared:
        if b.halted:break
        try:b.begin(count['local_input_tokens'])
        except ValueError:break
        row=dict(blind_code=c['blind_code'],call_index=c['call_index'],replicate=c['replicate'],
            request_sha256=digest(req),local_input_tokens=count['local_input_tokens'],
            status='reserved',assessment=None)
        report['cases'].append(row);report['budget']=b.snapshot();save(output,report)
        try:payload=transport(req)
        except Exception:
            b.halt('request_error_unknown_spend',True)
            row.update(status='error',error='request_error_details_suppressed')
        else:
            usage=_valid_usage(payload.get('usage')) if isinstance(payload,dict) else None
            choices=payload.get('choices') if isinstance(payload,dict) else None
            choice=choices[0] if isinstance(choices,list) and choices and isinstance(choices[0],dict) else {}
            msg=choice.get('message');content=msg.get('content') if isinstance(msg,dict) else None
            model=payload.get('model') if isinstance(payload,dict) else None
            finish=choice.get('finish_reason')
            row.update(usage=usage,provider_usage=payload.get('usage') if isinstance(payload,dict) else None,
                       returned_model=model,finish_reason=finish,raw_content=content)
            counted=b.finish(model,finish,usage)
            report['budget']=b.snapshot();save(output,report)
            if not counted:row.update(status='error',error=b.reason)
            else:
                try:
                    if isinstance(msg,dict) and msg.get('refusal'):raise ValueError('Refusal')
                    assessment,decoding=assess(content,registry)
                    row.update(status='accepted',assessment=assessment,decoding=decoding)
                except (ValueError,TypeError,KeyError):
                    b.halt('invalid_assessment');row.update(status='error',error='invalid_assessment')
        report['budget']=b.snapshot();save(output,report)
        if row['status']!='accepted':break
    report['status']='completed_development_only' if len(report['cases'])==15 and all(
        c['status']=='accepted' for c in report['cases']) else 'stopped'
    report['budget']=b.snapshot();save(output,report)
    return report
