"""Representative-only rule mutations and paired historical coverage audit."""
import json
import re
from collections import Counter
from hashlib import sha256
from pathlib import Path

from lxml import html

from tools import realweb8_protocol as v8
from tools.realweb4_env import rulekey
from tools.realweb16_evidence import PageEvidence
from tools.realweb16_rsi import OUT as V16, ROOT, TASKS, read

OUT = ROOT / 'outputs/realweb_training.v17'
NOISE = re.compile(r'(?:^|[-_])(?:sidebar|breadcrumb|pagination|navfooter|navheader|related|toc|feedback)(?:$|[-_])', re.I)
SAFE_TOKEN = re.compile(r'[A-Za-z_][A-Za-z0-9_-]{1,69}')


def raw_page(page):
    raw = Path(page['local_path']).read_bytes()
    if sha256(raw).hexdigest() != page['sha256']:
        raise ValueError('HTML hash drift: ' + page['id'])
    return raw


def rule(xpath, exclusions=()):
    return dict(version=1, container_xpath=xpath, exclude_xpaths=list(exclusions))


def mutations(raws, existing, per_family=12):
    if not raws:
        raise ValueError('No representatives')
    docs = [html.document_fromstring(raw, parser=html.HTMLParser(no_network=True,
                                                                encoding='utf8')) for raw in raws]
    old = {rulekey(r) for r in existing}
    result = []
    for r in existing:
        xpath, exclusions = r['container_xpath'], r['exclude_xpaths']
        scopes = [d.xpath(xpath) for d in docs]
        if not all(len(ns) == 1 for ns in scopes):
            continue
        scopes = [ns[0] for ns in scopes]
        for xp in exclusions:
            result.append(('remove_exclusion', rule(xpath, [e for e in exclusions if e != xp])))
        selectors = {'.//nav', ".//*[@role='navigation']", './/footer'}
        for node in scopes[0].xpath('.//*[@class]'):
            for name in (node.get('class') or '').split():
                if SAFE_TOKEN.fullmatch(name) and NOISE.search(name):
                    selectors.add(f".//*[contains(concat(' ',normalize-space(@class),' '),' {name} ')]")
        for xp in sorted(selectors - set(exclusions)):
            if len(exclusions) < 32 and any(n.xpath(xp) for n in scopes):
                result.append(('add_exclusion', rule(xpath, [*exclusions, xp])))
        roots = ('.//main', ".//*[@role='main']", './article', './/article',
                 ".//*[@itemprop='articleBody']")
        for xp in roots:
            hits = [n.xpath(xp) for n in scopes]
            if not all(len(ns) == 1 and len(ns[0].xpath('.//p|.//pre|.//li')) >= 2 for ns in hits):
                continue
            narrowed = '(' + xpath + ')' + xp[1:]
            result.append(('narrow_scope', rule(narrowed)))
            if exclusions and all(x.startswith('.//') for x in exclusions):
                result.append(('narrow_scope', rule(narrowed, exclusions)))
    # Round-robin across edit families; do not rank rules on silver labels.
    families = {}
    seen = set(old)
    for family, r in result:
        k = rulekey(r)
        if k in seen:
            continue
        seen.add(k)
        rows = families.setdefault(family, [])
        if len(rows) < per_family:
            rows.append((family, r))
    return [rows[i] for i in range(per_family) for rows in families.values() if i < len(rows)]


def assess(raws, pages, reps, candidate, source_checks=False):
    rows, failures, conflicts = [], {}, []
    for i, (raw, page) in enumerate(zip(raws, pages)):
        output, count, status = v8.env.execute(raw, candidate)
        q = v8.page_score(output, page['silver'], match_count=count,
                          runtime_error=status in ('invalid_rule', 'runtime_error'))
        rows.append(q)
        if not q['success']:
            failures[page['id']] = dict(status=status, representative=i in reps,
                dimensions=[k for k, t in v8.PAGE_THRESHOLDS.items() if q['dimensions'][k] < t],
                severe=q['severe'])
        if source_checks and status == 'ok':
            checked = PageEvidence(raw).inspect(candidate, output, page['silver'])
            conflicts.extend(dict(page=page['id'], **x) for x in checked['conflicts'])
    return dict(representative=v8.aggregate([rows[i] for i in reps]), full=v8.aggregate(rows),
                failures=failures, reference_conflicts=conflicts)


def qualified(row):
    return row['representative']['success'] and row['full']['success']


def write_once(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('x', encoding='utf8') as stream:
        json.dump(obj, stream, indent=2, ensure_ascii=True)


def audit():
    path = OUT / 'candidate_audit.json'
    if path.exists():
        raise ValueError('Frozen candidate audit already exists')
    source = V16 / 'replay.json'
    original = read(source)
    tasks = {t['id']: t for t in read(TASKS) if t['split'] == 'train'}
    v8.configure(ROOT)
    summaries = []
    for cluster in original['clusters']:
        missing = sum(not s['routes'] for s in cluster['states'])
        if not missing:
            continue
        task = tasks[cluster['cluster']]
        pages, reps = task['pages'], task['reference_indices']
        raws = [raw_page(p) for p in pages]
        new = mutations([raws[i] for i in reps], task['candidates'])
        old_rows = [dict(rule=r, **assess(raws, pages, reps, r)) for r in task['candidates']]
        old_best = max(old_rows, key=lambda r: (qualified(r), r['representative']['success'],
                            r['full']['coverage_rate'], -r['full']['severe_rate'], r['full']['score100']))
        checked = assess(raws, pages, reps, old_best['rule'], source_checks=True)
        expanded = [dict(rule=r, family=f, **assess(raws, pages, reps, r)) for f, r in new]
        dimensions = Counter(k for v in checked['failures'].values() for k in v['dimensions'])
        summary = dict(cluster=task['id'], missing_states=missing, original_qualified=sum(map(qualified, old_rows)),
            expanded_qualified=sum(map(qualified, expanded)), old_best=checked,
            best_dimensions_failed=dict(dimensions), old_candidates=old_rows, expanded_candidates=expanded)
        summaries.append(summary)
        print(json.dumps(dict(cluster=task['id'], original=summary['original_qualified'],
            expanded=summary['expanded_qualified'], new=len(expanded))), flush=True)
    result = dict(scope='historical train-only diagnosis; no Actor/RSI improvement implied',
        replay_sha256=sha256(source.read_bytes()).hexdigest(),
        runner_sha256=sha256(Path(__file__).read_bytes()).hexdigest(),
        cluster_count=len(summaries), new_rules=sum(len(r['expanded_candidates']) for r in summaries),
        representative_passes=sum(r['representative']['success'] for c in summaries for r in c['expanded_candidates']),
        original_qualified_clusters=sum(r['original_qualified'] > 0 for r in summaries),
        recovered_clusters=[r['cluster'] for r in summaries if not r['original_qualified'] and r['expanded_qualified']],
        cases=summaries, api_calls=0, optimizer_updates=0)
    write_once(path, result)
    print(json.dumps({k: v for k,v in result.items() if k != 'cases'}), flush=True)


if __name__ == '__main__':
    audit()
