"""Sequential one-shot transport with a minimum start interval and safe rate categories."""
import json,time
from urllib.error import HTTPError
from urllib.request import build_opener,ProxyHandler
from .qwen_provider import _NoRedirect
from .judge_diagnostic_transport import DiagnosticPilotTransport
from .judge_rate_diagnostic import inspect_rate_error

class PacedTransport:
    def __init__(self,*,receipt_path,error_path,min_interval=60,opener=None,clock=time.monotonic,sleep=time.sleep,key=None):
        if type(min_interval) is not int or not 0<=min_interval<=60:raise ValueError('Interval invalid')
        self.clock=clock;self.sleep=sleep;self.last=None;self.interval=min_interval
        self.errors=[];self.error_path=error_path
        with error_path.open('x',encoding='utf-8') as f:json.dump(dict(version=1,events=[]),f)
        owner=self;delegate=opener or build_opener(_NoRedirect(),ProxyHandler({}))
        class Opener:
            def open(self,*args,**kwargs):
                try:return delegate.open(*args,**kwargs)
                except HTTPError as error:
                    try:raw=error.read(65537)
                    except Exception:raw=b''
                    owner.errors.append(dict(inspect_rate_error(raw),http_status=error.code))
                    error_path.write_text(json.dumps(dict(version=1,events=owner.errors)),encoding='utf-8')
                    raise
        self.transport=DiagnosticPilotTransport(receipt_path=receipt_path,opener=Opener(),key=key)

    def __call__(self,request):
        if self.last is not None:
            remaining=self.interval-(self.clock()-self.last)
            if remaining>0:self.sleep(min(remaining,60))
        self.last=self.clock()
        return self.transport(request)
