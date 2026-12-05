"""Gold-free, unique-match execution for the independent acceptance experiment.

Fallback proposals are source-derived and executed through the same bounded
executor. They never turn an ambiguous registered rule into a success.
"""
from copy import deepcopy
from lxml import html
from .agent_rules import execute_rule, validate_rule
from .extractor import _candidate_nodes, candidate_score, normalize_text, remove_noise, link_ratio
from .content_blocks import normalize_heading_text

VERSION = 'independent-runtime-1'

def screen(source, selected_rule, candidate):
    """Literal selected-code check, not human semantic completeness/purity."""
    t=html.document_fromstring(source,parser=html.HTMLParser(no_network=True))
    nodes=t.xpath(selected_rule['container_xpath'])
    if len(nodes)!=1:return dict(passed=False,reasons=['container_not_unique'])
    clean=remove_noise(deepcopy(nodes[0]));blocks=candidate.get('blocks',[])
    normalize=lambda text:text.replace(chr(13),'').strip(chr(10))
    expected=[normalize(''.join(n.itertext())) for n in clean.xpath('.//pre') if ''.join(n.itertext()).strip()]
    actual=[normalize(b['text']) for b in blocks if b['kind']=='code']
    reasons=[]
    if not blocks:reasons.append('empty_body')
    if any(value not in actual for value in expected):reasons.append('selected_container_code_loss')
    return dict(passed=not reasons,reasons=reasons,semantic_quality_verified=False,source_code_blocks=len(expected))

def faithful_title(source, selected_rule, candidate):
    """Resolve the visible title within the executed container, never site banner."""
    t=html.document_fromstring(source,parser=html.HTMLParser(no_network=True))
    nodes=t.xpath(selected_rule['container_xpath'])
    if len(nodes)!=1:return candidate
    container=nodes[0]
    titles=container.xpath('.//div[contains(concat(" ",normalize-space(@class)," ")," fancy_title ")]')
    fancy=bool(titles)
    if not titles:titles=container.xpath('.//h1|.//h2|.//h3|.//h4|.//h5|.//h6')
    if not titles:return candidate
    title=deepcopy(titles[0])
    for n in title.xpath('.//a[contains(concat(" ",normalize-space(@class)," ")," id_link ")]'):
        if ''.join(n.itertext()).strip() in ('#','¶'):n.drop_tree()
    text=normalize_heading_text(title)
    output=deepcopy(candidate);output['title']=text
    # fancy_title is the document title, not an extra body paragraph. Heading
    # nodes remain body headings according to the existing extractor contract.
    if fancy and output['blocks'] and output['blocks'][0]['kind']=='paragraph' and output['blocks'][0]['text']==text:
        output['blocks']=output['blocks'][1:]
        from .content_blocks import ContentBlock,render_blocks
        output['body']=render_blocks([ContentBlock(**b) for b in output['blocks']])
    return output

def rule(xpath):
    return dict(version=1, container_xpath=xpath, exclude_xpaths=[])

def discover(source):
    tree = html.document_fromstring(source, parser=html.HTMLParser(no_network=True))
    nodes = list(_candidate_nodes(tree))
    basis = 'semantic_candidates'
    if not nodes:
        basis = 'density_candidates'
        nodes = [n for n in tree.xpath('//div|//section|//td|//body')
                 if len(normalize_text(remove_noise(deepcopy(n)))) >= 200
                 and link_ratio(remove_noise(deepcopy(n))) <= .5]
    # Collapse ancestor/descendant wrappers, but never choose between independent
    # competing article regions just because one has a larger score.
    leaves = [n for n in nodes if not any(other is not n and n in other.iterancestors() for other in nodes)]
    if len(leaves) != 1:
        return dict(status='uncertain', reason='no_unique_fallback_region', candidate_count=len(leaves), basis=basis)
    node = leaves[0]
    return dict(status='proposed', basis=basis, candidate_count=1,
                score=candidate_score(node), rule=rule(tree.getroottree().getpath(node)))

def extract(source, registered_rule, *, executor=execute_rule):
    primary = executor(source, validate_rule(registered_rule))
    trace = [dict(action='run_registered_rule', rule=registered_rule, observation=primary)]
    final = primary
    final_rule = registered_rule
    fallback = False
    if primary['status'] == 'rule_ambiguous':
        return dict(status='rejected', reason='rule_ambiguous', fallback=False, trace=trace, extraction=None)
    quality=screen(source,registered_rule,primary['result']) if primary.get('result') else dict(passed=False,reasons=[primary['status']])
    trace.append(dict(action='screen_registered_output',observation=quality))
    if primary['status'] != 'ok' or not quality['passed']:
        fallback = True
        proposal = discover(source)
        trace.append(dict(action='discover_fallback', observation=proposal))
        if proposal['status'] != 'proposed':
            return dict(status='uncertain', reason=proposal['reason'], fallback=True, trace=trace, extraction=None)
        final = executor(source, proposal['rule'])
        final_rule = proposal['rule']
        trace.append(dict(action='run_fallback_rule', rule=proposal['rule'], observation=final))
    candidate = final.get('result')
    if candidate:candidate=faithful_title(source,final_rule,candidate)
    quality=screen(source,final_rule,candidate) if candidate else dict(passed=False,reasons=[final['status']])
    trace.append(dict(action='screen_final_output',observation=quality))
    good = final['status'] == 'ok' and quality['passed']
    return dict(status='candidate' if good else 'rejected', reason=final['status'],
                fallback=fallback, trace=trace, extraction=candidate if good else None,
                semantic_quality_verified=False, automatic_rule_publication=False)
