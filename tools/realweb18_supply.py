"""Screen supervision capacity without sampling Actor states or reading verification pages."""
import json
from collections import Counter
from hashlib import sha256
from pathlib import Path

from lxml import html

from tools import realweb8_protocol as v8
from tools.realweb16_rsi import ROOT, TASKS, read
from tools.realweb17_candidates import raw_page, rule, write_once
from tools.realweb17_labels import SourceOracle, validate_roles, visible
from tools.realweb18_boundary import OUT, candidates, has_class, normalize

FEEDBACK = ("starts-with(normalize-space(@href),'https://github.com/w3c/wai-website/edit/') or "
            "starts-with(normalize-space(@href),'https://github.com/w3c/wai-website/issues/new?')")
FEEDBACK_ASIDE = f'aside[{has_class("box-icon")} and .//a[{FEEDBACK}]]'
TOC_ASIDE = "aside[.//li/a[starts-with(@href,'#')] and not(.//p or .//pre or .//a[not(starts-with(@href,'#'))])]"


def proposed_rules(task):
    tid = task['id']
    if tid == 'cornell-template-001':
        return candidates(tid)
    if task['site_id'] == 'w3c':
        return {'exclude_feedback': rule('//main', ['.//nav', './/' + FEEDBACK_ASIDE]),
                'exclude_feedback_and_toc': rule('//main', ['.//nav', './/' + FEEDBACK_ASIDE,
                                                          './/' + TOC_ASIDE])}
    return {}


class BoundaryChecks:
    """Source expectations come from DOM semantics, never from a proposed selector's output."""
    def __init__(self, raw, site):
        self.source = SourceOracle(raw)
        self.special = []
        if site != 'w3c':
            return
        root = html.document_fromstring(raw, parser=html.HTMLParser(no_network=True, encoding='utf8'))
        scope = root.xpath('//main')
        if len(scope) != 1 or not visible(scope[0]):
            return
        main = scope[0]
        tree = root.getroottree()
        flat = normalize(root.text_content())
        by_id = Counter(main.xpath('.//*[@id]/@id'))
        for aside in main.xpath('.//aside[not(ancestor::aside)]'):
            links = [a.get('href', '').strip() for a in aside.xpath('.//a')]
            edits = any(h.startswith('https://github.com/w3c/wai-website/edit/') for h in links)
            issues = any(h.startswith('https://github.com/w3c/wai-website/issues/new?') for h in links)
            if edits and issues:
                kind = 'feedback_chrome'
                nodes = aside.xpath('./header/h2|.//p')
            elif (len(links) >= 2 and all(h.startswith('#') and by_id[h[1:]] == 1 for h in links)
                  and not aside.xpath('.//p|.//pre|.//*[@id]')):
                kind = 'internal_toc'
                nodes = aside.xpath('.//li[not(.//ul or .//ol)]')
            else:
                continue
            for node in nodes:
                text = normalize(node.text_content())
                if len(text) >= 12 and flat.count(text) == 1 and visible(node) and all(
                        visible(c) for c in node.iterdescendants() if isinstance(c.tag, str)):
                    self.special.append((kind, text, dict(path=tree.getpath(node),
                        text_sha256=sha256(text.encode()).hexdigest())))

    def compare(self, output, silver):
        checked = self.source.compare(output, silver)
        if not output or not output['blocks']:
            return checked
        # Exact present text proves inclusion. Absence is unknown unless no output
        # block contains the anchor as a fragment (paragraphs can be merged).
        out = [normalize(b['text']) for b in output['blocks']]
        for kind, text, loc in self.special:
            if text in out:
                checked['defects'].setdefault(kind, []).append(loc)
            elif any(text in t for t in out):
                continue
            checked['known'].append(kind)
        checked['known'] = sorted(set(checked['known']))
        return checked


def contrast(indices, rules, inspect):
    """Collect a witnessed defect and clean alternative on the same page."""
    hits = {}
    for i in indices:
        checks = {name: inspect(i, r) for name, r in rules.items()}
        for a, old in checks.items():
            if old['conflicts']:
                continue
            for b, new in checks.items():
                if a == b or new['conflicts']:
                    continue
                for kind, defects in old['defects'].items():
                    if defects and kind in new['known'] and not new['defects'].get(kind):
                        hits.setdefault((kind, a, b), {})[i] = defects
    return hits


def screen():
    path = OUT / 'supply_screen.json'
    if path.exists():
        raise ValueError('Supply screen already frozen')
    tasks = [t for t in read(TASKS) if t['split'] == 'train']
    roles = validate_roles(tasks)
    v8.configure(ROOT)
    records = []
    for t in tasks:
        tid = t['id']
        split = roles[tid]
        named = {f'old_{j}': r for j, r in enumerate(t['candidates'])}
        named.update(proposed_rules(t))
        reps = list(split['representative'])
        rep_pass = {k: r for k, r in named.items() if v8.quality(t, r, reps)['success']}
        allowed = set(split['proposal']) | set(split['calibration'])
        oracle, checks = {}, {}

        def inspect(i, r):
            if i not in allowed:
                raise ValueError('Noncalibration page access')
            key = i, v8.env.rulekey(r)
            if key not in checks:
                if i not in oracle:
                    raw = raw_page(t['pages'][i])
                    oracle[i] = raw, BoundaryChecks(raw, t['site_id'])
                raw, check = oracle[i]
                doc, _, status = v8.env.execute(raw, r)
                checks[key] = check.compare(doc if status == 'ok' else None, t['pages'][i]['silver'])
            return checks[key]

        proposed = contrast(split['proposal'], rep_pass, inspect)
        calibrated = contrast(split['calibration'], rep_pass, inspect) if proposed else {}
        common = [dict(kind=k, baseline=a, alternative=b, proposal=proposed[(k,a,b)],
                       calibration=calibrated[(k,a,b)]) for k,a,b in sorted(proposed.keys() & calibrated.keys())]
        # Historical full-cluster scores are descriptive only; they have seen
        # earlier tasks' entire pages and cannot verify the isolated A/B signal.
        metrics = {k: v8.quality(t, r) for k, r in rep_pass.items()}
        full_pass = sorted(k for k, q in metrics.items() if q['success'])
        record = dict(task_id=tid, candidates=named, rep_pass=sorted(rep_pass), historical_full_pass=full_pass,
                      historical_full={k: dict(pages=q['page_count'], qualified=q['qualified_pages'],
                                               severe=q['severe_pages']) for k,q in metrics.items()},
                      calibrated=common)
        records.append(record)
        if proposed_rules(t) or common:
            print(json.dumps({k: record[k] for k in ('task_id', 'rep_pass', 'historical_full_pass')}
                             | {'calibrated_pairs': len(common)}), flush=True)
    result = dict(scope='capacity screen only; no Actor labels, no verification pages used for selecting pairs',
                  tasks_sha256=sha256(TASKS.read_bytes()).hexdigest(),
                  runner_sha256=sha256(Path(__file__).read_bytes()).hexdigest(), clusters=len(records),
                  representative_capacity=dict(Counter(len(r['rep_pass']) for r in records)),
                  historical_full_capacity=dict(Counter(len(r['historical_full_pass']) for r in records)),
                  calibrated_clusters=[r['task_id'] for r in records if r['calibrated']],
                  calibrated_both_historical_full=[r['task_id'] for r in records if any(
                      a['baseline'] in r['historical_full_pass'] and a['alternative'] in r['historical_full_pass']
                      for a in r['calibrated'])], records=records, api_calls=0, optimizer_updates=0)
    write_once(path, result)
    print(json.dumps({k:v for k,v in result.items() if k != 'records'}), flush=True)


if __name__ == '__main__':
    screen()
