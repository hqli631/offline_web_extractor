"""Conservative evidence for OPD labels. Never consumes output-local source IDs."""
from collections import Counter, defaultdict
from hashlib import sha256

from lxml import html

from src.webextractor.agent_rules import _elements
from src.webextractor.content_blocks import block_to_dict, extract_blocks

KINDS = ('duplicate_source', 'missing_code', 'outer_navigation')
ATOMIC = '//p|//pre|//ul|//ol|//table|//dt|//dd|//h1|//h2|//h3|//h4|//h5|//h6'


def signature(block):
    text = block['text'].replace('\r\n', '\n')
    return block['kind'], text if block['kind'] == 'code' else ' '.join(text.split())


class PageEvidence:
    def __init__(self, raw):
        self.hash = sha256(raw).hexdigest()
        self.root = html.document_fromstring(raw, parser=html.HTMLParser(no_network=True, encoding='utf8'))
        tree = self.root.getroottree()
        index = defaultdict(list)
        mains = self.root.xpath('//main|//*[@role="main"]')
        main = mains[0] if len(mains) == 1 else None
        atomic = set(self.root.xpath(ATOMIC))
        for node in self.root.iter():
            if not isinstance(node.tag, str):
                continue
            parents = list(node.iterancestors())
            chain = [node, *parents]
            def visible(nodes):
                return not any(n.tag in ('head', 'script', 'style', 'noscript', 'template') or
                               'hidden' in n.attrib for n in nodes)
            def add(block, position, semantic_chain):
                sig = signature(block)
                if not sig[1].strip():
                    return
                boundary = any(n.tag in ('aside', 'nav', 'footer', 'header') or
                               n.get('role') in ('navigation', 'complementary') for n in semantic_chain)
                nav = next((n for n in semantic_chain if n.tag == 'nav' or
                            n.get('role') == 'navigation'), None)
                index[sig].append((node, dict(path=tree.getpath(node), position=position,
                    text_sha256=sha256(sig[1].encode()).hexdigest(),
                    body=main is not None and main in semantic_chain and not boundary,
                    outer_nav=main is not None and main not in semantic_chain and nav is not None
                    and nav not in set(main.iterancestors()))))
            if any(n in atomic for n in parents):
                continue
            if visible(chain):
                if node in atomic:
                    for i, block in enumerate(extract_blocks(node)):
                        add(block_to_dict(block), i, chain)
                elif node.text:
                    add(dict(kind='paragraph', text=node.text), 'text', chain)
            if node.tail and parents and visible(parents):
                add(dict(kind='paragraph', text=node.tail), 'tail', parents)
        self.index = index

    def inspect(self, rule, output, silver):
        eligible, defects, conflicts = set(), defaultdict(list), []
        if not output or not output['blocks'] or not silver or not silver['blocks']:
            return dict(applicable=[], defects={}, conflicts=[], unknown=list(KINDS))
        pred, ref = (Counter(map(signature, x['blocks'])) for x in (output, silver))
        scopes = _elements(self.root, rule['container_xpath'], 'container')
        if len(scopes) != 1:
            return dict(applicable=[], defects={}, conflicts=[], unknown=list(KINDS))
        scope = scopes[0]
        excluded = {n for xp in rule['exclude_xpaths'] for n in _elements(scope, xp, 'exclusion')}
        for sig, locations in self.index.items():
            if len(locations) != 1:
                continue
            node, loc = locations[0]
            owner = node.getparent() if loc['position'] == 'tail' else node
            chain = {owner, *owner.iterancestors()}
            selected = scope in chain and not (excluded & chain)
            # drop_tree may reattach tail text; tails cannot prove a violation.
            loc = dict(loc, page_sha256=self.hash)
            if loc['outer_nav'] and loc['position'] != 'tail':
                if ref[sig]:
                    conflicts.append(dict(kind='reference_includes_outer_navigation', **loc))
                elif not pred[sig] or selected:
                    eligible.add('outer_navigation')
                    if pred[sig]:
                        defects['outer_navigation'].append(loc)
            if loc['body'] and node.tag == 'pre' and sig[0] == 'code' and ref[sig] == 1:
                if pred[sig] and selected:
                    eligible.add('duplicate_source')
                    if pred[sig] > 1:
                        defects['duplicate_source'].append(loc)
                if pred[sig] or not selected:
                    eligible.add('missing_code')
                    if not pred[sig]:
                        defects['missing_code'].append(loc)
        return dict(applicable=sorted(eligible), defects=dict(defects), conflicts=conflicts,
                    unknown=sorted(set(KINDS) - eligible))
