"""Explicit model-selected article scope and per-dimension claims, opt-in v2.

Location checks do not certify that the model selected the right article.
Existing v1 responses, evidence validators and execution paths stay unchanged.
"""
from copy import deepcopy
import hashlib
import json

from lxml import html

from .judge_evidence_facts import prepare as typed_prepare, assess as typed_assess, registry
from .judge_consistency import inspect_assessment
from .judge_response_protocol import decode
from .rubrics_v2 import DIMENSIONS

VERSION='judge-basis-1.7.0-experimental'
REGION_TAGS={'main','article','section','div','nav','footer','header','form','aside','table','body'}


def regions(prompt):
    # registry() rebinds source text, attributes and provenance to complete HTML.
    registry(prompt)
    tree=html.document_fromstring(prompt['source']['html'],parser=html.HTMLParser(no_network=True))
    paths={tree.getroottree().getpath(n):n for n in tree.iter() if isinstance(n.tag,str)}
    result=[]
    for path,node in paths.items():
        if node.tag not in REGION_TAGS:continue
        refs=[n['ref'] for n in prompt['source']['nodes']
              if n['xpath']==path or n['xpath'].startswith(path+'/')]
        if refs:
            result.append(dict(ref=f'd:{len(result)}',xpath=path,tag=node.tag,
                attributes={k:node.get(k) for k in ('id','class','role') if node.get(k) is not None},
                source_refs=refs))
    if len(result)>2000:raise ValueError('Region catalogue exceeds limit')
    return result


def prepare(prompt,*,max_prompt_chars=500000,max_prompt_bytes=2097152):
    for limit in (max_prompt_chars,max_prompt_bytes):
        if type(limit) is not int or limit<=0:raise ValueError('Invalid prompt limit')
    new,audit=typed_prepare(prompt,max_prompt_chars=max_prompt_chars,max_prompt_bytes=max_prompt_bytes)
    if new is None:return None,audit
    new['article_scope_options']=regions(new)
    new['protocol']['version']=VERSION
    new['protocol']['constraints']=[c for c in new['protocol']['constraints']
        if not c.startswith('Use exactly five dimensions.')]
    new['protocol']['constraints'].extend([
        'Return schema_version=2 envelope with exactly scope, basis and assessment plus schema_version. '
        'assessment is the original schema_version=1 five-dimension object described below. No extra keys.',
        'scope records YOUR source interpretation, not trusted gold. Select body_ref from article_scope_options, '
        'exclude_refs only strict descendants of that region. d: references are locations, never evidence citations. '
        'If article boundary is unresolved set body_ref=null, exclude_refs=[], status=uncertain. Never guess.',
        'title_ref is one supplied s:N heading or null if unresolved. Selecting a title requires a nonempty body_ref '
        'and the heading must be inside the selected, nonexcluded region. Use a region broad enough to include the article title. '
        'Do not substitute a heading block for an empty candidate.title field.',
        'basis contains exactly five dimensions; each has claim=faithful|defective|unknown|not_applicable, '
        'source_refs and candidate_refs. Use actual supplied text/attribute refs, no d: refs. '
        'For scored/partial source_refs must include a source citation actually used by that dimension; '
        'all basis refs must also occur in that dimension evidence. claim faithful iff score=4; '
        'defective iff score<4; unknown iff unscored; not_applicable iff that status. '
        'Unscored/not_applicable basis ref lists must be empty.',
        'Scores and scope must be supported independently. Full-text unmatched nodes in selected scope require '
        'coverage inspection but are not automatically semantic omissions. A valid location or a declared faithful claim '
        'does not establish reasoning correctness. Keep brief reasons; no hidden reasoning.'
    ])
    old_output=deepcopy(new['protocol']['output'])
    new['protocol']['output']=dict(schema_version=2,
        scope=dict(body_ref='d:N|null',exclude_refs=['d:N'],title_ref='s:N|null',
                   status='resolved|uncertain',reason='brief article-boundary justification'),
        basis={d:dict(claim='faithful|defective|unknown|not_applicable',
                      source_refs=['s:N or registered s: attribute ref'],candidate_refs=['p:N or p:title or p: attribute ref'])
               for d in DIMENSIONS},assessment=old_output)
    raw=json.dumps(new,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()
    receipt=dict(version=VERSION,status='prepared_offline',prompt_chars=len(raw.decode()),prompt_bytes=len(raw),
        prompt_sha256=hashlib.sha256(raw).hexdigest(),model_calls=0,live_execution_enabled=False,
        quality_gate_passed=False,reward_eligible=False)
    if receipt['prompt_chars']>max_prompt_chars or len(raw)>max_prompt_bytes:
        receipt.update(status='blocked',reason='basis_prompt_limit');return None,receipt
    return new,receipt


def _refs(value, allowed):
    if (not isinstance(value,list) or len(value)>8 or any(type(r) is not str for r in value)
            or len(value)!=len(set(value)) or any(r not in allowed for r in value)):
        raise ValueError('Invalid basis references')


def validate(content,prompt):
    value,decoding=decode(content)
    if (set(value)!={'schema_version','scope','basis','assessment'}
            or type(value['schema_version']) is not int or value['schema_version']!=2):
        raise ValueError('Explicit basis envelope required')
    options=regions(prompt)
    if prompt.get('article_scope_options')!=options:raise ValueError('Scope options changed')
    checked=typed_assess(value['assessment'],prompt)['assessment']
    scope=value['scope']
    if not isinstance(scope,dict) or set(scope)!={'body_ref','exclude_refs','title_ref','status','reason'}:
        raise ValueError('Invalid scope schema')
    if (scope['status'] not in ('resolved','uncertain') or not isinstance(scope['reason'],str)
            or not scope['reason'].strip() or len(scope['reason'])>600):raise ValueError('Invalid scope reason/status')
    byref={r['ref']:r for r in options}
    body=scope['body_ref']
    if body is not None and (not isinstance(body,str) or body not in byref):raise ValueError('Unknown body region')
    _refs(scope['exclude_refs'],byref)
    if body is None:
        if scope['status']!='uncertain' or scope['exclude_refs'] or scope['title_ref'] is not None:
            raise ValueError('Unresolved body cannot establish exclusions/title')
    else:
        basepath=byref[body]['xpath']
        if any(not byref[r]['xpath'].startswith(basepath+'/') for r in scope['exclude_refs']):
            raise ValueError('Exclusion outside selected body')
    source={n['ref']:n for n in prompt['source']['nodes']}
    selected=set(byref[body]['source_refs']) if body is not None else set()
    for r in scope['exclude_refs']:selected-=set(byref[r]['source_refs'])
    title=scope['title_ref']
    if title is not None and (not isinstance(title,str) or title not in selected
            or source[title]['tag'] not in {'h1','h2','h3','h4','h5','h6'}):
        raise ValueError('Title not a nonexcluded source heading')
    basis=value['basis'];refs=registry(prompt)
    if not isinstance(basis,dict) or set(basis)!=set(DIMENSIONS):raise ValueError('Missing dimension basis')
    for name,row in basis.items():
        if not isinstance(row,dict) or set(row)!={'claim','source_refs','candidate_refs'}:
            raise ValueError('Invalid claim schema')
        _refs(row['source_refs'],{r for r in refs if r.startswith('s:')})
        _refs(row['candidate_refs'],{r for r in refs if r.startswith('p:')})
        dimension=checked['dimensions'][name];scored=dimension['status'] in ('scored','partial')
        expected=('faithful' if dimension['score']==4 else 'defective') if scored else (
            'unknown' if dimension['status']=='unscored' else 'not_applicable')
        if row['claim']!=expected:raise ValueError('Claim and original score/status conflict')
        cited={e['ref'] for e in dimension['evidence']}
        if scored and (not row['source_refs'] or not set(row['source_refs']+row['candidate_refs'])<=cited):
            raise ValueError('Basis missing scored source evidence or cites unrelated ref')
        if not scored and (row['source_refs'] or row['candidate_refs']):raise ValueError('Unknown basis must abstain')
    findings=[]
    def flag(code,dimension,locations):findings.append(dict(code=code,dimension=dimension,locations=locations,corrected_score=None))
    full=lambda d:checked['dimensions'][d]['score']==4
    if body is None or scope['status']=='uncertain':flag('article_scope_unresolved',None,[])
    if title is None and checked['dimensions']['title']['status'] in ('scored','partial'):
        flag('scored_title_without_selected_source_heading','title',[])
    if title is not None and not prompt['candidate']['title'].strip() and full('title'):
        flag('declared_source_title_but_empty_output_title','title',[title,'p:title'])
    facts=prompt['evidence_facts']['facts']
    if body is not None and full('completeness'):
        unmatched=[r for r in facts['source_refs_without_exact_block_match'] if r in selected and r!=title
                   and source[r]['tag'] in ('p','li','pre','dt','dd')]
        if unmatched:flag('selected_scope_nodes_without_exact_output_match','completeness',unmatched)
    for pair in facts['unique_anchor_adjacent_inversions']:
        if full('structure') and pair['left_source'] in selected and pair['right_source'] in selected:
            flag('declared_article_order_inverted','structure',[pair])
    consistency=inspect_assessment(prompt,checked)
    severe=any(d['severity'] in ('major','critical') for d in checked['dimensions'].values())
    return dict(version=VERSION,status='fail' if severe else 'uncertain',
        original_response=deepcopy(value),assessment=checked,scope_selected_source_refs=sorted(selected),
        scope_findings=findings,consistency=consistency,decoding=decoding,
        basis_locations_valid=True,source_scope_is_model_interpretation=True,
        semantic_entailment_proven=False,quality_gate_passed=False,reward_eligible=False,
        model_calls=0,human_case_review_required=False)


def evaluate(content,prompt):
    try:return validate(content,prompt)
    except (ValueError,TypeError,KeyError):
        return dict(version=VERSION,status='error',error='invalid_basis_schema_or_evidence',
                    assessment=None,quality_gate_passed=False,reward_eligible=False,model_calls=0)
