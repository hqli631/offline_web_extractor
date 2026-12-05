"""Bind decoded Unicode HTML before feeding legacy byte-based prompt builders."""
import hashlib
from lxml import html

from .judge_boundaries import prepare_boundary_source

VERSION='judge-unicode-source-1.0.0'


def signature(tree, skip=None):
    return [(n.tag,dict(n.attrib),n.text,n.tail) for n in tree.iter() if n is not skip]


def prepare_unicode(source,predicted,**kwargs):
    if not isinstance(source,str) or not source.strip():
        raise ValueError('Explicit decoded Unicode HTML required')
    # A Unicode value is already decoded. Do not encode it and let lxml guess
    # a legacy charset. Insert a first UTF-8 declaration into the new artifact.
    parser=html.HTMLParser(no_network=True)
    tree=html.document_fromstring(source,parser=parser)
    head=tree.find('head')
    if head is None:
        head=html.Element('head');tree.insert(0,head)
    before=signature(tree)
    declaration=html.Element('meta',charset='utf-8');head.insert(0,declaration)
    serialized=html.tostring(tree,encoding='unicode')
    reparsed=html.document_fromstring(serialized.encode('utf-8'),parser=html.HTMLParser(no_network=True))
    inserted=reparsed.find('head')[0]
    if inserted.tag!='meta' or inserted.get('charset')!='utf-8' or signature(reparsed,inserted)!=before:
        raise ValueError('Unicode roundtrip changed DOM text or attributes')
    prompt,registry,audit=prepare_boundary_source(serialized,predicted,**kwargs)
    if prompt is None:return prompt,registry,audit
    bound=html.document_fromstring(prompt['source']['html'],parser=html.HTMLParser(no_network=True))
    if signature(bound,bound.find('head')[0])!=before:
        raise ValueError('Prompt construction changed decoded HTML')
    audit.update(unicode_source_version=VERSION,decoded_source_sha256=hashlib.sha256(source.encode()).hexdigest(),
        utf8_declaration_added=True,dom_text_attributes_roundtrip=True,
        input_is_new_serialization=True,historical_artifacts_unchanged=True)
    return prompt,registry,audit
