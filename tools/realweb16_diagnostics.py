"""Post-hoc candidate capacity study; never produces Actor supervision."""
import json
import re
from collections import Counter
from hashlib import sha256
from pathlib import Path

from lxml import html

from tools import realweb8_protocol as v8
from tools.realweb4_env import dump, rulekey
from tools.realweb16_rsi import OUT, TASKS, read


def candidate_expansion(raws, existing, limit=12):
    docs = [html.document_fromstring(r, parser=html.HTMLParser(no_network=True, encoding='utf8'))
            for r in raws]
    selectors = {}
    for node in docs[0].xpath('//main|//article|//section|//div[@id or @class]|//*[@role="main"]'):
        if len(node.xpath('.//p|.//pre|.//li')) < 2:
            continue
        options = [docs[0].getroottree().getpath(node)]
        for attr in ('id', 'class'):
            for value in (node.get(attr) or '').split():
                if not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_-]{1,60}', value):
                    continue
                if attr == 'id':
                    options.append(f"//*[@id='{value}']")
                else:
                    options.append(f"//*[contains(concat(' ',normalize-space(@class),' '),' {value} ')]")
        for xp in options:
            if xp in selectors:
                continue
            matches = [d.xpath(xp) for d in docs]
            if not all(len(m) == 1 for m in matches):
                continue
            nodes = [m[0] for m in matches]
            sizes = [len(n.xpath('.//p|.//pre|.//li')) for n in nodes]
            if min(sizes) < 2:
                continue
            ratio = max(sum(len(a.text_content()) for a in n.xpath('.//a')) /
                        max(1, len(n.text_content())) for n in nodes)
            # Prefer stable, text-bearing containers with low link density.
            rank = (ratio > .5, -min(sizes), xp.startswith('/html/'), len(xp), xp)
            selectors[xp] = (rank, nodes)
    seen = {rulekey(r) for r in existing}
    result = []
    for xp, (_, nodes) in sorted(selectors.items(), key=lambda kv: kv[1][0]):
        exclusions = [e for e in ('.//nav', ".//*[@role='navigation']", './/footer')
                      if any(n.xpath(e) for n in nodes)]
        for ex in ([], exclusions):
            r = dict(version=1, container_xpath=xp, exclude_xpaths=ex)
            k = rulekey(r)
            if k not in seen:
                result.append(r)
                seen.add(k)
            if len(result) >= limit:
                return result
    return result


def assess(task, rule, indices):
    return v8.aggregate([v8.env.page_quality(Path(task['pages'][i]['local_path']).read_bytes(),
                                           rule, task['pages'][i]['silver']) for i in indices])


def main():
    path = OUT / 'candidate_diagnostic.json'
    if path.exists():
        raise ValueError('Diagnostic already exists')
    frozen = OUT / 'replay.json'
    replay = read(frozen)
    tasks = {t['id']: t for t in read(TASKS) if t['split'] == 'train'}
    v8.configure(Path(__file__).resolve().parents[1])
    rows = []
    for c in replay['clusters']:
        missing = sum(not s['routes'] for s in c['states'])
        if not missing:
            continue
        t = tasks[c['cluster']]
        reps = t['reference_indices']
        indices = list(range(len(t['pages'])))
        raw = []
        for i in reps:
            p = t['pages'][i]
            b = Path(p['local_path']).read_bytes()
            if sha256(b).hexdigest() != p['sha256']:
                raise ValueError('Representative hash drift')
            raw.append(b)
        cached = {(rulekey(x['rule']), tuple(x['indices'])): x['quality'] for x in t['quality8']}
        old = [dict(rule=r, representative=cached[(rulekey(r), tuple(reps))],
                    full=cached[(rulekey(r), tuple(indices))]) for r in t['candidates']]
        new = []
        for rule in candidate_expansion(raw, t['candidates']):
            q = assess(t, rule, reps)
            # No full-cluster check until the representative criterion is met.
            full = assess(t, rule, indices) if q['success'] else None
            new.append(dict(rule=rule, representative=q, full=full))
        qualifies = lambda x: x['representative']['success'] and x['full'] is not None and x['full']['success']
        rows.append(dict(cluster=c['cluster'], failed_states=missing, old_qualified=sum(map(qualifies, old)),
                         new_qualified=sum(map(qualifies, new)), old=old, new=new))
        print(json.dumps(dict(cluster=c['cluster'], candidates=len(new), qualified=rows[-1]['new_qualified']),
                         ensure_ascii=True), flush=True)
    result = dict(scope='post-hoc historical train clusters; candidate capacity only, not RSI or Actor gains',
                  replay_sha256=sha256(frozen.read_bytes()).hexdigest(), clusters=len(rows),
                  failed_states=sum(r['failed_states'] for r in rows),
                  old_jointly_qualified_clusters=sum(r['old_qualified'] > 0 for r in rows),
                  new_jointly_qualified_clusters=sum(r['new_qualified'] > 0 for r in rows),
                  new_candidate_count=sum(len(r['new']) for r in rows),
                  rows=rows, api_calls=0, gpu_updates=0)
    dump(path, result)
    print(json.dumps({k:v for k,v in result.items() if k!='rows'}, ensure_ascii=True), flush=True)


if __name__ == '__main__':
    main()
