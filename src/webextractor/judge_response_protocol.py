"""Opt-in response decoding for future pilot batches; never repairs JSON."""
import json

from .qwen_provider import _strict_object

VERSION = "judge-response-json-fence-1.0.0"
MAX_CHARS = 200000


def decode(value):
    """Accept a JSON object, plain JSON text or one complete JSON fence.

    No substring extraction, recursive decoding, truncation repair or coercion.
    Evidence/schema validation must still follow decoding.
    """
    if isinstance(value, dict):
        return value, {"protocol": VERSION, "envelope": "object"}
    if not isinstance(value, str) or not value.strip() or len(value) > MAX_CHARS:
        raise ValueError("Invalid response content type or size")
    text = value.strip()
    envelope = "plain_json"
    if text.startswith("```"):
        lines = text.splitlines()
        if (len(lines) < 3 or lines[0] not in ("```json", "```")
                or lines[-1] != "```"):
            raise ValueError("Incomplete or unsupported JSON fence")
        text = "\n".join(lines[1:-1]).strip()
        envelope = "json_fence" if lines[0] == "```json" else "unlabelled_fence"
    def reject_constant(value):
        raise ValueError("Nonfinite JSON constant")
    parsed = json.loads(text, object_pairs_hook=_strict_object, parse_constant=reject_constant)
    if not isinstance(parsed, dict):
        raise ValueError("Response must be one JSON object")
    return parsed, {"protocol": VERSION, "envelope": envelope}


def assess(value, registry):
    from .judge_pilot import assess as strict_assess
    parsed, audit = decode(value)
    return strict_assess(parsed, registry), audit
