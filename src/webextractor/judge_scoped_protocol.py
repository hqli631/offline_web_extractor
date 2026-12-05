"""Opt-in scope plus assessment protocol; no duplicated model basis or transport.

DOM relations establish locations, never article membership or semantic quality.
Frozen v1.7 responses are not migrated or repaired by this module.
"""
from copy import deepcopy
import hashlib
import json

from lxml import html

from .judge_basis_protocol import regions
from .judge_consistency import inspect_assessment
from .judge_evidence_facts import prepare as typed_prepare, assess
from .judge_response_protocol import decode

VERSION = 'judge-scoped-1.8.0-experimental'
HEADINGS = {'h1', 'h2', 'h3', 'h4', 'h5', 'h6'}
NOISE = {'nav', 'aside', 'footer', 'form'}


def title_relations(prompt, options):
    """Allow only contained headings or a directly preceding heading/header."""
    tree = html.document_fromstring(prompt['source']['html'], parser=html.HTMLParser(no_network=True))
    nodes = {tree.getroottree().getpath(n): n for n in tree.iter() if isinstance(n.tag, str)}
    headings = [n for n in prompt['source']['nodes'] if n['tag'] in HEADINGS]
    result = []
    for region in options:
        body = nodes[region['xpath']]
        previous = body.getprevious()
        while previous is not None and not isinstance(previous.tag, str):
            previous = previous.getprevious()
        for heading in headings:
            node = nodes[heading['xpath']]
            ancestry = [node, *node.iterancestors()]
            if any(n.tag in NOISE or n.get('role') in ('navigation', 'contentinfo', 'complementary') for n in ancestry):
                continue
            if heading['ref'] in region['source_refs']:
                relation = 'inside_body'
            elif (previous is not None and not (previous.tail or '').strip() and
                  (previous is node or previous.tag == 'header' and previous in node.iterancestors())):
                # Only a single heading in an adjacent header is unambiguous structurally.
                if previous.tag == 'header' and sum(1 for n in previous.iter() if n.tag in HEADINGS) != 1:
                    continue
                relation = 'preceding_sibling_heading_or_header'
            else:
                continue
            result.append(dict(body_ref=region['ref'], title_ref=heading['ref'], relation=relation))
    return result


def prepare(prompt, *, max_prompt_chars=500000, max_prompt_bytes=2097152):
    new, audit = typed_prepare(prompt, max_prompt_chars=max_prompt_chars, max_prompt_bytes=max_prompt_bytes)
    if new is None:
        return None, audit
    options = regions(new)
    new['article_scope_options'] = options
    new['title_scope_relations'] = title_relations(new, options)
    policy = new['protocol']
    policy['version'] = VERSION
    assessment_output = deepcopy(policy['output'])
    policy['constraints'] = [c for c in policy['constraints'] if not c.startswith('Use exactly five dimensions.')]
    policy['constraints'].extend([
        'Return exactly schema_version=3, scope, assessment. No basis object or duplicate evidence lists. '
        'assessment is schema_version=1 with exactly five dimensions, each with score, status, severity, reason, evidence. '
        'Every scored/partial dimension still requires valid source evidence and exact registered quotes.',
        'scope has exactly body_ref, exclude_refs, title_ref, status, reason. Select body_ref from article_scope_options; '
        'exclude_refs are up to 8 distinct strict descendant region refs. If unresolved use body_ref=null, '
        'exclude_refs=[], title_ref=null, status=uncertain. DOM locations are not trusted article labels.',
        'title_ref is null or a heading paired with body_ref in title_scope_relations, and cannot be excluded. '
        'A directly preceding sibling heading or single-heading header may title the body. These pairs are structural '
        'possibilities only; select based on source meaning. Never select navigation or footer headings.',
        'EMPTY BODY BRANCH: if candidate body_text_empty is true, structure AND format must each have '
        'status=unscored, score=null, severity=unknown, evidence=[]. Never use not_applicable for empty body. '
        'Score completeness, cleanliness and title independently from actual source. When meaningful article content '
        'exists, completeness=0/critical. Empty output alone is not contamination. Only format may otherwise be not_applicable.',
        'Keep evidence solely inside each assessment dimension. No evidence is added or repaired by the evaluator. '
        'A legal scope or exact quote is not proof of semantic correctness. Return brief reasons, no hidden reasoning.'
    ])
    policy['output'] = dict(schema_version=3, scope=dict(body_ref='d:N|null', exclude_refs=['d:N'],
        title_ref='s:N|null', status='resolved|uncertain', reason='brief source-based boundary reason'),
        assessment=assessment_output)
    raw = json.dumps(new, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()
    receipt = dict(version=VERSION, status='prepared_offline', prompt_chars=len(raw.decode()), prompt_bytes=len(raw),
        prompt_sha256=hashlib.sha256(raw).hexdigest(), model_calls=0, quality_gate_passed=False, reward_eligible=False)
    if receipt['prompt_chars'] > max_prompt_chars or len(raw) > max_prompt_bytes:
        receipt.update(status='blocked', reason='scoped_prompt_limit')
        return None, receipt
    return new, receipt


def validate(content, prompt):
    value, decoding = decode(content)
    if (set(value) != {'schema_version', 'scope', 'assessment'}
            or type(value['schema_version']) is not int or value['schema_version'] != 3):
        raise ValueError('Scoped schema_version=3 envelope required')
    options = regions(prompt)
    relations = title_relations(prompt, options)
    if prompt.get('article_scope_options') != options or prompt.get('title_scope_relations') != relations:
        raise ValueError('Scope catalogue changed')
    checked = assess(value['assessment'], prompt)['assessment']
    scope = value['scope']
    if not isinstance(scope, dict) or set(scope) != {'body_ref', 'exclude_refs', 'title_ref', 'status', 'reason'}:
        raise ValueError('Invalid scope schema')
    if (scope['status'] not in ('resolved', 'uncertain') or type(scope['reason']) is not str
            or not scope['reason'].strip() or len(scope['reason']) > 600):
        raise ValueError('Invalid scope reason/status')
    byref = {r['ref']: r for r in options}
    body, title, excluded = scope['body_ref'], scope['title_ref'], scope['exclude_refs']
    if body is not None and (type(body) is not str or body not in byref):
        raise ValueError('Unknown body region')
    if (not isinstance(excluded, list) or len(excluded) > 8 or any(type(r) is not str or r not in byref for r in excluded)
            or len(set(excluded)) != len(excluded)):
        raise ValueError('Invalid exclusions')
    if body is None:
        if scope['status'] != 'uncertain' or excluded or title is not None:
            raise ValueError('Unresolved body cannot establish exclusions/title')
    elif any(not byref[r]['xpath'].startswith(byref[body]['xpath'] + '/') for r in excluded):
        raise ValueError('Exclusion outside body')
    excluded_refs = {s for r in excluded for s in byref[r]['source_refs']}
    selected = set(byref[body]['source_refs']) - excluded_refs if body is not None else set()
    if title is not None and (type(title) is not str or title in excluded_refs or
            not any(r['body_ref'] == body and r['title_ref'] == title for r in relations)):
        raise ValueError('Title outside allowed relation')
    if prompt['evidence_facts']['facts']['body_text_empty']:
        for name in ('structure', 'format'):
            if checked['dimensions'][name]['status'] != 'unscored':
                raise ValueError('Empty body requires unscored structure and format')
    findings = []
    def flag(code, dimension, locations):
        findings.append(dict(code=code, dimension=dimension, locations=locations, corrected_score=None))
    if body is None or scope['status'] == 'uncertain':
        flag('article_scope_unresolved', None, [])
    if title is None and checked['dimensions']['title']['status'] in ('scored', 'partial'):
        flag('scored_title_without_selected_source_heading', 'title', [])
    facts = prompt['evidence_facts']['facts']
    source = {n['ref']: n for n in prompt['source']['nodes']}
    if body is not None and checked['dimensions']['completeness']['score'] == 4:
        unmatched = [r for r in facts['source_refs_without_exact_block_match'] if r in selected and r != title
                     and source[r]['tag'] in ('p', 'li', 'pre', 'dt', 'dd')]
        if unmatched:
            flag('selected_scope_nodes_without_exact_output_match', 'completeness', unmatched)
    consistency = inspect_assessment(prompt, checked)
    severe = any(d['severity'] in ('major', 'critical') for d in checked['dimensions'].values())
    return dict(version=VERSION, status='fail' if severe else 'uncertain', original_response=deepcopy(value),
        assessment=checked, scope_selected_source_refs=sorted(selected), scope_findings=findings,
        consistency=consistency, decoding=decoding, evidence_locations_valid=True,
        source_scope_is_model_interpretation=True, semantic_entailment_proven=False,
        quality_gate_passed=False, reward_eligible=False, model_calls=0, human_case_review_required=False)


def evaluate(content, prompt):
    try:
        return validate(content, prompt)
    except (ValueError, TypeError, KeyError):
        return dict(version=VERSION, status='error', error='invalid_scoped_schema_or_evidence', assessment=None,
                    quality_gate_passed=False, reward_eligible=False, model_calls=0)
