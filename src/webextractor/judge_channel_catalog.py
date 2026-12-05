"""Channel-specific evidence IDs; lossless projection into frozen schema8."""
from copy import deepcopy
from . import judge_compact_total as base
from .judge_response_protocol import decode
from .judge_pilot import digest

VERSION = 'judge-channel-catalog-4.6.0-experimental'
GUIDANCE = ('CHANNEL-TYPED EVIDENCE IDS: Return schema_version=9. Source evidence IDs '
    'must start with js: and candidate evidence IDs with jp:. Choose only IDs '
    'from the supplied catalog; never place js: in candidate_evidence_ids or jp: '
    'in source_evidence_ids. These prefixes are transport types, not quality labels. '
    'The source/candidate content, exact quotes, scope and scoring rules remain '
    'unchanged. At most eight IDs total per dimension. No old j: ID is accepted. '
    'CONTENT VERSUS LOCATION: The locked boundary is a provisional container, not '
    'a requirement to emit every descendant. Standalone page maintenance timestamps, '
    'publication/update metadata and administrative contact controls are not missing '
    'article content solely because they occur inside that container. Read their '
    'purpose. Retain dates or contact details when they are the article subject or '
    'necessary substantive information (for example a contact page or chronology). '
    'Do not classify a meaningful article summary as navigation merely because it '
    'uses a sidebar class. Keep the locked scope unchanged; use semantic judgment '
    'for scores and uncertainty for unsupported claims. No automatic score repair.')

def names(prompt):
    catalog = base.project(prompt)['candidate_judge_evidence_catalog']
    return {row['evidence_id']: ('js:' if row['ref'].startswith('s:') else 'jp:') + row['evidence_id'].split(':')[1] for row in catalog}

def rename_table(table, mapping):
    rows = base.unpack(table)
    for row in rows:row['evidence_id'] = mapping[row['evidence_id']]
    return base.pack(rows)

def lock_prompt(prompt, receipt):
    value = base.lock_prompt(prompt, receipt)
    mapping = names(value)
    value['candidate_judge_evidence_catalog'] = rename_table(value['candidate_judge_evidence_catalog'], mapping)
    value['protocol']['version'] = VERSION
    value['protocol']['constraints'].append(GUIDANCE)
    value['protocol']['output']['schema_version'] = 9
    for dimension in value['protocol']['output']['assessment']['dimensions'].values():
        dimension['source_evidence_ids'] = ['js:N']
        dimension['candidate_evidence_ids'] = ['jp:N']
    return value

def project(prompt):
    value = deepcopy(prompt)
    if value['protocol']['version'] != VERSION or value['protocol']['constraints'].count(GUIDANCE) != 1:raise ValueError('Channel protocol drift')
    value['protocol']['version'] = base.VERSION
    value['protocol']['constraints'].remove(GUIDANCE)
    if value['protocol']['output']['schema_version'] != 9:raise ValueError('Schema9 prompt required')
    value['protocol']['output']['schema_version'] = 8
    for dimension in value['protocol']['output']['assessment']['dimensions'].values():
        if dimension['source_evidence_ids'] != ['js:N'] or dimension['candidate_evidence_ids'] != ['jp:N']:raise ValueError('Channel template drift')
        dimension['source_evidence_ids'] = ['j:N']
        dimension['candidate_evidence_ids'] = ['j:N']
    rows = base.unpack(value['candidate_judge_evidence_catalog'])
    reverse = {}
    for row in rows:
        key = row['evidence_id']
        prefix = 'js:' if row['ref'].startswith('s:') else 'jp:'
        if type(key) is not str or not key.startswith(prefix) or not key[len(prefix):].isdigit():raise ValueError('Catalog channel mismatch')
        reverse[key] = 'j:' + key[len(prefix):]
    value['candidate_judge_evidence_catalog'] = rename_table(value['candidate_judge_evidence_catalog'], reverse)
    if names(value) != {old:new for new,old in reverse.items()}:raise ValueError('Channel mapping drift')
    return value, reverse

def validate_locked(content, prompt, receipt):
    projected, reverse = project(prompt)
    value, _ = decode(content)
    if type(value.get('schema_version')) is not int or value['schema_version'] != 9:raise ValueError('Schema9 response required; no migration')
    converted = deepcopy(value); converted['schema_version'] = 8
    for dimension in converted['assessment']['dimensions'].values():
        for channel,prefix in (('source','js:'),('candidate','jp:')):
            ids = dimension[channel + '_evidence_ids']
            if not isinstance(ids,list) or any(type(key) is not str or not key.startswith(prefix) or key not in reverse for key in ids):raise ValueError('Evidence channel mismatch')
            dimension[channel + '_evidence_ids'] = [reverse[key] for key in ids]
    checked = base.validate_locked(converted, projected, receipt)
    checked.update(version=VERSION,channel_response=deepcopy(value),channel_catalog_sha256=digest(prompt['candidate_judge_evidence_catalog']),exact_id_mapping_only=True)
    return checked
