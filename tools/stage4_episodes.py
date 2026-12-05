"""Freeze, execute, and compare bounded offline cluster-level role episodes."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.request import Request, build_opener, ProxyHandler

from tools.stage3_rules import ROOT, save, sha
from src.webextractor.cluster_episode import run_episode, semantic_trace, VERSION
from src.webextractor.rule_registry import digest

DIRECTORY=ROOT/'outputs/stage4_episodes.v1'
SOURCES=(
 ('cluster-01','pg-views','https://www.postgresql.org/docs/current/tutorial-views.html'),
 ('cluster-01','pg-transactions','https://www.postgresql.org/docs/current/tutorial-transactions.html'),
 ('cluster-02','py-interactive','https://docs.python.org/3/tutorial/interactive.html'),
 ('cluster-02','py-whatnow','https://docs.python.org/3/tutorial/whatnow.html'),
 ('cluster-03','rust-slices','https://doc.rust-lang.org/book/ch04-03-slices.html'),
 ('cluster-03','rust-structs','https://doc.rust-lang.org/book/ch05-01-defining-structs.html'),
 ('cluster-04','sqlite-vacuum','https://www.sqlite.org/lang_vacuum.html'),
 ('cluster-04','sqlite-replace','https://www.sqlite.org/lang_replace.html'))
CODE=('src/webextractor/cluster_episode.py','src/webextractor/cluster_release.py','src/webextractor/rule_registry.py',
      'src/webextractor/agent_rules.py','src/webextractor/extractor.py','src/webextractor/content_blocks.py','tools/stage4_episodes.py')


def prepare(directory):
    if directory.exists():raise ValueError('Use a new experiment directory')
    directory.mkdir(parents=True)
    prior=json.loads((ROOT/'outputs/stage3_multi.v1/release_plan.json').read_bytes())
    # No old consumed holdout is relabelled as independent. Only reference/dev reused.
    groups=[g for g in prior['groups'] if g['status']=='planned']
    save(directory/'source_plan.json',dict(sources=SOURCES,api_calls=0,created_at=datetime.now(timezone.utc).isoformat()))
    historical={sha(p.read_bytes()) for folder in ('samples','outputs') for p in (ROOT/folder).rglob('*.html')}
    def fetch(spec):
        cid,code,url=spec
        with build_opener(ProxyHandler({})).open(Request(url,headers={'User-Agent':'Mozilla/5.0 OfflineExtractionProject/1.0'}),timeout=45) as response:
            raw=response.read(2000001)
            if len(raw)>2000000 or response.status!=200:raise ValueError('Incomplete source')
            if sha(raw) in historical:raise ValueError('Holdout already exposed')
            metadata=dict(url=url,final_url=response.url,http_status=response.status,sha256=sha(raw),bytes=len(raw),
                          fetched_at=datetime.now(timezone.utc).isoformat())
        path=directory/'html'/(code+'.html');path.parent.mkdir(exist_ok=True);path.write_bytes(raw)
        return dict(cluster_id=cid,id=code,path=str(path.resolve()),sha256=sha(raw),metadata=metadata,role='holdout')
    with ThreadPoolExecutor(max_workers=4) as pool:held=list(pool.map(fetch,SOURCES))
    episodes=[]
    for group in groups:
        cid=group['cluster_id'];splits=dict(reference=group['splits']['reference'],development=group['splits']['development'],
                                           holdout=[p for p in held if p['cluster_id']==cid])
        for mode in ('single','roles','multi-repair'):
            episodes.append(dict(id=cid+'-'+mode,cluster_id=cid,splits=splits,mode=mode,kind='real_cluster_regression',initial_rule=None))
    # Controlled initial-rule defects on a real multi-page cluster, same seed across modes.
    base=next(g for g in groups if g['cluster_id']=='cluster-02')
    defects=dict(over_deletion=dict(version=1,container_xpath="//*[@role='main']",exclude_xpaths=['.//p','.//pre']),
                 empty=dict(version=1,container_xpath='//missing',exclude_xpaths=[]),
                 multiple=dict(version=1,container_xpath='//p',exclude_xpaths=[]),
                 cross_template=dict(version=1,container_xpath="//*[@id='docContent']",exclude_xpaths=[]))
    for name,rule in defects.items():
        for mode in ('single','roles','multi-repair'):
            episodes.append(dict(id='controlled-'+name+'-'+mode,cluster_id='control-'+name,
                splits=dict(reference=base['splits']['reference'],development=base['splits']['development'],
                            holdout=[p for p in held if p['cluster_id']=='cluster-02']),mode=mode,kind='controlled_initial_rule_error',initial_rule=rule))
    plan=dict(protocol=VERSION,episodes=episodes,max_steps=32,max_repairs=2,token_budget=0,
        api_calls=0,max_cost_cny=0,repair_scope='reference_only',holdout_scope='publish_validation_only_no_feedback_repair',
        exposed_source_note='Stage-three reference/dev reused for regression; eight newly fetched same-template holdouts, not independent sites.',
        code_sha256={p:sha((ROOT/p).read_bytes()) for p in CODE})
    save(directory/'plan.json',plan)
    for relative in CODE:
        target=directory/'code'/relative;target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes((ROOT/relative).read_bytes())
    print(json.dumps(dict(episodes=len(episodes),new_holdout_pages=len(held),api_calls=0)))


def execute(directory):
    if (directory/'consumed.lock').exists():raise ValueError('Experiment already consumed; choose a new directory')
    plan=json.loads((directory/'plan.json').read_bytes())
    if any(sha((ROOT/p).read_bytes())!=h for p,h in plan['code_sha256'].items()):raise ValueError('Frozen code changed')
    save(directory/'consumed.lock',dict(plan_sha256=digest(plan)))
    rows=[]
    for item in plan['episodes']:
        output=run_episode(item['cluster_id'],item['splits'],directory/'registries'/item['id'],
            mode=item['mode'],initial_rule=item['initial_rule'],max_steps=plan['max_steps'],
            max_repairs=plan['max_repairs'],token_budget=plan['token_budget'])
        output['experiment_kind']=item['kind']
        save(directory/'episodes'/(item['id']+'.json'),output)
        rows.append(dict(id=item['id'],kind=item['kind'],mode=item['mode'],decision=output['publish_decision'],
            steps=output['step_count'],repairs=output['repair_count'],role_calls=output['role_call_count'],
            elapsed_seconds=output['elapsed_seconds'],message_bytes=sum(c['message_bytes'] for c in output['role_calls']),
            tokens=output['tokens'],stop_reason=output.get('stop_reason'),error=output.get('error')))
        print(json.dumps(rows[-1]),flush=True)
    save(directory/'comparison.json',dict(rows=rows,api_calls=0,model_cost_cny=0,
        note='Offline role decomposition. Identical handlers in single and role modes; no claim of LLM/Multi-Agent superiority. Role calls are local, not model calls.'))


def replay(directory):
    plan=json.loads((directory/'plan.json').read_bytes());rows=[]
    if any(sha((ROOT/p).read_bytes())!=h for p,h in plan['code_sha256'].items()):raise ValueError('Replay requires frozen code')
    for item in plan['episodes']:
        original=json.loads((directory/'episodes'/(item['id']+'.json')).read_bytes())
        with TemporaryDirectory() as temporary:
            replayed=run_episode(item['cluster_id'],item['splits'],Path(temporary)/'registry',mode=item['mode'],initial_rule=item['initial_rule'],
                max_steps=plan['max_steps'],max_repairs=plan['max_repairs'],token_budget=plan['token_budget'])
        expected=dict(original);expected.pop('experiment_kind')
        match=semantic_trace(expected)==semantic_trace(replayed)
        rows.append(dict(id=item['id'],match=match,decision=replayed['publish_decision']))
        if not match:raise ValueError('Semantic replay drift: '+item['id'])
    save(directory/'replay.json',dict(rows=rows,all_match=True,api_calls=0))
    print(json.dumps(dict(replays=len(rows),match=True,api_calls=0)))


def regression(directory):
    """Preserve v1 failures; re-use exposed data explicitly as regression."""
    if directory.exists():raise ValueError('Choose a new directory')
    original=ROOT/'outputs/stage4_episodes.v1'
    plan=json.loads((original/'plan.json').read_bytes())
    plan.update(protocol=VERSION,exposed_source_note='All pages exposed in v1. Engineering regression only; no fresh holdout or independent quality claim.',
                parent_plan_sha256=sha((original/'plan.json').read_bytes()),
                code_sha256={p:sha((ROOT/p).read_bytes()) for p in CODE})
    save(directory/'plan.json',plan)
    for relative in CODE:
        target=directory/'code'/relative;target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes((ROOT/relative).read_bytes())
    print(json.dumps(dict(episodes=len(plan['episodes']),new_fetches=0,api_calls=0)))


def main():
    p=argparse.ArgumentParser();p.add_argument('action',choices=('prepare','regression','run','replay'));p.add_argument('--directory',default=str(DIRECTORY))
    a=p.parse_args();{'prepare':prepare,'regression':regression,'run':execute,'replay':replay}[a.action](Path(a.directory))


if __name__=='__main__':main()
