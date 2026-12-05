"""Offline reward revision. Not wired into historical GRPO or reward-qualified.

Reference labels remain external evidence. IDs are provenance, not quality.
Costs are bounded engineering preferences, not human-calibrated weights.
"""
from collections import Counter
from copy import deepcopy
import math
from .cluster_episode import execute_page

VERSION = 'cluster-reward-2.0'
DIMENSIONS = ('completeness', 'cleanliness', 'structure', 'title', 'format')


def _blocks(doc):
    if not isinstance(doc, dict) or not isinstance(doc.get('title'), str) or not isinstance(doc.get('blocks'), list):
        raise ValueError('Document requires title and blocks')
    for b in doc['blocks']:
        if not isinstance(b, dict) or not isinstance(b.get('kind'), str) or not isinstance(b.get('text'), str):
            raise ValueError('Block requires kind and text')
    return doc['blocks']


def _identity(b):
    return b['kind'], b['text']


def _structure(b):
    fields = dict(kind=b['kind'])
    if b['kind'] == 'heading':
        fields['heading_level'] = b.get('heading_level')
    if b['kind'] == 'list_item' or b.get('list_type') is not None:
        fields.update(list_type=b.get('list_type'), depth=b.get('depth', 0), ordinal=b.get('ordinal'))
    if b['kind'] == 'footnote':
        fields['footnote_label'] = b.get('footnote_label')
    return tuple(sorted(fields.items()))


def document_quality(candidate, gold, *, match_count=1, runtime_error=False):
    pb, gb = _blocks(candidate), _blocks(gold)
    if not gb:
        raise ValueError('Nonempty independently specified article reference required')
    if type(match_count) is not int or match_count < 0 or type(runtime_error) is not bool:
        raise ValueError('Invalid execution metadata')
    pk, gk = list(map(_identity, pb)), list(map(_identity, gb))
    pc, gc = Counter(pk), Counter(gk)
    matched = sum((pc & gc).values())
    coverage = matched / len(gb)
    purity = matched / len(pb) if pb else 0.
    # Exact order plus meaningful metadata; excludes source_id/ref/XPath.
    structure = pk == gk and list(map(_structure, pb)) == list(map(_structure, gb))
    title = candidate['title'] == gold['title']
    format_ok = [b['text'] for b in pb if b['kind'] == 'code'] == [b['text'] for b in gb if b['kind'] == 'code']
    success = bool(pb) and structure and title and format_ok and match_count == 1 and not runtime_error
    return dict(version=VERSION, dimensions=dict(completeness=coverage, cleanliness=purity,
        structure=float(structure), title=float(title), format=float(format_ok)),
        robustness=float(success), success=success, empty=float(not pb),
        multiple=float(match_count > 1), runtime_error=float(runtime_error),
        no_match=float(match_count == 0), over_deletion=1.-coverage,
        diagnostics=dict(matched_occurrences=matched, predicted_blocks=len(pb), reference_blocks=len(gb),
                         excess_occurrences=sum((pc-gc).values()), missing_occurrences=sum((gc-pc).values())))


def quality(task, rule, indices):
    indices = tuple(indices)
    if not indices:
        raise ValueError('At least one page required')
    rows = []
    for i in indices:
        if rule is None:
            q = document_quality(dict(title='', blocks=[]), task['expected'][i], match_count=0)
        else:
            row = execute_page(task['pages'][i], rule)
            status = row['status']
            extraction = row['extraction'] or dict(title='', blocks=[])
            count = row.get('match_count')
            if type(count) is not int:
                count = 0 if status == 'rule_no_match' else 2 if status == 'rule_ambiguous' else 1
            q = document_quality(extraction, task['expected'][i], match_count=count,
                runtime_error=status in ('runtime_error', 'rule_invalid', 'timeout'))
        rows.append(q)
    dims = {k: sum(r['dimensions'][k] for r in rows)/len(rows) for k in DIMENSIONS}
    return dict(version=VERSION, dimensions=dims, robustness=sum(r['success'] for r in rows)/len(rows),
        success=all(r['success'] for r in rows), over_deletion=1.-dims['completeness'],
        **{k: max(r[k] for r in rows) for k in ('empty', 'multiple', 'runtime_error', 'no_match')})


def reward(q, *, published, steps, output_tokens, invalid, regressions):
    if type(published) is not bool or type(q['success']) is not bool:
        raise ValueError('Boolean publication and success required')
    for n in (steps, output_tokens, invalid, regressions):
        if type(n) is not int or n < 0:
            raise ValueError('Nonnegative integer trajectory counts required')
    vals = list(q['dimensions'].values()) + [q[k] for k in ('robustness', 'empty', 'multiple', 'over_deletion')]
    if set(q['dimensions']) != set(DIMENSIONS) or any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or not 0 <= v <= 1 for v in vals):
        raise ValueError('Finite unit-interval metrics required')
    if q['success'] and (any(q['dimensions'][k] != 1 for k in DIMENSIONS) or q['robustness'] != 1
                         or any(q.get(k, 0) for k in ('empty', 'multiple', 'runtime_error', 'no_match', 'over_deletion'))):
        raise ValueError('Inconsistent success metadata')
    components = {k: .4*q['dimensions'][k] for k in DIMENSIONS}
    components.update(robustness=q['robustness'], publication=1. if published and q['success'] else -1.,
        steps=-min(.06*steps, .75), tokens=-min(.0002*output_tokens, .25),
        empty=-q['empty'], multiple=-q['multiple'], over_deletion=-q['over_deletion'],
        regression=-float(regressions), invalid=-.2*invalid,
        runtime_error=-q.get('runtime_error', 0), no_match=-q.get('no_match', 0))
    if published and not q['success']:
        components['unsafe_publication'] = -5.
    return dict(version=VERSION, value=sum(components.values()), components=components,
                qualification='Offline engineering audit only; not human-calibrated training approval')


def make_task(index, split):
    """Explicit source-generated references, never labels from the extractor."""
    tag = ('main', 'article')[index % 2]
    pages, expected = [], []
    for page in range(6):
        token = f'{split}_{index}_{page}'
        title = 'Guide '+token
        code = chr(10).join(['def ready():', '    if True:', '        return 1'])
        # Document title is stored separately, not duplicated as a body block.
        blocks = [dict(kind='paragraph', text='Introduction '+token+'.'),
                  dict(kind='heading', text='Result', heading_level=2),
                  dict(kind='paragraph', text='Complete result '+token+'.'),
                  dict(kind='list_item', text='First action', list_type='ol', depth=0, ordinal=1),
                  dict(kind='list_item', text='Second action', list_type='ol', depth=0, ordinal=2),
                  dict(kind='code', text=code),
                  dict(kind='footnote', text='Unix note.', footnote_label='[1]')]
        body = ('<h1>'+title+'</h1><p>Introduction '+token+'.</p><h2>Result</h2>'
                '<p>Complete result '+token+'.</p><ol><li>First action</li><li>Second action</li></ol>'
                '<pre>'+code+'</pre><aside role="doc-footnote" id="note"><span class="label">[1]</span><p>Unix note.</p></aside>')
        pages.append(('<html><body><nav>Outside menu</nav><'+tag+'>'+body+'</'+tag+'></body></html>').encode())
        expected.append(dict(title=title, blocks=blocks))
    return dict(id=f'{split}-{index}', split=split, pages=pages, expected=deepcopy(expected),
                rule=dict(version=1, container_xpath='//'+tag, exclude_xpaths=[]),
                reference_origin='Explicit controlled fixture; no extractor-derived gold')
