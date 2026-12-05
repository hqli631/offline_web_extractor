"""Offline full-source Judge input preparation; no provider or reward wiring.

Resource limits are engineering ceilings, never model context/token claims.
The frozen v1.2 protocol is reused; a full-source scope is a new experimental
input configuration requiring its own calibration before use.
"""
from __future__ import annotations

import hashlib
import json
from lxml import html

from .rubrics_judge import build_prompt, JUDGE_VERSION
from .rubrics_v2 import _document

VERSION = "full-source-preflight-0.1.0"
MAX_SOURCE_BYTES = 10 * 1024 * 1024
NODE_QUERY = '//h1 | //h2 | //h3 | //h4 | //h5 | //h6 | //p | //li | //pre | //dt | //dd | //td | //th'


def _positive_int(value, name):
    if type(value) is not int or value < 1:
        raise ValueError(name + " must be a positive integer")


def prepare_full_source(source, predicted, gold=None, *, max_source_chars=200000,
                        max_prompt_chars=300000, max_prompt_bytes=1048576):
    """Return (prompt or None, registry, audit). Never shorten source/blocks.

    A prepared prompt still requires a model-specific tokenizer, approved
    context/reserved-output check, budget and quality calibration. Full source
    means all lxml-serialized HTML, not rendered/JS content or a semantic gold.
    """
    for name, value in (("max_source_chars", max_source_chars),
                        ("max_prompt_chars", max_prompt_chars),
                        ("max_prompt_bytes", max_prompt_bytes)):
        _positive_int(value, name)
    _document(predicted, "predicted")
    if "blocks" not in predicted:
        raise ValueError("Candidate blocks required")
    if gold is not None:
        _document(gold, "gold")
        if "blocks" not in gold:
            raise ValueError("Gold blocks required")
    payload = source.encode("utf-8") if isinstance(source, str) else source
    if not isinstance(payload, bytes) or not payload.strip() or len(payload) > MAX_SOURCE_BYTES:
        raise ValueError("Source must be nonempty HTML within 10 MiB")
    tree = html.document_fromstring(payload, parser=html.HTMLParser(no_network=True))
    serialized = html.tostring(tree, encoding="unicode")
    selected = [n for n in tree.xpath(NODE_QUERY)
                if not any(a.tag in ("script", "style", "noscript") for a in n.iterancestors())
                and ''.join(n.itertext()).strip()]
    audit = {"version": VERSION, "judge_version": JUDGE_VERSION,
             "mode": "source_only" if gold is None else "with_gold",
             "source_sha256": hashlib.sha256(payload).hexdigest(),
             "serialized_source_sha256": hashlib.sha256(serialized.encode()).hexdigest(),
             "source_bytes": len(payload), "serialized_source_chars": len(serialized),
             "candidate_blocks": len(predicted["blocks"]),
             "gold_blocks": None if gold is None else len(gold["blocks"]),
             "eligible_source_nodes": len(selected), "indexed_source_nodes": 0,
             "status": "blocked", "reason": None,
             "source_truncated": None, "full_serialized_html_in_prompt": False,
             "prompt_chars": None, "prompt_utf8_bytes": None, "prompt_sha256": None,
             "limits": {"source_chars": max_source_chars, "prompt_chars": max_prompt_chars,
                        "prompt_utf8_bytes": max_prompt_bytes},
             "model_context_verified": False, "execution_ready": False,
             "reward_eligible": False, "model_calls": 0, "network_fetches": 0}
    if len(serialized) > max_source_chars:
        audit["reason"] = "source_limit_exceeded"
        return None, {}, audit
    try:
        prompt, registry, meta = build_prompt(payload, predicted, gold,
                                             max_source_chars=max(1, len(serialized)),
                                             max_prompt_chars=max_prompt_chars)
    except ValueError as exc:
        if str(exc) != "Prompt exceeds budget; use explicit source/window limits":
            raise
        audit["reason"] = "prompt_char_limit_exceeded"
        return None, {}, audit
    # Extend the frozen protocol's first-200 node index in this experimental
    # input builder only. Preserve document order and exact text/DOM paths.
    # No label, expected score or candidate alignment selects source evidence.
    nodes = []
    for index, node in enumerate(selected):
        ref = f"s:{index}"
        text = ''.join(node.itertext())
        registry[ref] = text
        nodes.append({"ref": ref, "xpath": tree.getroottree().getpath(node),
                      "tag": node.tag, "text": text})
    prompt["source"]["nodes"] = nodes
    audit["indexed_source_nodes"] = len(nodes)
    audit["source_truncated"] = meta["source_truncated"]
    # HTML coverage and node-index coverage are separate invariants. The base
    # builder's node cap has been replaced above; verify HTML independently.
    audit["full_serialized_html_in_prompt"] = prompt["source"]["html"] == serialized
    if not audit["full_serialized_html_in_prompt"] or meta["source_truncated"]:
        audit["reason"] = "unexpected_source_coverage_loss"
        return None, {}, audit
    encoded = json.dumps(prompt, ensure_ascii=False, sort_keys=True).encode()
    audit.update(prompt_chars=len(encoded.decode("utf-8")), prompt_utf8_bytes=len(encoded),
                 prompt_sha256=hashlib.sha256(encoded).hexdigest())
    if audit["prompt_chars"] > max_prompt_chars:
        audit["reason"] = "expanded_source_nodes_exceed_prompt_limit"
        return None, {}, audit
    if len(encoded) > max_prompt_bytes:
        audit["reason"] = "prompt_byte_limit_exceeded"
        return None, {}, audit
    audit.update(status="prepared_offline", reason="context_and_budget_verification_required")
    return prompt, registry, audit
