"""User-approved local pre-count; provider usage remains the billing meter."""
import hashlib
import json
from pathlib import Path

from .judge_pilot import MODEL, digest

TOKENIZER_SHA256 = "0997f410c57a1f4e53b09e4be8f4a172d90edd9564368fb0847030937229b9f3"
COMMIT = "3756181"
LOCAL_LIMIT = 98000
CLOUD_LIMIT = 100000


class LocalCounter:
    def __init__(self, directory):
        self.directory = Path(directory)
        self.tokenizer_path = self.directory / "tokenizer.json"
        self.config_path = self.directory / "tokenizer_config.json"
        raw = self.tokenizer_path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != TOKENIZER_SHA256:
            raise ValueError("Tokenizer SHA256 mismatch")
        config_raw = self.config_path.read_bytes()
        self.config = json.loads(config_raw)
        self.config_sha256 = hashlib.sha256(config_raw).hexdigest()
        template_path = self.directory / "chat_template.jinja"
        embedded = self.config.get("chat_template")
        external = template_path.read_text(encoding="utf-8") if template_path.exists() else None
        if embedded and external and embedded != external:
            raise ValueError("Conflicting chat templates")
        self.template = external or embedded
        if not isinstance(self.template, str) or not self.template.strip():
            raise ValueError("Chat template missing; message-template tokens cannot be counted")
        self.template_sha256 = hashlib.sha256(self.template.encode()).hexdigest()
        from tokenizers import Tokenizer
        from jinja2.sandbox import ImmutableSandboxedEnvironment
        from jinja2 import StrictUndefined, nodes
        from jinja2.ext import Extension
        class GenerationSpan(Extension):
            # HF's generation tag annotates spans; it does not change text.
            tags = {"generation"}
            def parse(self, parser):
                line = next(parser.stream).lineno
                body = parser.parse_statements(["name:endgeneration"], drop_needle=True)
                return nodes.CallBlock(self.call_method("render_span"), [], [], body).set_lineno(line)
            def render_span(self, caller):
                return caller()
        self.tokenizer = Tokenizer.from_file(str(self.tokenizer_path))
        # Explicitly disable any limits persisted in the tokenizer snapshot.
        self.tokenizer.no_truncation()
        self.tokenizer.no_padding()
        environment = ImmutableSandboxedEnvironment(
            trim_blocks=True, lstrip_blocks=True, undefined=StrictUndefined,
            extensions=[GenerationSpan])
        def raise_exception(message):
            raise ValueError("Chat template rejected messages")
        environment.globals["raise_exception"] = raise_exception
        environment.filters["tojson"] = lambda value, **kwargs: json.dumps(
            value, ensure_ascii=False, **kwargs)
        self.renderer = environment.from_string(self.template)

    def __call__(self, request):
        if (request.get("model") != MODEL or request.get("enable_thinking") is not False
                or set(request) != {"model", "messages", "enable_thinking", "max_tokens", "temperature"}
                or request["max_tokens"] != 2200 or request["temperature"] != 0):
            raise ValueError("Unsupported request for pinned local counter")
        messages = request["messages"]
        if (not isinstance(messages, list) or len(messages) != 2
                or [m.get("role") for m in messages] != ["system", "user"]
                or any(set(m) != {"role", "content"} or not isinstance(m["content"], str)
                       for m in messages)):
            raise ValueError("Expected complete system and user text messages")
        rendered = self.renderer.render(
            messages=messages, tools=None, add_generation_prompt=True,
            enable_thinking=False, bos_token=self.config.get("bos_token"),
            eos_token=self.config.get("eos_token"),
            pad_token=self.config.get("pad_token"))
        if any(m["content"] not in rendered for m in messages):
            raise ValueError("Chat template omitted or transformed message content")
        local_count = len(self.tokenizer.encode(rendered, add_special_tokens=False).ids)
        if not 0 < local_count <= LOCAL_LIMIT:
            raise ValueError("Local pre-count exceeds 98000; dispatch blocked")
        return {"verified": True, "model": MODEL, "request_sha256": digest(request),
                "basis": "user_approved_local_tokenizer_with_2000_token_margin",
                "local_input_tokens": local_count, "local_limit": LOCAL_LIMIT,
                "input_upper_bound": CLOUD_LIMIT,
                "bound_is_provider_guarantee": False,
                "tokenizer_sha256": TOKENIZER_SHA256,
                "tokenizer_config_sha256": self.config_sha256,
                "chat_template_sha256": self.template_sha256,
                "declared_commit": COMMIT,
                "commit_provenance": "user_supplied_not_independently_verified",
                "declared_tokenizer_name": "Qwen3Tokenizer",
                "configured_tokenizer_class": self.config.get("tokenizer_class"),
                "rendered_chat_sha256": hashlib.sha256(rendered.encode()).hexdigest(),
                "add_generation_prompt": True, "enable_thinking": False,
                "billing_meter": "provider_usage_only"}
