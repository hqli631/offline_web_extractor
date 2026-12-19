"""Disjoint evidence roles and source-grounded OPD repair supervision."""
from collections import Counter, defaultdict
from hashlib import sha256

from lxml import html

from tools.realweb4_env import rulekey
from tools.realweb5_common import digest
from tools.realweb16_rsi import pick

KINDS = ('duplicate_source', 'missing_code', 'outer_navigation')
ROLE_SIZE = {'proposal': 2, 'calibration': 4, 'label': 5, 'verification': 5}
HIDDEN = {'head', 'script', 'style', 'template', 'noscript'}
BOUNDARY = {'nav', 'aside', 'header', 'footer'}


def page_roles(task):
    """Assign roles from manifest metadata; preserve the existing Actor feedback pages."""
    pages = task['pages']
    reps = tuple(task['reference_indices'])
    hashes = [p['sha256'] for p in pages]
    if not reps or len(set(reps)) != len(reps) or any(i < 0 or i >= len(pages) for i in reps):
        raise ValueError('Invalid representative indices')
    if len(set(hashes)) != len(hashes):
        raise ValueError('Repeated HTML in task')
    order = sorted(set(range(len(pages))) - set(reps),
                   key=lambda i: digest(['v17-roles', hashes[i]]))
    if len(order) < sum(ROLE_SIZE.values()):
        return None
    roles = {'representative': reps}
    cursor = 0
    for role, size in ROLE_SIZE.items():
        roles[role] = tuple(order[cursor:cursor + size])
        cursor += size
    roles['unused'] = tuple(order[cursor:])
    return roles


def validate_roles(tasks):
    """Refuse cross-cluster duplicate roles; a verification page may never train."""
    owners = {}
    result = {}
    for task in tasks:
        roles = page_roles(task)
        # Include ineligible tasks as well: their HTML may already be in a menu.
        for page in task['pages']:
            h = page['sha256']
            if h in owners:
                raise ValueError('HTML shared by tasks: ' + owners[h] + ', ' + task['id'])
            owners[h] = task['id']
        if roles is not None:
            result[task['id']] = roles
    return result


def normalized(kind, value):
    text = value.replace('\r\n', '\n')
    return text if kind == 'code' else ' '.join(text.split())


def visible(node):
    return not any(n.tag in HIDDEN or 'hidden' in n.attrib or n.get('aria-hidden') == 'true'
                   or 'display:none' in (n.get('style') or '').replace(' ', '').lower()
                   for n in (node, *node.iterancestors()))


class SourceOracle:
    """Partial oracle based on semantic landmarks, not on candidate scopes or silver."""
    def __init__(self, raw):
        page_hash = sha256(raw).hexdigest()
        root = html.document_fromstring(raw, parser=html.HTMLParser(no_network=True, encoding='utf8'))
        mains = [n for n in root.xpath('//main|//*[@role="main"]') if visible(n)]
        self.anchors = []
        if len(mains) != 1:
            return
        main, tree = mains[0], root.getroottree()
        source_text = normalized('paragraph', ' '.join(root.xpath('//text()[normalize-space()]')))
        candidates = defaultdict(list)
        for n in root.xpath('//pre|//p'):
            if not visible(n) or any(not visible(c) for c in n.iterdescendants() if isinstance(c.tag, str)):
                continue
            kind = 'code' if n.tag == 'pre' else 'paragraph'
            sig = (kind, normalized(kind, n.text_content()))
            if sig[1].strip():
                candidates[sig].append(n)
        for sig, nodes in candidates.items():
            if len(nodes) != 1 or source_text.count(normalized('paragraph', sig[1])) != 1:
                continue  # Legitimate repeats or ambiguous origin: abstain.
            n = nodes[0]
            chain = set(n.iterancestors())
            boundary = any(x.tag in BOUNDARY or x.get('role') in ('navigation', 'complementary')
                           for x in chain)
            outside_nav = main not in chain and any((x.tag == 'nav' or x.get('role') == 'navigation')
                          and x not in set(main.iterancestors()) for x in chain)
            if sig[0] == 'code' and main in chain and not boundary:
                expected, kinds = 1, ('missing_code', 'duplicate_source')
            elif sig[0] == 'paragraph' and outside_nav:
                expected, kinds = 0, ('outer_navigation',)
            else:
                continue
            self.anchors.append((sig, expected, kinds, dict(page_sha256=page_hash,
                path=tree.getpath(n), text_sha256=sha256(sig[1].encode()).hexdigest())))

    def compare(self, output, silver):
        def counts(doc):
            return Counter((b['kind'], normalized(b['kind'], b['text'])) for b in doc['blocks'])
        checked, defects, conflicts = set(), defaultdict(list), []
        if not output or not output.get('blocks') or not silver or not silver.get('blocks'):
            return dict(known=[], defects={}, conflicts=[], unknown=list(KINDS))
        pred, reference = counts(output), counts(silver)
        for sig, expected, kinds, loc in self.anchors:
            if reference[sig] != expected:
                conflicts.append(dict(loc, kinds=kinds, expected=expected, reference=reference[sig]))
                continue
            checked.update(kinds)
            for k in kinds:
                bad = (pred[sig] == 0 if k == 'missing_code' else pred[sig] > expected)
                if bad:
                    defects[k].append(dict(loc, expected=expected, observed=pred[sig]))
        return dict(known=sorted(checked), defects=dict(defects), conflicts=conflicts,
                    unknown=sorted(set(KINDS) - checked))


def calibrate(roles, rules, inspect):
    """Only admit defect kinds reproduced on separate positive and control pages."""
    proposed, accepted = {}, {}
    for kind in KINDS:
        def inspect_pages(indices):
            hits, controls = {}, set()
            for i in indices:
                for r in rules:
                    x = inspect(i, r)
                    if x['conflicts'] or kind not in x['known']:
                        continue
                    if x['defects'].get(kind):
                        hits.setdefault(i, []).extend(x['defects'][kind])
                    else:
                        controls.add(i)
            return hits, controls
        discovery, _ = inspect_pages(roles['proposal'])
        if discovery:
            proposed[kind] = discovery
            hits, controls = inspect_pages(roles['calibration'])
            if any(i != j for i in hits for j in controls):
                accepted[kind] = dict(positive=hits, control=sorted(controls))
    return dict(proposed=proposed, accepted=accepted)


def assign(roles, routes, active, inspect):
    """Rank on label pages only. Routes must already pass legal execution and v8."""
    clean, preferred = [], set()
    for route in routes:
        xs = [inspect(i, route['rule']) for i in roles['label']]
        if any(x['conflicts'] for x in xs):
            continue
        clean.append(route)
        if all(any(k in x['known'] for x in xs) for k in active) and not any(
                x['defects'].get(k) for x in xs for k in active):
            preferred.add(rulekey(route['rule']))
    return dict(A=pick(clean), B=pick(clean, lambda r: rulekey(r['rule']) in preferred))


def verify_change(roles, labels, active, inspect):
    """Verification cannot change labels. Failed evidence may veto the whole run."""
    a, b = labels['A'], labels['B']
    # An identical first-action target set cannot attribute a policy change to RSI.
    if not a or not b or {digest(t) for t in a['targets']} == {digest(t) for t in b['targets']}:
        return dict(status='unchanged_or_unpaired', improved=[])
    if len(a['targets']) != 1 or len(b['targets']) != 1:
        return dict(status='ambiguous_first_action', improved=[])
    improved = set()
    for i in roles['verification']:
        old, new = (inspect(i, arm['selected']['rule']) for arm in (a, b))
        if old['conflicts'] or new['conflicts']:
            return dict(status='reference_conflict', improved=[])
        for k in KINDS:
            old_positions, new_positions = ({d['path'] for d in item['defects'].get(k, [])}
                                            for item in (old, new))
            if new_positions - old_positions:
                return dict(status='new_defect', improved=[])
            if k in active and k in new['known'] and old_positions and not new_positions:
                improved.add(k)
    return dict(status='verified_benefit' if improved else 'unconfirmed', improved=sorted(improved))
