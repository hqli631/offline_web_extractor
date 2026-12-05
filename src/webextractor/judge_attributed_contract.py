"""Explicit scope compatibility and title whitespace observations, without rescoring."""
from copy import deepcopy
import re

from . import judge_attributed_evidence as base
from .judge_pilot import digest

VERSION = 'judge-attributed-contract-2.6.0-experimental'
CONSTRAINTS = [
    'SOURCE ATTRIBUTION: shared words with navigation/footer do not alone imply emitted noise. '
    'Check the entire candidate block against selected source nodes before attributing a short '
    'substring to an outside region. Exact block matches are lexical evidence only, not quality labels.',
    'SCOPE COMPATIBILITY: scope_compatibility lists each structural body/title pair and its '
    'forbidden_exclude_refs. If you select that title, NONE of those exclusions may be selected. '
    'Choosing a source title does not require copying it into candidate body blocks. '
    'The separate candidate.title field already carries the title. Do NOT exclude a source header '
    'solely to avoid duplicate title output. Exclusions describe irrelevant source content, not '
    'output serialization. Retain a title-bearing header if its heading is the selected source title. '
    'Choose source boundaries from meaning; these compatibility entries are NOT article labels. '
    'If boundaries cannot be resolved, return uncertain scope instead of an illegal combination.',
    'TITLE WHITESPACE: for an ordinary heading rendered with normal HTML whitespace, folding only '
    'ASCII HTML whitespace (space, tab, CR, LF, form-feed) and trimming it is harmless and merits '
    'no title penalty on its own. title_whitespace_observations are lexical observations, NOT a '
    'title selection or semantic score. Consider CSS/preformatted context when relevant. Preserve '
    'words, numbering, punctuation and meaning; missing words or numbers still count as defects. '
    'NEVER apply title whitespace folding to code indentation or preformatted text. '
    'All evidence quotes must remain exact original registered strings, never normalized quotes.'
]


def fold_title(text):
    return re.sub(r'[ \t\r\n\f]+', ' ', text).strip(' \t\r\n\f')


def observations(prompt):
    regions = {r['ref']: r for r in prompt['article_scope_options']}
    compatibility = []
    for menu in prompt['scope_menus']:
        for title in menu['legal_title_refs']:
            compatibility.append(dict(body_ref=menu['body_ref'], title_ref=title,
                forbidden_exclude_refs=[ref for ref in menu['legal_exclude_refs']
                    if title in regions[ref]['source_refs']]))
    titles = {row['title_ref'] for row in compatibility}
    whitespace = [dict(source_ref=n['ref'], candidate_ref='p:title',
        exact_equal=n['text'] == prompt['candidate']['title'],
        ascii_html_whitespace_equal=fold_title(n['text']) == fold_title(prompt['candidate']['title']))
        for n in prompt['source']['nodes'] if n['ref'] in titles]
    return compatibility, whitespace


def project(prompt):
    old = deepcopy(prompt)
    old.pop('scope_compatibility', None)
    old.pop('title_whitespace_observations', None)
    old['protocol']['version'] = base.VERSION
    old['protocol']['constraints'] = [c for c in old['protocol']['constraints'] if c not in CONSTRAINTS]
    return old


def upgrade(prompt, *, max_prompt_chars=500000, max_prompt_bytes=2097152):
    base.validate_prompt(prompt)
    new = deepcopy(prompt)
    new['scope_compatibility'], new['title_whitespace_observations'] = observations(new)
    new['protocol']['version'] = VERSION
    new['protocol']['constraints'].extend(CONSTRAINTS)
    import json
    raw = json.dumps(new, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()
    receipt = dict(version=VERSION, model_calls=0, prompt_chars=len(raw.decode()), prompt_bytes=len(raw),
                   prompt_sha256=digest(new), quality_gate_passed=False, reward_eligible=False)
    if receipt['prompt_chars'] > max_prompt_chars or len(raw) > max_prompt_bytes:
        return None, dict(receipt, status='blocked', reason='scope_contract_prompt_limit')
    return new, dict(receipt, status='prepared_offline')


def validate_prompt(prompt):
    if prompt['protocol']['version'] != VERSION:
        raise ValueError('Scope contract protocol required')
    base.validate_prompt(project(prompt))
    compatibility, whitespace = observations(prompt)
    if (prompt.get('scope_compatibility') != compatibility
            or prompt.get('title_whitespace_observations') != whitespace
            or any(prompt['protocol']['constraints'].count(c) != 1 for c in CONSTRAINTS)):
        raise ValueError('Scope/title contract drift')


def validate(content, prompt):
    validate_prompt(prompt)
    checked = base.validate(content, project(prompt))
    checked.update(version=VERSION, scope_compatibility_verified=True,
                   title_whitespace_is_observation_only=True)
    return checked
