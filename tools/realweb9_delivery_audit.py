"""Offline delivery integrity and exact configured-secret scan; no values printed."""
import hashlib,json,os
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/'outputs/realweb_training.v9.run'
def read(p):return json.loads(p.read_bytes())
def digest(p):
    h=hashlib.sha256()
    with p.open('rb') as f:
        for chunk in iter(lambda:f.read(1024*1024),b''):h.update(chunk)
    return h.hexdigest()
def secrets():
    values=[]
    for n in ('QWEN_API_KEY','DASHSCOPE_API_KEY','CCSWITCH_API_KEY'):
        if os.getenv(n):values.append(os.environ[n])
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,'Environment') as k:
            for n in ('QWEN_API_KEY','DASHSCOPE_API_KEY','CCSWITCH_API_KEY'):
                try:values.append(winreg.QueryValueEx(k,n)[0])
                except FileNotFoundError:pass
    except ImportError:pass
    p=ROOT/'.env.stage5-ssh'
    if p.exists():
        for line in p.read_text(encoding='utf-8-sig').splitlines():
            if line.startswith('SSH_PASSWORD='):values.append(line.split('=',1)[1])
    return [v.encode() for v in set(values) if isinstance(v,str) and len(v)>=6]
def main():
    failures=[];frozen=read(OUT/'source_freeze.json');remote=read(OUT/'remote_source_hashes.json');source_checks=0
    # Training-time dependency snapshot is immutable. Later orchestration is
    # separately fingerprinted and never passed off as the training snapshot.
    orchestration={'tools/realweb9_remote.py','tools/realweb9_delivery.py','tools/realweb9_live.py','tools/realweb9_finalize.py'}
    amendment=OUT/'pre_grpo_source_amendment.json'
    if amendment.exists():
        for name,sha in read(amendment)['effective_hashes'].items():frozen[name]=sha
    for name,sha in frozen.items():
        if name not in orchestration and remote.get(name)!=sha:failures.append(dict(check='remote_training_source',path=name))
        if name in orchestration:continue
        source_checks+=1
        if digest(ROOT/name)!=sha:failures.append(dict(check='training_source',path=name))
    for name,sha in read(OUT/'input_hashes.json').items():
        if digest(OUT/name)!=sha:failures.append(dict(check='input',path=name))
        if digest(OUT/'downloaded/experiment9'/name)!=sha:failures.append(dict(check='remote_input',path=name))
    tasks=read(OUT/'tasks.json');sites={};pages={};html_checks=0
    for t in tasks:
        split=t['split']
        if t['site_id'] in sites and sites[t['site_id']]!=split:failures.append(dict(check='site_overlap',path=t['id']))
        sites[t['site_id']]=split
        for p in t['pages']:
            if p['sha256'] in pages and pages[p['sha256']]!=split:failures.append(dict(check='page_overlap',path=p['id']))
            pages[p['sha256']]=split
            if digest(Path(p['local_path']))!=p['sha256']:failures.append(dict(check='html',path=p['id']))
            html_checks+=1
    receipt=read(OUT/'download_receipt.json')
    if digest(OUT/'delivery9.tar.gz')!=receipt['sha256']:failures.append(dict(check='archive'))
    model_files=list((OUT/'downloaded/run9').rglob('*.safetensors'))
    if not model_files:failures.append(dict(check='missing_adapters'))
    fingerprints={p.relative_to(OUT).as_posix():digest(p) for p in model_files}
    (OUT/'model_hashes.json').write_text(json.dumps(fingerprints,indent=2),encoding='utf8')
    needles=secrets();scanned=0
    # All delivered text, including original requests/responses and source;
    # binary tensor/archive bytes are covered by hashes, not a text secret scan.
    for p in OUT.rglob('*'):
        if not p.is_file() or p.suffix.lower() in ('.gz','.safetensors','.pyc','.bin'):continue
        scanned+=1;raw=p.read_bytes()
        if any(v in raw for v in needles):failures.append(dict(check='secret',path=p.relative_to(OUT).as_posix()))
    changed_sources={p.relative_to(ROOT).as_posix():digest(p) for p in (ROOT/'tools').glob('realweb9*.py')}
    (OUT/'delivery_sources.json').write_text(json.dumps(changed_sources,indent=2),encoding='utf8')
    report=dict(passed=not failures,training_source_checks=source_checks,input_and_remote_hash_checks=True,html_checks=html_checks,
        archive_verified=receipt['verified'],model_files=len(model_files),text_files_scanned=scanned,
        secret_sources_present=bool(needles),failures=failures,
        scope='v9 delivery text and exact configured key/password values; not a claim of exhaustive credential detection')
    (OUT/'delivery_audit.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
    print(json.dumps(report,ensure_ascii=False))
    if failures:raise SystemExit(1)
if __name__=='__main__':main()
