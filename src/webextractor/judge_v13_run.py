"""Single-use v1.3 development runner with an explicit approval gate."""
from decimal import Decimal
import json
from pathlib import Path

from .judge_pilot import request_for, digest, registry_for
from .judge_response_protocol import assess
from .qwen_provider import _valid_usage


class V13Budget:
    def __init__(self, proposal):
        self.max_calls=proposal['max_calls']
        self.max_input=proposal['max_total_input_tokens']
        self.max_output=proposal['max_total_output_tokens']
        self.max_cost=Decimal(proposal['max_cost_cny'])
        self.calls=0; self.inputs=0; self.outputs=0; self.unknown=False
        self.pending=False; self.halted=False; self.reason=None
        self.reserved=None

    @staticmethod
    def price(inp,out):
        return Decimal(inp)*Decimal('0.000003')+Decimal(out)*Decimal('0.000012')

    def begin(self, local):
        if self.pending or self.halted: raise ValueError('Budget is closed')
        if type(local) is not int or not 0 < local <= 98000: raise ValueError('Local input limit')
        if (self.calls >= self.max_calls or self.inputs+local+2000>self.max_input
                or self.outputs+2200>self.max_output
                or self.price(self.inputs+local+2000,self.outputs+2200)>self.max_cost):
            self.halted=True; self.reason='reservation_exceeds_budget'; raise ValueError(self.reason)
        self.calls += 1; self.pending=True; self.reserved=local+2000

    def finish(self, envelope):
        if not self.pending: raise ValueError('No pending request')
        usage=_valid_usage(envelope.get('usage')) if isinstance(envelope,dict) else None
        if usage is None or usage['total_tokens']!=usage['input_tokens']+usage['output_tokens']:
            self.pending=False; self.halted=True; self.unknown=True; self.reason='missing_or_invalid_usage'; return None
        self.inputs += usage['input_tokens']; self.outputs += usage['output_tokens']; self.pending=False
        cost=self.price(self.inputs,self.outputs)
        if usage['input_tokens']>100000 or usage['input_tokens']>self.reserved or usage['output_tokens']>2200 or self.inputs>self.max_input or self.outputs>self.max_output or cost>self.max_cost:
            self.halted=True; self.reason='reported_budget_limit'; return None
        if (self.calls >= self.max_calls or usage['input_tokens']>=100000
                or usage['output_tokens']>=2200 or self.inputs >= self.max_input
                or self.outputs >= self.max_output or cost >= self.max_cost):
            self.halted=True; self.reason='budget_limit_reached'
        return usage

    def snapshot(self):
        cost=self.price(self.inputs,self.outputs)
        return dict(attempted_calls=self.calls,reported_input_tokens=self.inputs,
                    reported_output_tokens=self.outputs,known_cost_cny=str(cost),
                    actual_cost_cny=None if self.unknown or self.pending else str(cost),
                    unknown_usage=self.unknown or self.pending,
                    pending=self.pending,halted=self.halted,stop_reason=self.reason)


def validate_approval(proposal, approval, proposal_file_sha256):
    if (not isinstance(approval,dict)
            or approval.get('proposal_sha256')!=proposal_file_sha256
            or approval.get('proposal_plan_sha256')!=digest(proposal)):
        raise ValueError('Approval does not bind exact proposal')
    if approval.get('model')!=proposal['model'] or approval.get('max_calls')!=proposal['max_calls']:
        raise ValueError('Approval model/call mismatch')
    if approval.get('source')!='user_chat_reply' or not approval.get('approval_text'):
        raise ValueError('Explicit user approval required')
    if approval.get('budget')!={k:proposal[k] for k in (
            'max_total_input_tokens','max_total_output_tokens','max_cost_cny',
            'max_input_tokens_per_call','max_local_input_tokens_per_call','max_output_tokens_per_call',
            'input_price_cny_per_million','output_price_cny_per_million')}:
        raise ValueError('Exact budget approval required')


def execute(planned, packets, proposal, transport, *, output, lock, approval, counter,
            proposal_file_sha256):
    """Execute once. Transport exceptions halt with unknown spend and no retry."""
    if output.exists() or lock.exists(): raise ValueError('Output or lock already exists')
    validate_approval(proposal,approval,proposal_file_sha256)
    if len(planned)!=proposal['max_calls']: raise ValueError('Call count mismatch')
    if (proposal['model']!='qwen3.8-27b' or proposal['thinking'] is not False
            or proposal['max_input_tokens_per_call']!=100000
            or proposal['max_local_input_tokens_per_call']!=98000
            or proposal['max_output_tokens_per_call']!=2200
            or proposal['input_price_cny_per_million']!='3'
            or proposal['output_price_cny_per_million']!='12' or proposal['retries']!=0
            or planned!=proposal['cases']):
        raise ValueError('Unsupported request settings')
    prepared=[]
    for index,call in enumerate(planned,1):
        if call['call_index']!=index:raise ValueError('Nonsequential plan')
        prompt=packets[call['case_id']]
        if ('gold' in prompt or prompt['source']['truncated']
                or prompt['protocol']['mode']!='source_only'):
            raise ValueError('Development source-only full source required')
        req=request_for(prompt);count=counter(req)
        if (digest(req)!=call['request_sha256'] or count!=call['local_count_receipt']
                or count.get('verified') is not True or count.get('request_sha256')!=digest(req)
                or count['local_input_tokens']!=call['local_input_tokens']):
            raise ValueError('Frozen local count mismatch')
        prepared.append((call,req,registry_for(prompt)))
    budget=V13Budget(proposal)
    lock.parent.mkdir(parents=True,exist_ok=True)
    with lock.open('x',encoding='utf-8') as stream:
        json.dump(dict(state='consumed_no_retry_no_resume',proposal_sha256=proposal_file_sha256),stream)
    report=dict(status='running',proposal_sha256=proposal_file_sha256,
                proposal_plan_sha256=digest(proposal),approval_sha256=digest(approval),
                code_sha256=approval.get('code_sha256',{}),
                cost_basis='API usage multiplied by approved rates; not an invoice',
                cases=[],responses=[],budget=budget.snapshot(),model_calls=0,
                reward_eligible=False,quality_gate_passed=False,holdout_processed=False)
    def save():
        output.parent.mkdir(parents=True,exist_ok=True)
        temp=output.with_suffix('.pending.tmp')
        temp.write_text(json.dumps(report,ensure_ascii=False,indent=2)+chr(10),encoding='utf-8')
        temp.replace(output)
    save()
    for call,req,registry in prepared:
        if budget.halted: break
        code=call['case_id']
        try:budget.begin(call['local_input_tokens'])
        except ValueError:break
        row=dict(call_index=call['call_index'],case_id=code,request_sha256=call['request_sha256'],status='reserved')
        report['cases'].append(row); report['budget']=budget.snapshot()
        report['model_calls']=budget.calls
        normalized=dict(call_index=call['call_index'],request_sha256=call['request_sha256'])
        report['responses'].append(normalized)
        save()
        try:
            envelope=transport(req)
        except Exception:
            budget.pending=False; budget.halted=True; budget.unknown=True; budget.reason='request_error_unknown_spend'
            row.update(status='error',error='request_error_details_suppressed')
        else:
            usage=budget.finish(envelope); row['usage']=usage
            choices=envelope.get('choices') if isinstance(envelope,dict) else None
            choice=choices[0] if isinstance(choices,list) and len(choices)==1 and isinstance(choices[0],dict) else {}
            message=choice.get('message')
            normalized.update(usage=envelope.get('usage') if isinstance(envelope,dict) else None,
                              model=envelope.get('model') if isinstance(envelope,dict) else None,
                              finish_reason=choice.get('finish_reason'),
                              content=message.get('content') if isinstance(message,dict) else None)
            if usage is None:
                row.update(status='error',error=budget.reason)
            elif normalized['model']!=proposal['model'] or normalized['finish_reason']!='stop':
                budget.halted=True; budget.reason='model_or_finish_mismatch'; row.update(status='error',error=budget.reason)
            else:
                try:
                    if not isinstance(message,dict) or message.get('refusal'):raise ValueError('Missing message or refusal')
                    assessment,_=assess(normalized['content'],registry)
                except (ValueError,TypeError,KeyError):
                    budget.halted=True; budget.reason='invalid_assessment'; row.update(status='error',error=budget.reason)
                else:
                    row.update(status='accepted',assessment=assessment)
        report['model_calls']=budget.calls;report['budget']=budget.snapshot(); save()
        if row['status']!='accepted': break
    report['status']='completed_development_only' if len(report['cases'])==len(planned) and all(r['status']=='accepted' for r in report['cases']) else 'stopped'
    report['budget']=budget.snapshot(); save(); return report
