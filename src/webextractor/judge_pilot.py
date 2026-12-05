"""Single-use sequential pilot execution. No network or credentials in this module.

The caller supplies a deployment-verified counter and a transport returning
the raw provider envelope. Usage is accounted before content validation.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from .judge_call_budget import JudgeCallBudget
from .qwen_provider import _strict_object, _valid_usage
from .rubrics_judge import QwenJudgeProvider, validate_assessment

MODEL = "qwen3.8-27b"


def messages_for(prompt):
    return [{"role": "system", "content": QwenJudgeProvider.system_message},
            {"role": "user", "content": json.dumps(
                prompt, ensure_ascii=False, separators=(",", ":"))}]


def request_for(prompt):
    return {"model": MODEL, "messages": messages_for(prompt),
            "temperature": 0, "enable_thinking": False, "max_tokens": 2200}


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                     separators=(",", ":")).encode()).hexdigest()


def registry_for(prompt):
    registry = {"s:html": prompt["source"]["html"]}
    for node in prompt["source"]["nodes"]:
        ref = node["ref"]
        if ref in registry:
            raise ValueError("Duplicate source reference")
        registry[ref] = node["text"]
    candidate = prompt["candidate"]
    registry[candidate["title_ref"]] = candidate["title"]
    for block in candidate["blocks"]:
        if block["ref"] in registry:
            raise ValueError("Duplicate candidate reference")
        registry[block["ref"]] = block["text"]
    return registry


def assess(content, registry):
    if isinstance(content, str):
        content = json.loads(content, object_pairs_hook=_strict_object)
    assessment = validate_assessment(content, registry)
    dims = assessment["dimensions"].values()
    assessment["decision"] = ("fail" if any(
        d["severity"] in ("major", "critical") for d in dims) else "uncertain")
    assessment["needs_human_review"] = True
    assessment["scope"] = "Source-only provisional judgement"
    return assessment


def _save(path, report):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n",
                   encoding="utf-8")
    tmp.replace(path)


def execute(cases, counter, transport, *, output: Path, approval_lock: Path,
            prior_budget=None, response_protocol=None):
    """Execute only after all four inputs have verified pre-count receipts.

    Counter is a trusted adapter, never a user-supplied count file. The lock
    belongs to the approval, not the output; a crash must not reset spend.
    No resume or retry is allowed. Exceptions never expose transport details.
    """
    if output.exists() or approval_lock.exists():
        raise ValueError("Pilot output or approval lock already exists")
    budget = prior_budget if prior_budget is not None else JudgeCallBudget(MODEL)
    if (budget.model != MODEL or budget.pending or budget.halted or budget.unknown_spend
            or not 0 <= budget.calls < 4):
        raise ValueError("Invalid cumulative budget")
    expected_count = 4 - budget.calls
    if len(cases) != expected_count or len({c["case_id"] for c in cases}) != expected_count:
        raise ValueError("Distinct cases must match remaining approved calls")
    if response_protocol not in (None, "judge-response-json-fence-1.0.0"):
        raise ValueError("Unsupported response protocol")
    prepared = []
    # Validate every input and count before reserving or dispatching inference.
    for case in cases:
        prompt = case["prompt"]
        if (case["split"] != "development" or "gold" in prompt
                or prompt["protocol"]["mode"] != "source_only"
                or prompt["source"]["truncated"]):
            raise ValueError("Pilot boundary violation")
        registry = registry_for(prompt)
        request = request_for(prompt)
        count = counter(request)
        if (not isinstance(count, dict) or count.get("verified") is not True
                or count.get("model") != MODEL
                or count.get("request_sha256") != digest(request)
                or not isinstance(count.get("basis"), str) or not count["basis"].strip()
                or type(count.get("input_upper_bound")) is not int
                or not 0 < count["input_upper_bound"] <= 100000):
            raise ValueError("Unverified deployment pre-count or input over limit")
        if "local_input_tokens" in count and (
                type(count["local_input_tokens"]) is not int
                or not 0 < count["local_input_tokens"] <= 98000):
            raise ValueError("Local pre-count exceeds 98000; dispatch blocked")
        prepared.append((case, request, registry, count))
    approval_lock.parent.mkdir(parents=True, exist_ok=True)
    # Exclusive creation prevents competing runners spending the same approval.
    with approval_lock.open("x", encoding="utf-8") as handle:
        json.dump({"state": "consumed_do_not_resume",
                   "requests": [digest(x[1]) for x in prepared]}, handle)
    output.parent.mkdir(parents=True, exist_ok=True)
    report = {"model": MODEL, "thinking": False, "cases": [],
              "prior_budget": budget.snapshot(),
              "response_protocol": response_protocol or "strict-json-v1",
              "reward_eligible": False, "quality_gate_passed": False,
              "holdout_processed": False, "status": "running",
              "budget": budget.snapshot()}
    _save(output, report)
    for case, request, registry, count in prepared:
        if budget.halted:
            break
        budget.begin(input_upper_bound=count["input_upper_bound"])
        row = {"case_id": case["case_id"], "request_sha256": digest(request),
               "precount": count, "status": "reserved", "assessment": None}
        report["cases"].append(row)
        report["budget"] = budget.snapshot()
        _save(output, report)
        try:
            payload = transport(request)
        except Exception:
            budget.abort()
            row.update(status="error", error="request_error_details_suppressed")
        else:
            # Only response data is retained; no headers, key or request object.
            usage = _valid_usage(payload.get("usage")) if isinstance(payload, dict) else None
            choices = payload.get("choices") if isinstance(payload, dict) else None
            choice = choices[0] if isinstance(choices, list) and choices else None
            choice = choice if isinstance(choice, dict) else {}
            model = payload.get("model") if isinstance(payload, dict) else None
            finish = choice.get("finish_reason")
            message = choice.get("message")
            content = message.get("content") if isinstance(message, dict) else None
            row.update(usage=usage, provider_usage=payload.get("usage") if isinstance(payload, dict) else None,
                       returned_model=model, finish_reason=finish, raw_content=content)
            # Persist known usage even if JSON, schema or references are invalid.
            counted = budget.finish({"model": model, "finish_reason": finish, "usage": usage})
            report["budget"] = budget.snapshot()
            _save(output, report)
            if not counted:
                row.update(status="error", error=budget.reason)
            else:
                try:
                    if isinstance(message, dict) and message.get("refusal"):
                        raise ValueError("Refusal")
                    if response_protocol is None:
                        row.update(assessment=assess(content, registry), status="accepted")
                    else:
                        from .judge_response_protocol import assess as assess_v2
                        assessment, decoding = assess_v2(content, registry)
                        row.update(assessment=assessment, decoding=decoding, status="accepted")
                except (ValueError, TypeError, KeyError):
                    row.update(status="error", error="invalid_assessment")
                    # Stop after an invalid assessment; never repair by extra calls.
                    budget.halted = True
                    budget.reason = "invalid_assessment"
        report["budget"] = budget.snapshot()
        _save(output, report)
        if row["status"] != "accepted":
            break
    report["status"] = ("completed_pilot_only" if len(report["cases"]) == expected_count
                        and all(r["status"] == "accepted" for r in report["cases"])
                        else "stopped")
    report["budget"] = budget.snapshot()
    _save(output, report)
    return report
