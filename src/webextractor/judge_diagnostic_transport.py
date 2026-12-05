"""One-shot transport with allowlisted, credential-free lifecycle receipts.

The frozen PilotTransport is intentionally unchanged. No retries, provider
headers, error messages, bodies or URLs are written to these receipts.
"""
import json
import math
import socket
import ssl
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, build_opener, ProxyHandler

from .judge_pilot import digest
from .judge_pilot_transport import configured_key
from .qwen_provider import DEFAULT_ENDPOINT, MAX_RESPONSE_BYTES, _NoRedirect, _strict_object


def category(error):
    """Never stringify an exception: even its reason may contain secrets."""
    if isinstance(error, HTTPError):
        return 'http_error'
    reason = error.reason if isinstance(error, URLError) else error
    if isinstance(reason, (TimeoutError, socket.timeout)):
        return 'timeout'
    if isinstance(reason, ssl.SSLError):
        return 'tls_error'
    if isinstance(reason, socket.gaierror):
        return 'dns_error'
    if isinstance(reason, ConnectionError):
        return 'connection_error'
    if isinstance(reason, OSError):
        return 'os_error'
    if isinstance(reason, (UnicodeError, ValueError)):
        return 'decode_or_contract_error'
    return 'other_error'


class DiagnosticPilotTransport:
    def __init__(self, *, receipt_path, key=None, timeout=180, opener=None, clock=time.monotonic):
        if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not math.isfinite(timeout) or not 0 < timeout <= 300:
            raise ValueError('Invalid transport timeout')
        self.path = Path(receipt_path)
        self.key = key or configured_key()
        self.timeout = timeout
        self.opener = opener or build_opener(_NoRedirect(), ProxyHandler({}))
        self.clock = clock
        self.events = []
        # Claim the output once, before any request is sent.
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open('x', encoding='utf-8') as stream:
            json.dump(dict(version=1, events=[]), stream)

    def _save(self):
        temp = self.path.with_suffix(self.path.suffix + '.pending')
        temp.write_text(json.dumps(dict(version=1, events=self.events), indent=2) + '\n', encoding='utf-8')
        temp.replace(self.path)

    def __call__(self, body):
        started = self.clock()
        data = json.dumps(body, ensure_ascii=False).encode('utf-8')
        row = dict(call_index=len(self.events) + 1, request_sha256=digest(body),
                   request_bytes=len(data), timeout_seconds=self.timeout,
                   stage='open', status='pending', elapsed_ms=0,
                   response_bytes=0, error_category=None, http_status=None)
        self.events.append(row)
        self._save()
        request = Request(DEFAULT_ENDPOINT, data=data,
            headers={'Content-Type':'application/json', 'Authorization':'Bearer ' + self.key}, method='POST')
        try:
            with self.opener.open(request, timeout=self.timeout) as response:
                row.update(stage='read', http_status=response.status)
                row['elapsed_ms'] = max(0, round((self.clock() - started) * 1000))
                self._save()
                raw = response.read(MAX_RESPONSE_BYTES + 1)
                row.update(stage='decode', response_bytes=len(raw))
                if len(raw) > MAX_RESPONSE_BYTES:
                    raise ValueError('Provider response exceeded byte limit')
                result = json.loads(raw.decode('utf-8'), object_pairs_hook=_strict_object)
                if not isinstance(result, dict):
                    raise ValueError('Provider envelope must be an object')
        except Exception as error:
            row.update(status='error', error_category=category(error))
            if isinstance(error, HTTPError):
                row['http_status'] = error.code
            raise RuntimeError('One-shot transport failed; see sanitized receipt') from None
        else:
            row.update(stage='complete', status='returned')
            return result
        finally:
            row['elapsed_ms'] = max(0, round((self.clock() - started) * 1000))
            self._save()
