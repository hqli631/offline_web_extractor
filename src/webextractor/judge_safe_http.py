"""Allowlisted HTTP rejection diagnostics; raw bodies never leave memory."""
import hashlib
import json
from urllib.error import HTTPError
from urllib.request import build_opener,ProxyHandler
from .qwen_provider import _NoRedirect
from .judge_diagnostic_transport import DiagnosticPilotTransport


def inspect_error(raw):
    result=dict(body_bytes=len(raw),body_sha256=hashlib.sha256(raw).hexdigest(),
                provider_error_category='unclassified')
    try:
        body=json.loads(raw.decode('utf-8'));error=body.get('error',body)
        if not isinstance(error,dict):return result
        code=error.get('code','');message=error.get('message','')
        text=(str(code)+' '+str(message)).lower()
        # Emit only constants. No provider message, code, URL, request ID or headers.
        patterns=(('content_filter',('data_inspection','datainspection','data inspection','inappropriate','content_filter','sensitive content')),
                  ('context_limit',('context_length','maximum context','input length','token limit')),
                  ('rate_limit',('rate_limit','rate limit','too many requests')),
                  ('authentication',('invalid_api_key','unauthorized','authentication')),
                  ('model_unavailable',('model_not_found','model not found','model does not exist')),
                  ('invalid_parameter',('invalid_parameter','invalid parameter','invalid_request_error')))
        for label,terms in patterns:
            if any(term in text for term in terms):
                result['provider_error_category']=label;break
    except (ValueError,UnicodeError,AttributeError,TypeError):pass
    return result


class SafeHttpTransport(DiagnosticPilotTransport):
    def __init__(self,*,error_path,opener=None,**kwargs):
        self.error_path=error_path;self.http_errors=[]
        with error_path.open('x',encoding='utf-8') as stream:json.dump(dict(version=1,events=[]),stream)
        owner=self
        underlying=opener or build_opener(_NoRedirect(),ProxyHandler({}))
        class InspectingOpener:
            def open(self,*args,**kw):
                try:return underlying.open(*args,**kw)
                except HTTPError as error:
                    try:raw=error.read(65537)
                    except Exception:raw=b''
                    fact=inspect_error(raw)
                    fact.update(call_index=len(owner.events),http_status=error.code,
                                body_truncated=len(raw)>65536)
                    owner.http_errors.append(fact)
                    owner.error_path.write_text(json.dumps(dict(version=1,events=owner.http_errors),indent=2),encoding='utf-8')
                    raise
        super().__init__(opener=InspectingOpener(),**kwargs)
