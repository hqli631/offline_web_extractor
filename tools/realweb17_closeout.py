"""Separate structural diagnostics and a metadata-only holdout reservation."""
import json
import re
from collections import Counter, defaultdict
from difflib import SequenceMatcher
from hashlib import sha256
from urllib.parse import urlsplit

from tools import realweb8_protocol as v8
from tools.realweb16_rsi import TASKS, ROOT, read
from tools.realweb17_candidates import OUT, qualified, raw_page, write_once


def structure_components(pred, silver):
    p, g = map(v8.legacy.normalized, (pred, silver))
    def text(doc):
        return re.findall(r'\w+|[^\w\s]', ' '.join(b['text'] for b in doc['blocks']))
    def typed(doc):
        return [(b['kind'], b['text'], b.get('heading_level'), b.get('list_type'),
                 b.get('depth', 0), b.get('ordinal')) for b in doc['blocks']
                if b['kind'] not in ('paragraph', 'quote')]
    def alignment(a, b, auto):
        return 1. if a == b else (sum(x.size for x in SequenceMatcher(None, b, a, autojunk=auto)
                                      .get_matching_blocks()) / max(1, len(a), len(b)))
    pt, gt = text(p), text(g)
    pb, gb = typed(p), typed(g)
    return dict(ordered_tokens=alignment(pt, gt, max(len(pt), len(gt)) > 5000),
                typed_sequence=alignment(pb, gb, False), exact_body_tokens=pt == gt,
                typed_multiset_equal=Counter(pb) == Counter(gb),
                extra_types=dict(Counter(b[0] for b in (Counter(pb) - Counter(gb)).elements())),
                missing_types=dict(Counter(b[0] for b in (Counter(gb) - Counter(pb)).elements())))


def structure_audit():
    path = OUT / 'structure_audit.corrected.json'
    audit_path = OUT / 'candidate_audit.json'
    audit = read(audit_path)
    tasks = {t['id']: t for t in read(TASKS) if t['split'] == 'train'}
    v8.configure(ROOT)
    rows = []
    for c in audit['cases']:
        task = tasks[c['cluster']]
        best = c['old_best']
        chosen = max(c['old_candidates'], key=lambda r: (qualified(r), r['representative']['success'],
                     r['full']['coverage_rate'], -r['full']['severe_rate'], r['full']['score100']))
        if any(best[k] != chosen[k] for k in ('representative', 'full', 'failures')):
            raise ValueError('Historical candidate selection drift')
        for page in task['pages']:
            fail = best['failures'].get(page['id'])
            if not fail or fail['dimensions'] != ['structure'] or fail['status'] != 'ok' or fail['severe']:
                continue
            out, count, status = v8.env.execute(raw_page(page), chosen['rule'])
            if count != 1 or status != 'ok':
                raise ValueError('Historical execution drift')
            parts = structure_components(out, page['silver'])
            threshold = v8.PAGE_THRESHOLDS['structure']
            failed = [k for k in ('ordered_tokens', 'typed_sequence') if parts[k] < threshold]
            q = v8.page_score(out, page['silver'], match_count=count)
            if not failed or min(parts['ordered_tokens'], parts['typed_sequence']) != q['dimensions']['structure']:
                raise ValueError('Historical scoring drift')
            rows.append(dict(task_id=task['id'], page_id=page['id'], page_sha256=page['sha256'],
                             representative=fail['representative'], failed=failed, **parts))
    result = dict(scope='historical representative and batch pages; structure-only failures; not fault attribution',
                  audit_sha256=sha256(audit_path.read_bytes()).hexdigest(), pages=len(rows),
                  cluster_count=len({r['task_id'] for r in rows}),
                  components=dict(Counter('+'.join(r['failed']) for r in rows)),
                  exact_body_tokens=sum(r['exact_body_tokens'] for r in rows),
                  typed_multiset_equal=sum(r['typed_multiset_equal'] for r in rows), rows=rows)
    write_once(path, result)
    return {k: v for k, v in result.items() if k != 'rows'}


def holdout_reservation():
    corpus = ROOT.parent / 'web_corpus_10k_v1'
    manifests = {'representative': 'dataset/unseen_site_reference.jsonl',
                 'test': 'dataset/unseen_site_test.jsonl'}
    exclusions = 'history_exclusions.json'
    hashes = read(corpus / 'dataset/hashes.json')['files']
    for name in (*manifests.values(), exclusions):
        if sha256((corpus / name).read_bytes()).hexdigest() != hashes[name]:
            raise ValueError('Corpus metadata drift: ' + name)
    history = read(corpus / exclusions)
    tasks = read(TASKS)
    historical = {p['sha256'] for t in tasks for p in t['pages']} | set(history['sha256'])
    urls = [p['url'] for t in tasks for p in t['pages']] + history['urls']
    hosts = {urlsplit(u).hostname for u in urls}
    by_cluster = defaultdict(lambda: defaultdict(list))
    for role, name in manifests.items():
        for line in (corpus / name).read_text(encoding='utf8').splitlines():
            r = json.loads(line)
            host = urlsplit(r['final_url']).hostname
            if (not host or host in hosts or urlsplit(r['url']).hostname in hosts or
                    r['sha256'] in historical or r['prior_project_overlap'] or
                    r['source_kind'] != 'real_http' or r['allowed_in_training'] or
                    r['allowed_in_development_prompt']):
                continue
            by_cluster[(host, r['site_id'], r['cluster_id'])][role].append(r)
    def priority(*values):
        return sha256(json.dumps(['v17-holdout', *values]).encode()).hexdigest()
    choices, selected, seen_hosts, seen_sites, seen_hashes = [], [], set(), set(), set()
    for key, rs in by_cluster.items():
        if len(rs['representative']) >= 2 and len(rs['test']) >= 8:
            choices.append((key, rs))
    for (host, site, cluster), rs in sorted(choices, key=lambda item: priority(*item[0])):
        if host in seen_hosts or site in seen_sites:
            continue
        item = dict(host=host, site_id=site, cluster_id=cluster)
        for role, size in (('representative', 2), ('test', 8)):
            rows = sorted(rs[role], key=lambda r: priority(r['sha256']))[:size]
            item[role] = [{k:r[k] for k in ('id', 'path', 'sha256', 'final_url')} for r in rows]
        new = [r['sha256'] for role in manifests for r in item[role]]
        if len(set(new)) != len(new) or set(new) & seen_hashes:
            raise ValueError('Unexpected repeated page in corpus reservation')
        seen_hashes.update(new)
        selected.append(item)
        seen_hosts.add(host)
        seen_sites.add(site)
        if len(selected) == 12:
            break
    if len(selected) < 8:
        raise ValueError('Insufficient distinct holdout sites')
    result = dict(scope='metadata reservation only, not scored or consumed; recheck against additions before use',
                  sources={k: hashes[k] for k in (*manifests.values(), exclusions)},
                  historical_task_sha256=sha256(TASKS.read_bytes()).hexdigest(),
                  historical_near_duplicate_scope='corpus audit only; approximate, recheck new training data',
                  sites=selected, references_ready=False, max_calls=120, max_cny=20, calls=0)
    write_once(OUT / 'holdout_reservation.json', result)
    return dict(reserved_sites=len(selected), reserved_pages=len(seen_hashes), calls=0)


if __name__ == '__main__':
    import sys
    phases = {'structure': structure_audit, 'holdout': holdout_reservation}
    print(json.dumps(phases[sys.argv[1]](), ensure_ascii=True), flush=True)
