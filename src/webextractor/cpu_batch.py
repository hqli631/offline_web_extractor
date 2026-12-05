"""Small CPU reuse runtime: trusted XPath, version cache, TTL, bounded fallback.

Fast path deliberately avoids per-page process startup. This benchmark runtime
accepts already validated rules/local HTML; it is not a hostile-input sandbox.
"""
from copy import deepcopy
import json
import math
from pathlib import Path
import time
from .agent_rules import _execute, validate_rule, RuleExecutionError, MAX_SOURCE_BYTES
from .cluster_episode import structural_checks
from .cluster_release import quality_metrics, canonical_content
from .rule_registry import digest


class VersionCache:
    def __init__(self, directory):
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.entries = {}
        for path in self.directory.glob('*.json'):
            row = json.loads(path.read_bytes())
            if digest(row['entry']) != row['sha256']:
                raise ValueError('Cache digest mismatch')
            e = row['entry']; self.entries[(e['cluster_id'], e['version'])] = e
        self.events = []
        log = self.directory/'events.jsonl'
        if log.exists():
            for line in log.read_text(encoding='utf-8').splitlines():
                e = json.loads(line)
                if e['previous_sha256'] != (digest(self.events[-1]) if self.events else None):
                    raise ValueError('Cache event chain broken')
                self.events.append(e)

    def _event(self, **event):
        row = dict(event, sequence=len(self.events)+1, previous_sha256=digest(self.events[-1]) if self.events else None)
        with (self.directory/'events.jsonl').open('a',encoding='utf-8') as f:
            f.write(json.dumps(row,ensure_ascii=False)+chr(10))
        self.events.append(row)

    def add(self, cluster_id, version, rule, *, now, ttl_seconds, validation, provenance):
        if not cluster_id.replace('-','').replace('_','').isalnum() or type(version) is not int or version<1:
            raise ValueError('Invalid cache identity')
        if not math.isfinite(ttl_seconds) or ttl_seconds<=0:
            raise ValueError('Positive finite TTL required')
        if (cluster_id,version) in self.entries:
            raise ValueError('Immutable cache version exists')
        rule=validate_rule(rule)
        row=dict(cluster_id=cluster_id,version=version,rule=rule,created_at=now,
                 expires_at=now+ttl_seconds,validation=deepcopy(validation),provenance=deepcopy(provenance))
        path=self.directory/(cluster_id+'-v'+str(version)+'.json')
        with path.open('x',encoding='utf-8') as f:json.dump(dict(entry=row,sha256=digest(row)),f,ensure_ascii=False,indent=2)
        self.entries[(cluster_id,version)]=row
        return deepcopy(row)

    def active_version(self,cluster_id):
        active=None
        for e in self.events:
            if e['cluster_id']==cluster_id and e['action'] in ('activate','rollback'):
                active=e['version']
        return active

    def select(self,cluster_id,*,now,version=None):
        active=self.active_version(cluster_id)
        if version is not None and version!=active:
            return None,'version_not_active'
        row=self.entries.get((cluster_id,active))
        if row is None:return None,'cache_miss'
        if now>=row['expires_at']:return None,'expired'
        return deepcopy(row),'hit'

    def activate(self,cluster_id,version,*,now):
        row=self.entries[(cluster_id,version)]
        if row['validation']!={'reference':True,'development':True,'holdout':True}:
            raise ValueError('Three passing validation gates required')
        if now>=row['expires_at']:raise ValueError('Cannot activate expired version')
        self._event(action='activate',cluster_id=cluster_id,version=version,
                    parent=self.active_version(cluster_id),at=now)

    def rollback(self,cluster_id,*,now,reason):
        current=self.active_version(cluster_id)
        event=next((e for e in reversed(self.events) if e['cluster_id']==cluster_id and e['version']==current and e['action']=='activate'),None)
        if event is None or event['parent'] is None:raise ValueError('No previous version')
        parent=event['parent']; row=self.entries[(cluster_id,parent)]
        if now>=row['expires_at']:raise ValueError('Parent expired; no silent resurrection')
        self._event(action='rollback',cluster_id=cluster_id,version=parent,from_version=current,reason=reason,at=now)
        return parent


def execute_cpu(source,rule):
    wall=time.perf_counter(); cpu=time.process_time()
    try:
        if not isinstance(source,bytes) or len(source)>MAX_SOURCE_BYTES:
            raise ValueError('Local byte input within size limit required')
        result=_execute(source,validate_rule(rule))
        extraction=result.get('result') or {}
        reasons=[]
        if result['status']!='ok' or not extraction.get('blocks'):reasons.append('empty_or_runtime_failure')
        _,coverage,purity=quality_metrics(source,extraction)
        checks=structural_checks(source,extraction)
        # Empty <pre> placeholders carry no code; preserve nonempty whitespace exactly.
        clean,_=canonical_content(source)
        if clean is not None:
            expected=[''.join(n.itertext()).replace(chr(13),'').strip(chr(10)) for n in clean.xpath('.//pre')]
            expected=[text for text in expected if text.strip()]
            code=[b['text'].replace(chr(13),'').strip(chr(10)) for b in extraction.get('blocks',[]) if b['kind']=='code']
            checks['format']=all(text in code for text in expected) if expected else None
        if coverage is not None and coverage<.95:reasons.append('partial_coverage')
        if coverage is not None and purity<.98:reasons.append('quality_fail')
        if any(v is False for v in checks.values()):reasons.append('structure_or_format_fail')
        status=reasons[0] if reasons else 'ok'
        row=dict(status=status,success=not reasons,extraction=extraction,match_count=result['match_count'],
                 coverage=coverage,purity=purity,checks=checks,reasons=reasons)
    except RuleExecutionError as e:
        row=dict(status=e.status,success=False,extraction=None,match_count=e.match_count,reasons=[e.status])
    except Exception:
        row=dict(status='runtime_error',success=False,extraction=None,match_count=None,reasons=['runtime_error'])
    row.update(cpu_seconds=time.process_time()-cpu,wall_seconds=time.perf_counter()-wall)
    return row


class BatchExecutor:
    def __init__(self,cache,fallback,*,max_fallback_calls):
        self.cache=cache;self.fallback=fallback;self.max_fallback_calls=max_fallback_calls
        self.fallback_calls=0;self.events=[]

    def run(self,cluster_id,page_id,source,*,now):
        cached,cache_status=self.cache.select(cluster_id,now=now)
        primary=execute_cpu(source,cached['rule']) if cached else dict(success=False,status=cache_status,extraction=None,reasons=[cache_status])
        row=dict(cluster_id=cluster_id,page_id=page_id,cache_status=cache_status,
                 rule_version=cached['version'] if cached else None,primary=primary,
                 fallback=False,fallback_reason=primary['reasons'],final=primary)
        if not primary['success']:
            if self.fallback_calls>=self.max_fallback_calls:
                row['fallback_status']='budget_exhausted'
            else:
                self.fallback_calls+=1;row['fallback']=True
                # A callback may run a real Agent or an explicitly labelled offline fixture.
                reply=self.fallback(dict(cluster_id=cluster_id,page_id=page_id,source=source,
                                         reasons=primary['reasons'],prior_rule=cached['rule'] if cached else None))
                row['fallback_trace']=reply
                final=execute_cpu(source,reply['rule'])
                row.update(final=final,fallback_status='accepted' if final['success'] else 'rejected')
        self.events.append(row)
        return row
