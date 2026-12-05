"""Label-free correspondence context for an uncalibrated opt-in Judge revision."""
from collections import Counter, defaultdict
from copy import deepcopy
import hashlib
import json
import re

from lxml import html

VERSION = 'judge-correspondence-1.4.0-experimental'
TAGS = {'paragraph': {'p'}, 'heading': {'h1','h2','h3','h4','h5','h6'},
        'code': {'pre'}, 'list_item': {'li'}, 'footnote': {'p','li'},
        'quote': {'blockquote','p'}, 'table': {'table'}}
ANCHORS = {
    'correspondence': 'Search all candidate blocks before claiming omission. A text moved to another position is an order defect, not missing text. Exact whitespace-folded correspondence is only a location aid; it does not prove code formatting, article membership or semantic fidelity. Multiple matching source nodes are ambiguous; do not choose one silently.',
    'sequence_and_attributes': 'A substantive paragraph moved across article sections is structure=1/major when the narrative order is materially disrupted. Incorrect ordered-list numbering is structure=2/major where step identifiers are changed; distinguish harmless visual markers from meaningful ordinals. Compare every footnote_label with source note marker even when the note text itself matches; one wrong marker is 3/minor. Judge the actual effect, not the presence of auxiliary records.',
    'title_scope': 'When a unique meaningful article title is established from source, an empty candidate.title is title=0/critical, not a missing-number minor. A header h2 can be the article title; h1 is not mandatory. A preserved title field need not be duplicated as a block. Browser title versus visible article title can remain ambiguous. Read source nodes and HTML directly; absence of citation-menu suggestions never means source evidence is absent.',
    'dimension_scope': 'Additional duplicate paragraphs are cleanliness defects, not missing content. Evaluate completeness independently. Format applies to substantive tables as well as code: inspect row/column boundaries and cell contents. Do not mark format not_applicable merely because there is no code. Layout-navigation tables may instead be noise; establish the boundary from source.',
}


def fold(text):
    return ' '.join(text.split())


def context(prompt):
    """Emit facts without labels, expected scores, decisions or code execution."""
    tree=html.document_fromstring(prompt['source']['html'])
    bypath={tree.getroottree().getpath(n):n for n in tree.iter() if isinstance(n.tag,str)}
    source=prompt['source']['nodes'];blocks=prompt['candidate']['blocks']
    index=defaultdict(list)
    for position,n in enumerate(source):
        if n['xpath'] not in bypath or ''.join(bypath[n['xpath']].itertext())!=n['text']:
            raise ValueError('Unbound source context')
        if fold(n['text']):index[fold(n['text'])].append((position,n))
    occurrences=defaultdict(list)
    for b in blocks:
        if fold(b['text']):occurrences[fold(b['text'])].append(b['ref'])
    matches=[];anchors=[]
    for b in blocks:
        candidates=index.get(fold(b['text']),[])
        allowed=TAGS.get(b['kind'])
        if allowed:candidates=[(pos,n) for pos,n in candidates if n['tag'] in allowed]
        refs=[n['ref'] for _,n in candidates]
        row=dict(candidate_ref=b['ref'],source_refs=refs,
                 match_status='unique' if len(refs)==1 else 'ambiguous' if refs else 'no_exact_text_match')
        if len(refs)==1:
            pos,n=candidates[0];node=bypath[n['xpath']]
            anchors.append((b['ref'],pos,n['ref']))
            if n['tag']=='li' and node.getparent().tag=='ol':
                parent=node.getparent();items=[c for c in parent if c.tag=='li']
                try:
                    current=int(parent.get('start',len(items) if 'reversed' in parent.attrib else 1))
                    step=-1 if 'reversed' in parent.attrib else 1
                    for item in items:
                        if item.get('value') is not None:current=int(item.get('value'))
                        if item is node:break
                        current+=step
                    row['ordered_list']=dict(source_ordinal=current,candidate_ordinal=b.get('ordinal'),
                                             source_ref=n['ref'],markup_ref='s:html')
                except (ValueError,TypeError):row['ordered_list']=dict(status='invalid_source_number')
            if b['kind']=='footnote':
                marker=re.match(r'\s*(\[\d+\])',n['text'])
                row['note_marker']=dict(source_marker=marker.group(1) if marker else None,
                                        candidate_label=b.get('footnote_label'))
        matches.append(row)
    inversions=[]
    # Only unambiguous one-to-one text anchors may establish source order.
    counts=Counter(pos for _,pos,_ in anchors)
    unique=[a for a in anchors if counts[a[1]]==1]
    for left,right in zip(unique,unique[1:]):
        if left[1]>right[1]:inversions.append(dict(left_candidate=left[0],right_candidate=right[0],
            left_source=left[2],right_source=right[2]))
    titles=[]
    for n in source:
        node=bypath[n['xpath']]
        if n['tag']=='h1' or (n['tag']=='h2' and any(a.tag=='header' for a in node.iterancestors())):
            titles.append(dict(source_ref=n['ref'],tag=n['tag'],xpath=n['xpath'],text=n['text']))
    return dict(version=VERSION,text_matches=matches,
                repeated_candidate_text=[dict(candidate_refs=refs) for refs in occurrences.values() if len(refs)>1],
                unique_anchor_adjacent_inversions=inversions,title_locations=titles,
                source_table_count=len(tree.xpath('//table')),
                candidate_table_refs=[b['ref'] for b in blocks if b['kind']=='table'],
                scoring_authority=False,semantic_quality_proven=False)


def augment(prompt, *, max_prompt_chars=300000, max_prompt_bytes=1048576):
    """Preserve frozen input and enforce limits after adding correspondence."""
    for value in (max_prompt_chars,max_prompt_bytes):
        if type(value) is not int or value<=0:raise ValueError('Invalid prompt limit')
    if prompt['source']['truncated'] or prompt['protocol']['mode']!='source_only' or 'gold' in prompt:
        raise ValueError('Full source-only input required')
    result=deepcopy(prompt)
    result['protocol']['correspondence_protocol']=VERSION
    result['protocol']['scoring_boundaries'].update(ANCHORS)
    result['correspondence']=context(prompt)
    raw=json.dumps(result,ensure_ascii=False,sort_keys=True).encode('utf-8')
    audit=dict(version=VERSION,prompt_chars=len(raw.decode('utf-8')),prompt_bytes=len(raw),
        prompt_sha256=hashlib.sha256(raw).hexdigest(),model_calls=0,reward_eligible=False,
        quality_calibrated=False,live_execution_enabled=False)
    if audit['prompt_chars']>max_prompt_chars or len(raw)>max_prompt_bytes:
        audit.update(status='blocked',reason='expanded_prompt_limit')
        return None,audit
    audit.update(status='prepared_offline',reason='requires_new_model_validation')
    return result,audit
