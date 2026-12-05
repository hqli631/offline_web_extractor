"""Fixed 32-page public corpus; fetching only, no model calls or extraction."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
from pathlib import Path
from urllib.request import Request, build_opener, ProxyHandler
from tools.stage3_rules import ROOT, save, sha

FAMILIES = {
 'python': ('https://docs.python.org/3/tutorial/', ['introduction.html','controlflow.html','datastructures.html','inputoutput.html','classes.html','stdlib.html','stdlib2.html','venv.html']),
 'postgres': ('https://www.postgresql.org/docs/current/', ['tutorial.html','tutorial-start.html','tutorial-createdb.html','tutorial-accessdb.html','tutorial-table.html','tutorial-populate.html','tutorial-select.html','tutorial-join.html']),
 'rust': ('https://doc.rust-lang.org/book/', ['ch01-01-installation.html','ch01-02-hello-world.html','ch01-03-hello-cargo.html','ch02-00-guessing-game-tutorial.html','ch03-01-variables-and-mutability.html','ch03-02-data-types.html','ch03-03-how-functions-work.html','ch03-05-control-flow.html']),
 'sqlite': ('https://www.sqlite.org/', ['lang_select.html','lang_insert.html','lang_update.html','lang_delete.html','datatype3.html','foreignkeys.html','limits.html','lang_expr.html'])
}
DIRECTORY=ROOT/'outputs/stage3_multi.v1'

def collect():
    if DIRECTORY.exists():raise ValueError('Corpus directory already exists')
    DIRECTORY.mkdir()
    existing={sha(p.read_bytes()) for folder in ('samples','outputs') for p in (ROOT/folder).rglob('*.html')}
    specs=[]
    for family,(base,names) in FAMILIES.items():
        for i,name in enumerate(names):
            specs.append(dict(id=family+'-'+str(i+1),manual_group=family,url=base+name,
                              planned_split='reference' if i<2 else 'development' if i<4 else 'holdout'))
    save(DIRECTORY/'collection_plan.json',dict(sources=specs,model_calls=0,created_at=datetime.now(timezone.utc).isoformat(),
        note='Role order fixed before fetch; group labels for reporting only, never clustering features or rule generation.'))
    def fetch(spec):
        try:
            opener=build_opener(ProxyHandler({}))
            with opener.open(Request(spec['url'],headers={'User-Agent':'Mozilla/5.0 OfflineExtractionProject/1.0'}),timeout=45) as response:
                raw=response.read(2000001)
                if response.status!=200 or len(raw)>2000000:raise ValueError('Incomplete response')
                row=dict(spec,sha256=sha(raw),bytes=len(raw),http_status=response.status,final_url=response.url,
                    fetched_at=datetime.now(timezone.utc).isoformat(),path=str((DIRECTORY/'html'/(spec['id']+'.html')).resolve()),
                    historical_hash_overlap=sha(raw) in existing)
            path=Path(row['path']);path.parent.mkdir(exist_ok=True);path.write_bytes(raw)
            return row
        except Exception as error:return dict(spec,error_type=type(error).__name__)
    with ThreadPoolExecutor(max_workers=4) as pool:rows=list(pool.map(fetch,specs))
    save(DIRECTORY/'sources.json',dict(pages=rows,model_calls=0))
    print(json.dumps(dict(pages=len(rows),fetched=sum('path' in r for r in rows),errors=[r['id'] for r in rows if 'path' not in r],historical_overlap=[r['id'] for r in rows if r.get('historical_hash_overlap')]),ensure_ascii=False))

if __name__=='__main__':collect()
