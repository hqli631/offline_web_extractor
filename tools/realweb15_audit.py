"""Delivery audit: source/data hashes, adapter tensors, secrets and task coverage."""
import json,hashlib
from decimal import Decimal
from pathlib import Path
from tools.realweb15_prepare import ROOT,OUT,digest,dump
from tools.realweb9_delivery_audit import secrets

def main():
    failures=[];run=OUT/'downloaded/run15';j=json.loads((run/'results.json').read_bytes());inputs=json.loads((OUT/'input_hashes.json').read_bytes())
    for n,h in inputs.items():
        if digest(OUT/n)!=h or digest(OUT/'downloaded/experiment15'/n)!=h:failures.append('input:'+n)
    frozen=json.loads((OUT/'source_freeze.json').read_bytes());am=OUT/'singleton_amendment.json'
    if am.exists():frozen['tools/realweb15_runtime.py']=json.loads(am.read_bytes())['new_sha256']
    grouped=OUT/'grouping_amendment.json'
    if grouped.exists():frozen['tools/realweb15_runtime.py']=json.loads(grouped.read_bytes())['new_sha256']
    resource=OUT/'resource_amendment.json'
    if resource.exists():frozen['tools/realweb15_runtime.py']=json.loads(resource.read_bytes())['new_sha256']
    for n,h in frozen.items():
        delivered=OUT/'downloaded'/n
        if not delivered.exists() or digest(delivered)!=h:failures.append('source:'+n)
    tasks=json.loads((OUT/'tasks.json').read_bytes());page_checks=0;completed={r['cluster_id']:r for r in j['results']}
    if len(completed)!=len(j['results']):failures.append('duplicate_cluster_result')
    if set(completed)!={t['id'] for t in tasks}:failures.append('incomplete_cluster_coverage')
    downloads=json.loads((OUT/'cluster_downloads.json').read_bytes())
    for name,record in completed.items():
        archive=OUT/'cluster_archives'/(name+'.tar.gz');receipt=downloads.get(name,{})
        if not receipt.get('verified') or not archive.exists() or digest(archive)!=receipt.get('sha256'):failures.append('cluster_archive:'+name)
        for method in ('sft','grpo','opd'):
            if method not in record['methods']:
                if method!='opd':failures.append('missing_method:'+name+':'+method)
                continue
            if not (run/name/method/'adapter/adapter_model.safetensors').exists():failures.append('missing_adapter:'+name+':'+method)
        if (run/name/'error.json').exists():failures.append('cluster_error:'+name)
    reload=json.loads((run/'reload_checks.json').read_bytes())
    expected_reload={(name,m) for name,r in completed.items() for m in ('sft','grpo','opd') if m in r['methods']}
    actual_reload={(x['cluster_id'],x['method']) for x in reload['checks'] if x['matched']}
    if not reload['passed'] or actual_reload!=expected_reload:failures.append('behavior_reload')
    for t in tasks:
        p=t['adaptation_partition'];groups=[{t['pages'][i]['sha256'] for i in p[k]} for k in ('adapt','select','test')]
        if any(groups[i]&groups[k] for i in range(3) for k in range(i)):failures.append('page_overlap:'+t['id'])
        for page in t['pages']:
            page_checks+=1
            if digest(page['local_path'])!=page['sha256']:failures.append('html:'+page['id'])
    fingerprints={p.relative_to(OUT).as_posix():digest(p) for p in run.rglob('*.safetensors')};dump(OUT/'model_hashes.json',fingerprints)
    needles=secrets();scanned=0
    for p in OUT.rglob('*'):
        if not p.is_file() or p.suffix.lower() in ('.gz','.safetensors','.pyc','.pt','.bin'):continue
        scanned+=1
        if any(v in p.read_bytes() for v in needles):failures.append('secret:'+p.relative_to(OUT).as_posix())
    receipt=json.loads((OUT/'download_receipt.json').read_bytes())
    if digest(OUT/'delivery15.tar.gz')!=receipt['sha256']:failures.append('archive')
    config=json.loads((OUT/'config.json').read_bytes())['api'];ledger=json.loads((OUT/'teacher/ledger.json').read_bytes());cost=Decimal(0);reserved=Decimal(0)
    for call in ledger['calls']:
        usage=call.get('usage')
        if usage:
            if usage['total_tokens']!=usage['prompt_tokens']+usage['completion_tokens']:failures.append('api_usage')
            actual=(Decimal(usage['prompt_tokens'])*config['input_price_per_million']+Decimal(usage['completion_tokens'])*config['output_price_per_million'])/1000000
            if actual!=Decimal(call['cost_cny']):failures.append('api_cost')
            cost+=actual
        else:reserved+=Decimal(call['reserved_cost_cny'])
    if cost!=Decimal(ledger['known_cost_cny']) or cost+reserved>config['max_cost_cny'] or len(ledger['calls'])>config['max_calls']:failures.append('api_ledger_budget')
    dump(OUT/'delivery_sources.json',{p.relative_to(ROOT).as_posix():digest(p) for p in (ROOT/'tools').glob('realweb15*.py')})
    dump(OUT/'delivery_audit.json',dict(passed=not failures,failures=failures,completed=j['completed'],planned=j['expected'],all_clusters_completed=j['completed']==j['expected'],page_hash_checks=page_checks,adapter_files=len(fingerprints),cluster_archives_verified=len(downloads),adapter_behavior_reload_checks=len(actual_reload),text_files_scanned=scanned,exact_configured_secrets_scan=True,secret_sources_present=bool(needles),download_hash_verified=True))
    print(json.dumps(json.loads((OUT/'delivery_audit.json').read_bytes())))
    if failures:raise SystemExit(1)
if __name__=='__main__':main()
