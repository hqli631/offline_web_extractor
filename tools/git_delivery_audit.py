"""Check staged publication bytes and configured secrets without revealing them."""
import subprocess,json,hashlib
from tools.realweb9_delivery_audit import secrets
def blob(path):return subprocess.check_output(['git','show',':'+path])
def main():
    paths=subprocess.check_output(['git','diff','--cached','--name-only','--diff-filter=ACMR','-z']).decode('utf8').split('\0')
    failures=[];needles=secrets()
    for p in filter(None,paths):
        content=blob(p)
        if any(v in content for v in needles):failures.append('configured_secret:'+p)
    m=json.loads(blob('results/latest/manifest.json'))
    for p,h in m['files'].items():
        if hashlib.sha256(blob('results/latest/'+p)).hexdigest()!=h:failures.append('staged_hash:'+p)
    print(json.dumps(dict(passed=not failures,staged_files=len(list(filter(None,paths))),result_hashes=len(m['files']),failures=failures)))
    if failures:raise SystemExit(1)
if __name__=='__main__':main()
