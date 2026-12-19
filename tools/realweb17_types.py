"""Attribute exact-text structure disagreements without changing rules or scores."""
import json
from collections import Counter, defaultdict
from hashlib import sha256

from lxml import html

from src.webextractor.agent_rules import _elements
from tools import realweb8_protocol as v8
from tools.realweb16_rsi import ROOT, TASKS, read
from tools.realweb17_candidates import OUT, qualified, raw_page, write_once
from tools.realweb17_labels import visible


def missing_typed_positions(raw, output, silver, rule):
    """Distinguish missing exact text outside the XPath from other mismatches."""
    root = html.document_fromstring(raw, parser=html.HTMLParser(no_network=True, encoding='utf8'))
    tree = root.getroottree()
    scope, = _elements(root, rule['container_xpath'], 'container')
    excluded = {n for xp in rule['exclude_xpaths'] for n in _elements(scope, xp, 'exclusion')}
    norm = lambda s: ' '.join(s.split())
    source = defaultdict(list)
    for node in root.xpath('//li|//h2|//h3|//h4|//h5|//h6'):
        if visible(node) and not node.xpath('.//p|.//li|.//ul|.//ol'):
            txt = norm(node.text_content())
            if len(txt) >= 12:
                source[txt].append(node)
    found = Counter(norm(b['text']) for b in output['blocks'])
    expected = Counter(norm(b['text']) for b in silver['blocks'])
    for b in silver['blocks']:
        if b['kind'] not in ('heading', 'list_item'):
            continue
        text = norm(b['text'])
        nodes = source.get(text, [])
        if found[text] or expected[text] != 1 or len(nodes) != 1:
            continue
        n = nodes[0]
        if (n.tag == 'li') != (b['kind'] == 'list_item'):
            continue
        chain = {n, *n.iterancestors()}
        region = 'outside_container' if scope not in chain else 'excluded' if excluded & chain else 'selected'
        yield dict(path=tree.getpath(n), text_sha256=sha256(text.encode()).hexdigest(),
                   kind=b['kind'], region=region)


def witnesses(raw, output, silver):
    root = html.document_fromstring(raw, parser=html.HTMLParser(no_network=True, encoding='utf8'))
    tree = root.getroottree()
    norm = lambda s: ' '.join(s.split())
    paths = defaultdict(list)
    for node in root.xpath('//p|//li|//h1|//h2|//h3|//h4|//h5|//h6'):
        if not visible(node) or len(node.xpath('.//p|.//li|.//ul|.//ol')):
            continue
        txt = norm(node.text_content())
        if len(txt) >= 12:
            tag = node.tag
            kind = 'paragraph' if tag == 'p' else 'list_item' if tag == 'li' else 'heading'
            paths[txt].append((kind, tree.getpath(node)))

    def by_text(doc):
        result = defaultdict(list)
        for row in doc['blocks']:
            result[norm(row['text'])].append(row['kind'])
        return result

    p, g = map(by_text, (output, silver))
    for txt in sorted(paths.keys() & p.keys() & g.keys()):
        if len(p[txt]) != 1 or len(g[txt]) != 1 or len(paths[txt]) != 1 or p[txt] == g[txt]:
            continue
        if not {'heading', 'list_item'} & {p[txt][0], g[txt][0]}:
            continue
        kind, path = paths[txt][0]
        yield dict(path=path, text_sha256=sha256(txt.encode()).hexdigest(),
                   dom=kind, output=p[txt][0], silver=g[txt][0],
                   agreement='output' if p[txt][0] == kind else 'silver' if g[txt][0] == kind else 'neither')


def audit():
    source = OUT / 'structure_audit.corrected.json'
    case_rows = {c['cluster']: c for c in read(OUT / 'candidate_audit.json')['cases']}
    tasks = {t['id']: t for t in read(TASKS) if t['split'] == 'train'}
    v8.configure(ROOT)
    rows = []
    for row in read(source)['rows']:
        tid = row['task_id']
        page = next(p for p in tasks[tid]['pages'] if p['id'] == row['page_id'])
        best = max(case_rows[tid]['old_candidates'], key=lambda r: (qualified(r), r['representative']['success'],
                   r['full']['coverage_rate'], -r['full']['severe_rate'], r['full']['score100']))
        raw = raw_page(page)
        doc, n, status = v8.env.execute(raw, best['rule'])
        if status != 'ok' or n != 1:
            raise ValueError('Historical execution drift')
        rows.append(dict(task_id=tid, page_id=page['id'], witnesses=list(witnesses(raw, doc, page['silver'])),
                         missing_exact_positions=list(missing_typed_positions(raw, doc, page['silver'], best['rule']))))
    result = dict(scope='Exact-text visible DOM tag witnesses only; no scope, CSS or semantic adjudication',
                  source_sha256=sha256(source.read_bytes()).hexdigest(), pages=len(rows),
                  witnessed_pages=sum(bool(r['witnesses']) for r in rows),
                  tag_agreement=dict(Counter(w['agreement'] for r in rows for w in r['witnesses'])),
                  missing_exact_positions=dict(Counter(w['region'] for r in rows for w in r['missing_exact_positions'])),
                  missing_exact_pages=sum(bool(r['missing_exact_positions']) for r in rows), rows=rows)
    write_once(OUT / 'typed_dom_scope_audit.json', result)
    print(json.dumps({k: v for k, v in result.items() if k != 'rows'}), flush=True)


if __name__ == '__main__':
    audit()
