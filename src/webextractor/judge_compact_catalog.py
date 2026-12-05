"""Lossless tabular encoding of evidence metadata; no source text reduction."""
from copy import deepcopy
from . import judge_catalog_evidence as base
from .judge_pilot import digest
from .judge_evidence_facts import registry

VERSION='judge-compact-catalog-4.4.0-experimental'
GUIDANCE=('LOSSLESS TABLE ENCODING: candidate_judge_evidence_catalog and '
    'evidence_facts.evidence_entries use groups of columns/rows tables. Each '
    'table has columns and rows of values in column order. The order list '
    'contains [table_index,row_index] pairs reconstructing original record '
    'order; table columns preserve exactly which keys existed. Reconstruct '
    'each record by zipping columns and row values. Catalog rows contain ref, '
    'offset and length instead of repeating quote text: the exact quote is '
    'registered_text[ref][offset:offset+length] using Unicode character offsets. '
    'Read the full source node/candidate block or typed field already provided '
    'to interpret that fragment. The evidence_id has the same schema7 meaning. '
    'No text, field, score or evidence location was removed. Return ID lists '
    'as specified; do not return table rows, reconstructed text or extra keys.')

def pack(rows):
    tables=[];groups={};order=[]
    for row in rows:
        keys=tuple(sorted(row))
        if keys not in groups:groups[keys]=len(tables);tables.append(dict(columns=list(keys),rows=[]))
        index=groups[keys];table=tables[index]
        order.append([index,len(table['rows'])]);table['rows'].append([row[k] for k in keys])
    return dict(tables=tables,order=order)

def unpack(table):
    if not isinstance(table,dict) or set(table)!={'tables','order'} or not isinstance(table['tables'],list) or not isinstance(table['order'],list):raise ValueError('Invalid evidence table')
    tables=table['tables'];result=[];expected=set()
    for i,t in enumerate(tables):
        if not isinstance(t,dict) or set(t)!={'columns','rows'}:raise ValueError('Invalid group')
        columns=t['columns']
        if not isinstance(columns,list) or any(type(c) is not str for c in columns) or columns!=sorted(set(columns)) or not isinstance(t['rows'],list):raise ValueError('Invalid columns')
        for j,row in enumerate(t['rows']):
            if not isinstance(row,list) or len(row)!=len(columns):raise ValueError('Invalid row')
            expected.add((i,j))
    seen=set()
    for pair in table['order']:
        if not isinstance(pair,list) or len(pair)!=2 or any(type(i) is not int for i in pair) or tuple(pair) not in expected or tuple(pair) in seen:raise ValueError('Invalid table order')
        seen.add(tuple(pair));i,j=pair
        result.append(dict(zip(tables[i]['columns'],tables[i]['rows'][j])))
    if seen!=expected:raise ValueError('Missing table row')
    return result

def lock_prompt(prompt,receipt):
    value=base.lock_prompt(prompt,receipt);value['protocol']['version']=VERSION
    value['protocol']['constraints'].append(GUIDANCE)
    value['candidate_judge_evidence_catalog']=pack([dict(evidence_id=e['evidence_id'],ref=e['ref'],offset=e['offset'],length=len(e['quote'])) for e in value['candidate_judge_evidence_catalog']])
    value['evidence_facts']['evidence_entries']=pack(value['evidence_facts']['evidence_entries'])
    return value

def project(prompt):
    value=deepcopy(prompt)
    if value['protocol']['version']!=VERSION or value['protocol']['constraints'].count(GUIDANCE)!=1:raise ValueError('Compact protocol drift')
    value['protocol']['version']=base.VERSION;value['protocol']['constraints'].remove(GUIDANCE)
    for owner,key in ((value['evidence_facts'],'evidence_entries'),(value,'candidate_judge_evidence_catalog')):
        table=owner[key];rows=unpack(table)
        if pack(rows)!=table:raise ValueError('Noncanonical evidence table')
        owner[key]=rows
    refs=registry(value);expanded=[]
    for e in value['candidate_judge_evidence_catalog']:
        if set(e)!={'evidence_id','ref','offset','length'} or e['ref'] not in refs or type(e['offset']) is not int or type(e['length']) is not int or e['offset']<0 or not 0<e['length']<=400 or e['offset']+e['length']>len(refs[e['ref']]):raise ValueError('Invalid catalog span')
        expanded.append(dict(evidence_id=e['evidence_id'],ref=e['ref'],offset=e['offset'],quote=refs[e['ref']][e['offset']:e['offset']+e['length']]))
    value['candidate_judge_evidence_catalog']=expanded
    return value

def validate_locked(content,prompt,receipt):
    checked=base.validate_locked(content,project(prompt),receipt)
    checked.update(version=VERSION,lossless_evidence_table_sha256=digest(prompt['candidate_judge_evidence_catalog']),
        metadata_compaction_only=True,source_and_candidate_text_unchanged=True)
    return checked
