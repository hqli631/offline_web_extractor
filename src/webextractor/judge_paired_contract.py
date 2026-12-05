"""JSON Schema contract for paired evidence; validation never repairs a response.

This is a local contract, not proof of provider-side constrained decoding.
The small interpreter supports only the keywords emitted here and fails closed
on any unsupported keyword. Original semantic/evidence guards still run after it.
"""
from . import judge_paired_candidate as base
from .judge_response_protocol import decode

VERSION='paired-contract-1.0.0'

def obj(properties):
    return dict(type='object',properties=properties,required=list(properties),additionalProperties=False)

def evidence_shape(source_min,candidate_min,source_max=8,candidate_max=8):
    return obj(dict(
        source_ids=dict(type='array',items={'$ref':'#/$defs/source_id'},minItems=source_min,maxItems=source_max,uniqueItems=True),
        candidate_ids=dict(type='array',items={'$ref':'#/$defs/candidate_id'},minItems=candidate_min,maxItems=candidate_max,uniqueItems=True)))

def response_schema(original,receipt):
    prompt=base.lock_prompt(original,receipt)
    expected=prompt['protocol']['output']
    empty=expected['candidate_receipt']['body_text_empty'] and expected['candidate_receipt']['title_empty']
    candidate_min=0 if empty else 1
    # Each split is an upper-bound allocation, so branches can overlap: anyOf.
    # Empty textual output can still have registered typed-field evidence.
    # The frozen validator makes the candidate channel optional, not forbidden.
    total=dict(anyOf=[evidence_shape(1,candidate_min,i,8-i) for i in range(1,9-candidate_min)])
    def dimension(name):
        variants=[]
        for kind in ('scored','partial'):
            variants.append(obj(dict(
                rating=obj(dict(kind=dict(const=kind),value=dict(type='integer',minimum=0,maximum=4),severity=dict(enum=['none','minor','major','critical']))),
                reason=dict(type='string',minLength=1),evidence=total)))
        for kind in (('unscored','not_applicable') if name=='format' else ('unscored',)):
            variants.append(obj(dict(
                rating=obj(dict(kind=dict(const=kind),value=dict(type='null'),severity=dict(const='unknown' if kind=='unscored' else 'none'))),
                reason=dict(type='string',minLength=1),evidence=evidence_shape(0,0,0,0))))
        return dict(oneOf=variants)
    schema=obj(dict(schema_version=dict(const=15),candidate_receipt=dict(const=expected['candidate_receipt']),scope=dict(const=receipt['scope']),
        assessment=obj(dict(schema_version=dict(const=1),dimensions=obj({name:dimension(name) for name in expected['assessment']['dimensions']})))))
    schema.update({'$schema':'https://json-schema.org/draft/2020-12/schema',
        '$defs':dict(source_id=dict(type='string',enum=list(prompt['source_evidence_catalog'])),
                     candidate_id=dict(type='string',enum=list(prompt['candidate_evidence_catalog'])) )})
    return schema

KEYWORDS={'$schema','$defs','$ref','type','properties','required','additionalProperties','const','enum',
          'items','minItems','maxItems','uniqueItems','minimum','maximum','minLength','anyOf','oneOf'}

def _same(a,b):
    if type(a) is not type(b):return False
    if isinstance(a,dict):return set(a)==set(b) and all(_same(a[k],b[k]) for k in a)
    if isinstance(a,list):return len(a)==len(b) and all(_same(x,y) for x,y in zip(a,b))
    return a==b

def validate_schema(value,schema,root=None):
    root=schema if root is None else root
    if not isinstance(schema,dict) or set(schema)-KEYWORDS:raise ValueError('Unsupported contract schema')
    if '$ref' in schema:
        if set(schema)!={'$ref'} or not schema['$ref'].startswith('#/$defs/'):raise ValueError('Unsupported contract reference')
        return validate_schema(value,root['$defs'][schema['$ref'].split('/')[-1]],root)
    for keyword in ('anyOf','oneOf'):
        if keyword in schema:
            count=0
            for branch in schema[keyword]:
                try:validate_schema(value,branch,root)
                except ValueError:pass
                else:count+=1
            if not count or keyword=='oneOf' and count!=1:raise ValueError('Response violates contract branch')
    if 'const' in schema and not _same(value,schema['const']):raise ValueError('Response violates contract constant')
    if 'enum' in schema and not any(_same(value,v) for v in schema['enum']):raise ValueError('Response violates contract enum')
    kind=schema.get('type')
    types={'object':dict,'array':list,'string':str,'integer':int,'null':type(None)}
    if kind is not None and (kind not in types or type(value) is not types[kind]):raise ValueError('Response violates contract type')
    if kind=='object':
        if not set(schema.get('required',[]))<=set(value):raise ValueError('Missing contract field')
        properties=schema.get('properties',{})
        if schema.get('additionalProperties') is False and set(value)-set(properties):raise ValueError('Extra contract field')
        for key in set(value)&set(properties):validate_schema(value[key],properties[key],root)
    if kind=='array':
        if len(value)<schema.get('minItems',0) or len(value)>schema.get('maxItems',len(value)):raise ValueError('Response violates evidence cardinality')
        if schema.get('uniqueItems') and any(_same(v,w) for i,v in enumerate(value) for w in value[:i]):raise ValueError('Duplicate contract item')
        for item in value:validate_schema(item,schema.get('items',{}),root)
    if kind=='integer' and not schema.get('minimum',value)<=value<=schema.get('maximum',value):raise ValueError('Response violates score bounds')
    if kind=='string' and len(value)<schema.get('minLength',0):raise ValueError('Empty contract string')
    return True

def validate_locked(content,prompt,receipt,original):
    value,_=decode(content)
    validate_schema(value,response_schema(original,receipt))
    return base.validate_locked(value,prompt,receipt,original)
