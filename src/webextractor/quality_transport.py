"""One-shot transport with append-only local receipts; never retries inference."""
import json,time
from urllib.error import HTTPError
from urllib.request import Request,build_opener,ProxyHandler
from .judge_pilot import digest
from .judge_pilot_transport import configured_key
from .judge_diagnostic_transport import category
from .qwen_provider import DEFAULT_ENDPOINT,MAX_RESPONSE_BYTES,_NoRedirect,_strict_object

def provider_failure(error):
    if not isinstance(error,HTTPError):return None
    try:
        raw=error.read(65537)
        if len(raw)>65536:return 'oversize_error'
        obj=json.loads(raw.decode('utf8'));value=obj.get('error',obj)
        code=str(value.get('code',''));message=str(value.get('message','')).lower()
    except Exception:return 'unclassified'
    # Allowlisted categories only: never save message, request body, URL or headers.
    for terms,category_name in ((('arrearage','insufficient_quota','balance','overdue','quota exhausted'),'account_or_quota'),(('datainspection','data_inspection','inappropriate','sensitive'),'content_inspection'),(('invalid_api_key','invalidapikey','authentication'),'authentication'),(('rate_limit','ratelimit','throttl'),'rate_limit'),(('invalidparameter','invalid_parameter','invalid_request','badrequest'),'invalid_parameter')):
        if any(t in (code+' '+message).lower() for t in terms):return category_name
    return 'unclassified'

class Transport:
    def __init__(self,folder,key=None):
        self.key=key or configured_key();self.path=folder/'transport.jsonl'
        with self.path.open('x',encoding='utf-8'):pass
        self.opener=build_opener(_NoRedirect(),ProxyHandler({}));self.last=0
    def record(self,value):
        with self.path.open('a',encoding='utf-8') as stream:
            stream.write(json.dumps(value,separators=(',',':'))+chr(10));stream.flush()
    def __call__(self,body):
        delay=30-(time.monotonic()-self.last)
        if delay>0:time.sleep(delay)
        self.last=time.monotonic();identity=digest(body)
        self.record(dict(stage='begin',request_sha256=identity))
        request=Request(DEFAULT_ENDPOINT,data=json.dumps(body,ensure_ascii=False).encode('utf-8'),headers={'Content-Type':'application/json','Authorization':'Bearer '+self.key},method='POST')
        try:
            with self.opener.open(request,timeout=600) as response:
                raw=response.read(MAX_RESPONSE_BYTES+1)
            if len(raw)>MAX_RESPONSE_BYTES:raise ValueError('Response byte limit')
            envelope=json.loads(raw.decode('utf-8'),object_pairs_hook=_strict_object)
            if not isinstance(envelope,dict):raise ValueError('Envelope not object')
        except Exception as error:
            self.record(dict(stage='error',request_sha256=identity,error_type=type(error).__name__,category=category(error),http_status=error.code if isinstance(error,HTTPError) else None,provider_failure=provider_failure(error)))
            raise RuntimeError('One-shot request failed; sanitized journal retained') from None
        self.record(dict(stage='returned',request_sha256=identity,usage=envelope.get('usage'),response_bytes=len(raw)))
        return envelope
