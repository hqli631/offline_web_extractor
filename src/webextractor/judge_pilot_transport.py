"""One-shot Beijing DashScope transport retaining usage before schema parsing."""
import json
import os
from urllib.request import Request, build_opener, ProxyHandler

from .qwen_provider import DEFAULT_ENDPOINT, MAX_RESPONSE_BYTES, _NoRedirect, _strict_object


def configured_key():
    key = os.getenv("QWEN_API_KEY") or os.getenv("DASHSCOPE_API_KEY")
    if os.name == "nt" and not key:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as registry:
            for name in ("QWEN_API_KEY", "DASHSCOPE_API_KEY"):
                try:
                    key = winreg.QueryValueEx(registry, name)[0]
                except FileNotFoundError:
                    continue
                if key:
                    break
    if not isinstance(key, str) or not key.strip():
        raise ValueError("Qwen API key is not configured")
    return key.strip()


class PilotTransport:
    def __init__(self, *, key=None, timeout=180, opener=None):
        self.key = key or configured_key()
        self.timeout = timeout
        self.opener = opener or build_opener(_NoRedirect(), ProxyHandler({}))

    def __call__(self, body):
        request = Request(
            DEFAULT_ENDPOINT, data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json",
                     "Authorization": "Bearer " + self.key}, method="POST")
        # No retry. HTTP/network exceptions are suppressed by the executor.
        with self.opener.open(request, timeout=self.timeout) as response:
            raw = response.read(MAX_RESPONSE_BYTES + 1)
        if len(raw) > MAX_RESPONSE_BYTES:
            raise ValueError("Provider response exceeded byte limit")
        return json.loads(raw.decode("utf-8"), object_pairs_hook=_strict_object)
