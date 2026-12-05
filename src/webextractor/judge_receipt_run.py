"""Single-use bounded candidate-receipt-v4 executor, no credentials or network implementation."""
from copy import deepcopy
import json

from .judge_candidate_receipt import validate, validate_prompt, VERSION
from .judge_scoped_protocol import title_relations
from .judge_basis_protocol import regions
from .judge_pilot import request_for, digest
from .judge_v13_run import V13Budget, validate_approval


def execute(planned,packets,proposal,transport,*,output,lock,approval,counter,proposal_file_sha256):
    if output.exists() or lock.exists():raise ValueError('Output or lock consumed')
    validate_approval(proposal,approval,proposal_file_sha256)
    if (planned!=proposal['cases'] or len(planned)!=proposal['max_calls']
            or proposal.get('response_protocol')!=VERSION
            or proposal['model']!='qwen3.8-27b' or proposal['thinking'] is not False
            or proposal['max_input_tokens_per_call']!=100000
            or proposal['max_local_input_tokens_per_call']!=98000
            or proposal['max_output_tokens_per_call']!=2200
            or proposal['input_price_cny_per_million']!='3'
            or proposal['output_price_cny_per_million']!='12' or proposal['retries']!=0):
        raise ValueError('Unsupported scoped run configuration')
    prepared=[]
    for i,call in enumerate(planned,1):
        if call['call_index']!=i:raise ValueError('Nonsequential calls')
        prompt=packets[call['case_id']]
        validate_prompt(prompt)
        if (prompt['protocol']['version']!=VERSION or prompt['protocol']['output']['schema_version']!=4
                or prompt.get('article_scope_options')!=regions(prompt)
                or prompt.get('title_scope_relations')!=title_relations(prompt,regions(prompt))):
            raise ValueError('Wrong protocol or unbound source')
        req=request_for(prompt);count=counter(req)
        if (digest(req)!=call['request_sha256'] or count!=call['local_count_receipt']
                or count.get('verified') is not True or count.get('request_sha256')!=digest(req)
                or type(count.get('local_input_tokens')) is not int
                or count['local_input_tokens']!=call['local_input_tokens']
                or not 0<count['local_input_tokens']<=98000):
            raise ValueError('Count/request binding mismatch')
        prepared.append((call,req,prompt))
    # Confirm all reservations can be made before consuming approval, using the
    # same local+2000 and max-output assumptions used by the frozen proposal.
    b=V13Budget(proposal)
    if (sum(c['local_input_tokens']+2000 for c,_,_ in prepared)>b.max_input
            or len(prepared)*2200>b.max_output
            or b.price(sum(c['local_input_tokens']+2000 for c,_,_ in prepared),len(prepared)*2200)>b.max_cost):
        raise ValueError('Plan cannot fit approved reservations')
    lock.parent.mkdir(parents=True,exist_ok=True)
    with lock.open('x',encoding='utf-8') as stream:
        json.dump(dict(state='consumed_no_retry_no_resume',proposal_sha256=proposal_file_sha256),stream)
    result=dict(status='running',response_protocol=VERSION,proposal_sha256=proposal_file_sha256,
        proposal_plan_sha256=digest(proposal),approval_sha256=digest(approval),
        code_sha256=approval.get('code_sha256',{}),cases=[],responses=[],model_calls=0,budget=b.snapshot(),
        cost_basis='API usage multiplied by approved rates; not an invoice',
        quality_gate_passed=False,reward_eligible=False,holdout_processed=False)
    def save():
        output.parent.mkdir(parents=True,exist_ok=True);temp=output.with_suffix('.pending.tmp')
        temp.write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n',encoding='utf-8');temp.replace(output)
    save()
    for call,request,prompt in prepared:
        if b.halted:break
        try:b.begin(call['local_input_tokens'])
        except ValueError:break
        row=dict(call_index=call['call_index'],case_id=call['case_id'],request_sha256=call['request_sha256'],status='reserved')
        response=dict(call_index=call['call_index'],request_sha256=call['request_sha256'])
        result['cases'].append(row);result['responses'].append(response)
        result['model_calls']=b.calls;result['budget']=b.snapshot();save()
        try:envelope=transport(request)
        except Exception:
            b.pending=False;b.halted=True;b.unknown=True;b.reason='request_error_unknown_spend'
            row.update(status='error',error='request_error_details_suppressed')
        else:
            usage=b.finish(envelope);row['usage']=usage
            choices=envelope.get('choices') if isinstance(envelope,dict) else None
            choice=choices[0] if isinstance(choices,list) and len(choices)==1 and isinstance(choices[0],dict) else {}
            message=choice.get('message')
            content=message.get('content') if isinstance(message,dict) else None
            # Never store provider envelope metadata, headers or arbitrary fields.
            content_safe=content if isinstance(content,(str,dict)) else None
            response.update(usage=envelope.get('usage') if isinstance(envelope,dict) else None,
                model=envelope.get('model') if isinstance(envelope,dict) else None,
                finish_reason=choice.get('finish_reason'),content=content_safe)
            if usage is None:row.update(status='error',error=b.reason)
            elif response['model']!=proposal['model'] or response['finish_reason']!='stop':
                b.halted=True;b.reason='model_or_finish_mismatch';row.update(status='error',error=b.reason)
            else:
                try:
                    if not isinstance(message,dict) or message.get('refusal'):raise ValueError('Refusal')
                    checked=validate(content_safe,prompt)
                except (ValueError,TypeError,KeyError):
                    b.halted=True;b.reason='invalid_scoped_assessment';row.update(status='error',error=b.reason)
                else:
                    row.update(status='accepted',assessment=deepcopy(checked['assessment']),scoped_result=checked)
        result['budget']=b.snapshot();save()
        if row['status']!='accepted':break
    result['status']='completed_development_only' if len(result['cases'])==len(planned) and all(
        r['status']=='accepted' for r in result['cases']) else 'stopped'
    result['budget']=b.snapshot();save();return result
