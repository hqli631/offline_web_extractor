"""Narrow, auditable body-boundary checks for the v18 follow-up."""
import re
from collections import Counter, defaultdict
from hashlib import sha256

from lxml import html

from tools.realweb17_labels import SourceOracle, visible
from tools.realweb18_boundary import has_class

KINDS = ('julia_repo_chrome', 'vue_edit_chrome', 'ts_missing_note',
         'feedback_chrome', 'internal_toc')


def words(text):
    return tuple(re.findall(r'\w+|[^\w\s]', re.sub(r'\\u[fF][0-9a-fA-F]{3}|[\ue000-\uf8ff]', '', text)))


def occurrences(pattern, tokens):
    return sum(tokens[i:i + len(pattern)] == pattern for i, t in enumerate(tokens) if t == pattern[0])


def document_tokens(doc):
    return words(' '.join([doc.get('title', ''), *(b['text'] for b in doc['blocks'])]))


def observed(anchor, sequence, fragments):
    n = occurrences(anchor, sequence)
    if n:
        return n
    return None if any(occurrences(fragment, sequence) for fragment in fragments) else 0


def source_nodes(root, site):
    main = [n for n in root.xpath('//main') if visible(n)]
    if site == 'julia':
        navbar = f'//header[{has_class("docs-navbar")}]'
        for n in root.xpath(f'{navbar}//a[{has_class("docs-navbar-link")} and '
                            '@href="https://github.com/JuliaLang/julia"]'):
            if words(n.text_content()) == ('GitHub',):
                yield 'julia_repo_chrome', 0, n
    if len(main) != 1:
        return
    scope = main[0]
    if site == 'vue':
        for n in scope.xpath(f'.//p[{has_class("edit-link")}]/a['
                             'starts-with(@href,"https://github.com/vuejs/docs/edit/main/src/")]'):
            if words(n.text_content()) == ('Edit', 'this', 'page', 'on', 'GitHub'):
                yield 'vue_edit_chrome', 0, n
    elif site == 'typescript':
        for n in scope.xpath(f'.//article//*[{has_class("markdown")}]/aside/p'):
            if (re.match(r'^\s*Note (that|how)\b', n.text_content()) and len(words(n.text_content())) >= 12
                    and not n.xpath('ancestor::nav|.//a|.//img|.//pre')):
                yield 'ts_missing_note', 1, n
    elif site == 'w3c':
        ids = Counter(scope.xpath('.//*[@id]/@id'))
        for aside in scope.xpath('.//aside[not(ancestor::aside or ancestor::nav)]'):
            hrefs = [a.get('href', '').strip() for a in aside.xpath('.//a')]
            if ('box-icon' in aside.get('class', '').split() and
                    any(h.startswith('https://github.com/w3c/wai-website/edit/') for h in hrefs) and
                    any(h.startswith('https://github.com/w3c/wai-website/issues/new?') for h in hrefs)):
                for n in aside.xpath('./header/h2|.//p'):
                    if len(words(n.text_content())) >= 4:
                        yield 'feedback_chrome', 0, n
            elif (len(hrefs) >= 2 and all(h.startswith('#') and ids[h[1:]] == 1 for h in hrefs)
                  and not aside.xpath('.//p|.//pre|.//*[@id]')):
                for n in aside.xpath('.//li[not(.//ul or .//ol)]'):
                    if len(words(n.text_content())) >= 3:
                        yield 'internal_toc', 0, n


class BoundaryOracle:
    def __init__(self, raw, site):
        self.generic = SourceOracle(raw)
        root = html.document_fromstring(raw, parser=html.HTMLParser(no_network=True, encoding='utf8'))
        tree = root.getroottree()
        sequence = words(' '.join(t for t in root.xpath('//text()')
                                  if t.getparent() is not None and visible(t.getparent())))
        self.anchors = []
        for kind, expected, n in source_nodes(root, site):
            anchor = words(n.text_content())
            if (anchor and visible(n) and all(visible(c) for c in n.iterdescendants() if isinstance(c.tag, str))
                    and occurrences(anchor, sequence) == 1):
                size = min(4, len(anchor) - 1)
                fragments = {anchor[i:i + size] for i in range(len(anchor) - size + 1)
                             if size >= 2 and occurrences(anchor[i:i + size], sequence) == 1}
                self.anchors.append((kind, expected, anchor, fragments, dict(path=tree.getpath(n),
                    page_sha256=sha256(raw).hexdigest(), text_sha256=sha256(' '.join(anchor).encode()).hexdigest())))

    def compare(self, output, silver):
        result = self.generic.compare(output, silver)
        result['boundary_known'] = []
        if not output or not output['blocks'] or not silver or not silver['blocks']:
            return result
        out, ref = map(document_tokens, (output, silver))
        known, unknown = set(), set()
        for kind, expected, anchor, fragments, loc in self.anchors:
            actual, reference = (observed(anchor, x, fragments) for x in (out, ref))
            if reference is not None and reference != expected:
                result['conflicts'].append(dict(loc, kinds=[kind], expected=expected, reference=reference))
            if reference != expected or actual is None:
                unknown.add(kind)
                continue
            known.add(kind)
            if actual != expected:
                result['defects'].setdefault(kind, []).append(dict(loc, expected=expected, observed=actual))
        result['boundary_known'] = sorted(known - unknown)
        result['known'] = sorted(set(result['known']) | (known - unknown))
        return result


def contrasts(indices, rules, inspect):
    """Compare identical candidate pairs per page; unknown is not a control."""
    result = defaultdict(dict)
    for i in indices:
        pairs = {name: inspect(i, r) for name, r in rules.items()}
        for a, x in pairs.items():
            for b, y in pairs.items():
                if a == b or x['conflicts'] or y['conflicts']:
                    continue
                for k in set(x['boundary_known']) & set(y['boundary_known']):
                    if x['defects'].get(k) and not y['defects'].get(k):
                        result[k, a, b][i] = x['defects'][k]
    return result
