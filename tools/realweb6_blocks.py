"""Visible block serialization, with no article-boundary decisions or labels."""
from lxml import html
from src.webextractor.content_blocks import extract_blocks,block_to_dict

def canonical(b):
    return {k:v for k,v in b.items() if k in ('kind','text','list_type','depth','ordinal','heading_level','footnote_label','source_id')}

def source_blocks(raw):
    d=html.document_fromstring(raw,parser=html.HTMLParser(no_network=True,encoding='utf-8'))
    for x in d.xpath('//script|//style|//noscript|//template|//head|//*[@hidden]'):
        if x.getparent() is not None:x.drop_tree()
    body=d.find('body');body=body if body is not None else d
    records=[]
    def emit(b,node):
        b=canonical(b);b['source_id']='b'+str(len(records))
        b['context']='/'.join(str(x.tag)+'#'+x.get('id','')+'.'+'.'.join(x.get('class','').split()) for x in list(node.iterancestors())[::-1][-5:]+[node])[-650:]
        if b['text'].strip():records.append(b)
    def walk(n):
        if not isinstance(n.tag,str):return
        if n.tag=='h1':emit(dict(kind='heading',heading_level=1,text=' '.join(n.text_content().split())),n);return
        if n.tag in {'p','pre','ul','ol','li','table','dt','dd','h2','h3','h4','h5','h6'} or (n.tag=='aside' and (n.get('role')=='doc-footnote' or 'footnote' in n.get('class','').split())):
            for b in extract_blocks(n):emit(block_to_dict(b),n)
            return
        if n.text and n.text.strip():emit(dict(kind='paragraph',text=' '.join(n.text.split())),n)
        for child in n:
            walk(child)
            if child.tail and child.tail.strip():emit(dict(kind='paragraph',text=' '.join(child.tail.split())),n)
    walk(body);return records
