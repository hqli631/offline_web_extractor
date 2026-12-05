"""Allowlisted rate-limit subtypes; provider messages never leave memory."""
import json
from .judge_safe_http import inspect_error

def inspect_rate_error(raw):
    result=inspect_error(raw)
    result['limit_kind']='unknown'
    try:
        body=json.loads(raw.decode('utf-8'));error=body.get('error',body)
        if not isinstance(error,dict):return result
        value=(str(error.get('code',''))+' '+str(error.get('message',''))).lower()
        groups=(('quota_or_balance',('insufficient_quota','arrearage','balance','quota exhausted','quota exceeded')),
                ('daily_tokens',('tokens per day','daily token','limit_tpd','token per day','tokens_per_day')),
                ('minute_tokens',('tokens per minute','token per minute','limit_tpm','tokens_per_minute')),
                ('request_frequency',('requests per minute','request rate','requests_per_minute','limit_rpm')),
                ('concurrency',('concurrent','concurrency')),
                ('capacity',('overloaded','capacity','system busy')))
        for kind,words in groups:
            if any(w in value for w in words):result['limit_kind']=kind;break
    except (ValueError,UnicodeError,AttributeError,TypeError):pass
    return result
