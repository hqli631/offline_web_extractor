"""Compare bounded boundary variants under unchanged v8 and separate DOM anchors."""
import json
from collections import Counter, defaultdict
from hashlib import sha256
from pathlib import Path
from urllib.parse import urlsplit

from lxml import html

from tools import realweb8_protocol as v8
from tools.realweb16_rsi import ROOT, TASKS, read
from tools.realweb17_candidates import OUT as V17, qualified, raw_page, rule, write_once
from tools.realweb17_labels import visible

OUT = ROOT / 'outputs/realweb_training.v18'
CORPUS = ROOT.parent / 'web_corpus_10k_v1'
CORNELL = 'cornell-template-001'
W3C = ('w3c-template-002', 'w3c-template-004')
TARGETS = (CORNELL, *W3C)


def has_class(name):
    return f"contains(concat(' ',normalize-space(@class),' '),' {name} ')"


def candidates(task_id):
    if task_id == CORNELL:
        scope = '//main//article'
        body = has_class('field--name-body')
        media = has_class('field--name-field-paragraph-main-media')
        return {
            'body_only': rule(f'{scope}/*[{body}]'),
            'body_header': rule(scope, [f'./*[not(self::header or {body})]']),
            'body_header_media': rule(scope, [f'./*[not(self::header or {body} or {media})]']),
        }
    if task_id in W3C:
        tool = f'.//aside[{has_class("box-icon")}]'
        full = has_class('box-full')
        return {
            'no_sidebar': rule('//main', ['.//aside', './/nav']),
            'all_sidebars': rule('//main', ['.//nav']),
            'no_tool_sidebar': rule('//main', ['.//nav', tool]),
            'retain_full_sidebar': rule('//main', ['.//nav', tool, f'.//aside[not({full})]']),
        }
    raise ValueError('Unregistered task')


def normalize(text):
    return ' '.join(text.split())


def anchors(raw, task_id):
    """Source-defined anchors; an anchor's category is not a v8 override."""
    doc = html.document_fromstring(raw, parser=html.HTMLParser(no_network=True, encoding='utf8'))
    tree = doc.getroottree()
    scopes = doc.xpath('//main//article' if task_id == CORNELL else '//main')
    if len(scopes) != 1 or not visible(scopes[0]):
        return []
    scope = scopes[0]
    tagged = []
    if task_id == CORNELL:
        for node in scope.xpath(f'./header/*[{has_class("byline")}]'):
            tagged.append(('date' if 'date' in (node.get('class') or '').split() else 'byline', node))
        for node in scope.xpath(f'./*[{has_class("field--name-body")}]//p'):
            tagged.append(('body_prose', node))
    else:
        for p in scope.xpath('.//p[not(ancestor::aside or ancestor::nav)]'):
            tagged.append(('body_prose', p))
        for aside in scope.xpath('./aside|.//aside[not(ancestor::aside)]'):
            tool = 'box-icon' in (aside.get('class') or '').split()
            for p in aside.xpath('.//p[not(ancestor::nav)]'):
                links = {normalize(a.text_content()) for a in p.xpath('.//a')}
                text = normalize(p.text_content())
                if not tool and text in links:
                    continue
                tagged.append(('tool_sidebar' if tool else 'aside_prose', p))
            for li in aside.xpath('.//li[not(.//ul or .//ol)]'):
                text = normalize(li.text_content())
                links = li.xpath('.//a')
                if not tool and len(links) == 1 and text == normalize(links[0].text_content()):
                    tagged.append(('aside_resource', li))
                elif tool:
                    tagged.append(('tool_sidebar', li))
    # Candidates can repeat a source phrase; count exact matches only when the
    # fragment appears exactly once in the raw DOM and is not very short.
    page_text = normalize(doc.text_content())
    result = []
    for category, node in tagged:
        text = normalize(node.text_content())
        if len(text) < 12 or page_text.count(text) != 1 or not visible(node):
            continue
        if any(not visible(c) for c in node.iterdescendants() if isinstance(c.tag, str)):
            continue
        result.append((category, tree.getpath(node), text))
    return result


def alignment(doc, source):
    counts = Counter(normalize(b['text']) for b in doc['blocks'])
    return [dict(category=k, path=p, text_sha256=sha256(t.encode()).hexdigest(),
                 exact_matches=counts[t]) for k, p, t in source]


def fresh_metadata(tasks):
    path = CORPUS / 'dataset/train.jsonl'
    manifest_sha = sha256(path.read_bytes()).hexdigest()
    if manifest_sha != read(CORPUS / 'dataset/hashes.json')['files']['dataset/train.jsonl']:
        raise ValueError('Train metadata drift')
    historical = {p['sha256'] for t in tasks for p in t['pages']}
    terminal = read(V17 / 'holdout_reservation.json')['sites']
    terminal_sites = {t['site_id'] for t in terminal}
    terminal_hosts = {t['host'] for t in terminal}
    terminal_hashes = {p['sha256'] for t in terminal for k in ('representative', 'test') for p in t[k]}
    grouped = defaultdict(list)
    for row in map(json.loads, path.read_text(encoding='utf8').splitlines()):
        if (row['cluster_id'] not in TARGETS or row['split'] != 'train' or
                not row['allowed_in_training'] or row['prior_project_overlap'] or
                row['source_kind'] != 'real_http' or row['site_id'] in terminal_sites or
                any(urlsplit(row[k]).hostname in terminal_hosts for k in ('url', 'final_url')) or
                row['sha256'] in historical | terminal_hashes):
            continue
        grouped[row['cluster_id']].append(row)
    chosen = {k: sorted(rows, key=lambda r: sha256(('v18-boundary:' + r['sha256']).encode()).hexdigest())[:8]
              for k, rows in grouped.items()}
    return manifest_sha, chosen


def run_on_pages(pages, rule_map, task_id, reps=()):
    results = {name: [] for name in rule_map}
    for i, page in enumerate(pages):
        raw = raw_page(page)
        source = anchors(raw, task_id)
        for name, candidate in rule_map.items():
            out, n, status = v8.env.execute(raw, candidate)
            row = dict(page_id=page['id'], page_sha256=page['sha256'], status=status,
                       representative=i in reps, anchors=alignment(out, source))
            if 'silver' in page:
                row['score'] = v8.page_score(out, page['silver'], match_count=n,
                    runtime_error=status in ('invalid_rule', 'runtime_error'))
            results[name].append(row)
    return results


def audit():
    tasks = read(TASKS)
    named = {t['id']: t for t in tasks if t['split'] == 'train'}
    manifest_sha, fresh = fresh_metadata(tasks)
    v8.configure(ROOT)
    records = {}
    for tid in TARGETS:
        t = named[tid]
        new = candidates(tid)
        old = {f'old_{i}': r for i, r in enumerate(t['candidates'])}
        reps = t['reference_indices']
        rows = run_on_pages(t['pages'], old | new, tid, reps)
        metrics = {name: dict(representative=v8.aggregate([rs[i]['score'] for i in reps]),
                            full=v8.aggregate([r['score'] for r in rs])) for name, rs in rows.items()}
        dev = [dict(r, local_path=str(CORPUS / r['path'])) for r in fresh.get(tid, [])]
        checks = run_on_pages(dev, new, tid)
        records[tid] = dict(old=old, variants=new, historical=rows, historical_metrics=metrics,
                            new_jointly_passed=[k for k in new if qualified(metrics[k])], fresh_probe=checks)
        print(json.dumps(dict(task=tid, new_jointly_passed=records[tid]['new_jointly_passed'], fresh=len(dev),
              variants={k:(metrics[k]['representative']['qualified_pages'], metrics[k]['full']['qualified_pages'])
                        for k in new})), flush=True)
    result = dict(scope='post-hoc historical candidate comparison and disjoint exact-hash, unlabeled development probe',
                  inputs=dict(tasks=sha256(TASKS.read_bytes()).hexdigest(), corpus_train=manifest_sha,
                              runner=sha256(Path(__file__).read_bytes()).hexdigest()),
                  records=records, optimizer_updates=0, api_calls=0, gpu_seconds=0)
    write_once(OUT / 'boundary_audit.json', result)


if __name__ == '__main__':
    audit()
