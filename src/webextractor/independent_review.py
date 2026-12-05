"""Source-first human submissions, immutable receipts and descriptive agreement.

Software can enforce separation and evidence validity, not prove who typed a
submission. Reviewer independence is a signed human declaration, reported as such.
"""
import hashlib
import json
from collections import Counter
from pathlib import Path
from lxml import html

DIMENSIONS = ('completeness','cleanliness','structure','title','format')
KINDS = {'paragraph','heading','list_item','code','table','quote','footnote'}
ATTRS = ('heading_level','list_type','depth','ordinal','footnote_label','source_id')

def encode(value):
    return (json.dumps(value, ensure_ascii=False, indent=2)+'\n').encode('utf-8')

def digest(value):
    return hashlib.sha256(value if isinstance(value,bytes) else encode(value)).hexdigest()

def load(path):
    return json.loads(Path(path).read_bytes())

def save_new(path,value):
    path=Path(path); path.parent.mkdir(parents=True,exist_ok=True)
    with path.open('xb') as stream: stream.write(encode(value))

def evidence(tree,item):
    if not isinstance(item,dict) or set(item)!={'xpath','quote'}:
        raise ValueError('Evidence needs exactly xpath and quote')
    try: nodes=tree.xpath(item['xpath'])
    except Exception: raise ValueError('Invalid evidence XPath') from None
    if len(nodes)!=1 or not isinstance(nodes[0],html.HtmlElement):
        raise ValueError('Evidence XPath must identify one source element')
    text=''.join(nodes[0].itertext())
    quote=item['quote']
    if not isinstance(quote,str) or not quote.strip() or (quote not in text and ' '.join(quote.split()) not in ' '.join(text.split())):
        raise ValueError('Quote not present at evidence XPath')

def validate_gold(value,sources):
    if set(value)!={'reviewer','independent_declaration','cases'} or not value['reviewer'].strip() or value['independent_declaration'] is not True:
        raise ValueError('Named human independent declaration required')
    if set(value['cases'])!=set(sources): raise ValueError('All blind cases required')
    for code,row in value['cases'].items():
        if set(row)!={'title','title_evidence','blocks','excluded','status','reason'}: raise ValueError('Gold case fields invalid')
        if row['status'] not in ('resolved','uncertain') or not row['reason'].strip(): raise ValueError('Status and reason required')
        tree=html.document_fromstring(sources[code],parser=html.HTMLParser(no_network=True))
        evidence(tree,row['title_evidence'])
        if not isinstance(row['title'],str) or not row['title'].strip(): raise ValueError('Title required')
        if ' '.join(row['title'].split()) not in ' '.join(row['title_evidence']['quote'].split()):raise ValueError('Title text must be supported by its source quote')
        if not row['blocks']: raise ValueError('Ordered body blocks required')
        for block in row['blocks']:
            if not {'kind','text','evidence'}<=set(block) or set(block)-{'kind','text','evidence',*ATTRS}: raise ValueError('Block fields invalid')
            if block['kind'] not in KINDS or not isinstance(block['text'],str) or not block['text'].strip(): raise ValueError('Block kind/text required')
            if block['kind']=='heading' and (type(block.get('heading_level')) is not int or not 1<=block['heading_level']<=6): raise ValueError('Heading level required')
            if block['kind']=='list_item' and (block.get('list_type') not in ('ordered','unordered') or type(block.get('depth')) is not int or block['depth']<0 or block['list_type']=='ordered' and type(block.get('ordinal')) is not int): raise ValueError('List metadata required')
            if block['kind']=='footnote' and not block.get('footnote_label'): raise ValueError('Footnote label required')
            evidence(tree,block['evidence'])
            node=tree.xpath(block['evidence']['xpath'])[0]
            # Ordinary text may exclude inline UI, but cannot introduce words
            # absent from the cited node. Tables serialize cells separately.
            if block['kind'] not in ('code','table') and ' '.join(block['text'].split()) not in ' '.join(''.join(node.itertext()).split()):
                raise ValueError('Block text not supported by source element')
            # Code content must be copied literally, preserving indentation.
            if block['kind']=='code' and block['text'].replace('\r\n','\n').strip('\n')!=''.join(node.itertext()).replace('\r\n','\n').strip('\n'):
                raise ValueError('Code annotation must preserve complete source whitespace')
        if not isinstance(row['excluded'],list):raise ValueError('Excluded regions must be a list')
        for item in row['excluded']:
            if set(item)!={'evidence','reason'} or not item['reason'].strip():raise ValueError('Exclusion reason required')
            evidence(tree,item['evidence'])
    return value

def validate_ratings(value,ids):
    if set(value)!={'reviewer','independent_declaration','cases'} or not value['reviewer'].strip() or value['independent_declaration'] is not True:
        raise ValueError('Independent human declaration required')
    if set(value['cases'])!=set(ids):raise ValueError('Every candidate must be rated')
    for row in value['cases'].values():
        if set(row)!={'dimensions','overall','reason'} or row['overall'] not in ('pass','uncertain','fail') or not row['reason'].strip():raise ValueError('Overall rating invalid')
        if set(row['dimensions'])!=set(DIMENSIONS):raise ValueError('Five dimensions required')
        for name,d in row['dimensions'].items():
            if set(d)!={'score','status','severity','reason','source_evidence','candidate_indexes'}:raise ValueError('Rating fields invalid')
            if d['status'] not in ('scored','unscored','not_applicable'):raise ValueError('Rating status invalid')
            if d['status']=='scored':
                if type(d['score']) is not int or not 0<=d['score']<=4 or d['severity'] not in ('none','minor','major','critical') or (d['score']==4)!=(d['severity']=='none'):raise ValueError('Inconsistent rating')
                if not d['source_evidence']:raise ValueError('Source evidence required')
            elif d['score'] is not None or d['severity']!=('unknown' if d['status']=='unscored' else 'none') or d['status']=='not_applicable' and name!='format':raise ValueError('Abstention invalid')
            if not isinstance(d['candidate_indexes'],list) or any(type(i) is not int or i<0 for i in d['candidate_indexes']):raise ValueError('Candidate positions invalid')
            if not isinstance(d['reason'],str) or not d['reason'].strip():raise ValueError('Rating reason required')
    return value

def kappa(pairs,levels):
    if not pairs:return dict(value=None,n=0,reason='no_comparable_pairs')
    index={x:i for i,x in enumerate(levels)}; n=len(pairs)
    a=Counter(x for x,y in pairs); b=Counter(y for x,y in pairs)
    weight=lambda x,y: ((index[x]-index[y])/max(1,len(levels)-1))**2
    observed=sum(weight(x,y) for x,y in pairs)/n
    expected=sum(a[x]*b[y]*weight(x,y) for x in levels for y in levels)/n**2
    return dict(value=1-observed/expected if expected else None,n=n,reason=None if expected else 'zero_expected_disagreement')

def gold_agreement(a,b):
    shared=union=equal=aligned=0; kinds=[]
    for code,x in a['cases'].items():
        y=b['cases'][code]
        def occurrences(blocks):
            counts=Counter();out={}
            for z in blocks:
                p=z['evidence']['xpath'];out[(p,counts[p])]=z;counts[p]+=1
            return out
        ax=occurrences(x['blocks']);bx=occurrences(y['blocks'])
        shared+=len(ax.keys()&bx.keys());union+=len(ax.keys()|bx.keys())
        for path in ax.keys()&bx.keys():
            aligned+=1;kinds.append((ax[path]['kind'],bx[path]['kind']))
            equal+=all(ax[path].get(k)==bx[path].get(k) for k in ('kind','text',*ATTRS))
    return dict(inclusion_intersection=shared,inclusion_union=union,inclusion_agreement=shared/union if union else None,
                aligned_blocks=aligned,structure_matches=equal,structure_agreement=equal/aligned if aligned else None,
                exact_cases=sum(candidate_from_gold(a['cases'][c])==candidate_from_gold(b['cases'][c]) for c in a['cases']),
                kind_agreement=sum(x==y for x,y in kinds)/len(kinds) if kinds else None,
                weighted_kappa_applicable=False,reason='Block kinds are nominal; weighted kappa is computed for ordinal candidate scores in phase two.')

def rating_agreement(a,b):
    pairs=[(a['cases'][c]['dimensions'][d]['score'],b['cases'][c]['dimensions'][d]['score']) for c in a['cases'] for d in DIMENSIONS if a['cases'][c]['dimensions'][d]['status']==b['cases'][c]['dimensions'][d]['status']=='scored']
    same=sum(a['cases'][c]['overall']==b['cases'][c]['overall'] for c in a['cases'])
    return dict(decision_matches=same,decision_total=len(a['cases']),decision_agreement=same/len(a['cases']),weighted_kappa=kappa(pairs,list(range(5))))

def candidate_from_gold(row):
    return dict(title=row['title'],blocks=[{k:v for k,v in b.items() if k!='evidence'} for b in row['blocks']])
