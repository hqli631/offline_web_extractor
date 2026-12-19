"""Create an isolated route-distribution experiment; no GPU or API work."""
import hashlib
import json
from collections import Counter
from pathlib import Path
from copy import deepcopy

from tools import realweb10_protocol as protocol
from tools.realweb20_prepare import ROOT, OUT as OLD, read
from tools.realweb21_teacher import teach, clone
from tools.realweb5_common import digest

OUT = ROOT/'outputs/realweb_training.v21'


def write(p, x):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(x, ensure_ascii=False, indent=2), encoding='utf-8')


def main():
    OUT.mkdir(exist_ok=False)
    tasks = read(OLD/'tasks.json')
    prior = read(OLD/'config.json')
    sites, pages, checked = {}, {}, 0
    for t in tasks:
        assert sites.setdefault(t['site_id'],t['split']) == t['split'], 'site leakage'
        for p in t['pages']:
            assert pages.setdefault(p['sha256'],t['split']) == t['split'], 'page leakage'
            assert hashlib.sha256(Path(p['local_path']).read_bytes()).hexdigest() == p['sha256']
            checked += 1
    write(OUT/'tasks.json', tasks)
    write(OUT/'manifest.json', dict(fixed_development_clusters=23, checked_pages=checked,
          train_clusters=42, development_clusters=23, development_only=True))
    config = dict(method='v21 full legal-action executable-route soft distillation',
        base_opd_path=prior['base_opd_path'], base_adapter_hashes=prior['base_adapter_hashes'],
        seed=217, lr=5e-7, epochs=2, batch_size=4, max_updates=300,
        anchor_weight=.5, eval_every=50, gpu_seconds_cap=5400,
        training_seconds_cap=2400, api_calls=0, api_cost_cny=0,
        teacher='CPU continuation search using frozen per-page Qwen3.8-max silver; not LLM logits',
        route_quality_tolerance=.25, route_step_temperature=.7,
        minimum_states=80, minimum_clusters=20,
        safe_gate=dict(quality_drop=.25,coverage_drop=.01,no_severe_increase=True,no_extra_unsafe=True),
        emergency_gate=dict(quality_drop=1.,coverage_drop=.03,extra_unsafe=1),
        goal='quality protected, mean steps decrease >=10%; improvements not guaranteed',
        scoring='unchanged v8, same atomic actions; no forced-action counter changes',
        expected_baseline=prior['expected_baseline'])
    write(OUT/'config.json', config)
    w = protocol.configure(ROOT)
    train = {t['id']:t for t in tasks if t['split']=='train'}
    states = {}
    def add(e):
        if not e.done and len(w.menu(e.state)) > 1:
            key=digest([e.task['id'], e.state]); states.setdefault(key,clone(e))
    for t in train.values():
        add(w.Episode(t))
    episodes = [json.loads(x) for x in (OLD/'episodes.jsonl').read_text(encoding='utf-8').splitlines() if x]
    rejected=0
    for r in episodes:
        t=train.get(r['task_id'])
        if t is None: continue
        e=w.Episode(t)
        for step in r['trace']:
            if e.done or e.state != step['state'] or step['action'] not in w.menu(e.state):
                rejected+=1;break
            add(e);e.step(step['action'])
    rows={}; queue=list(states.values()); seen=set(); cursor=0
    while cursor < len(queue):
        e=queue[cursor];cursor+=1;ident=digest([e.task['id'],e.state])
        if ident in seen:continue
        seen.add(ident)
        row,plan=teach(w,e)
        if row is None:continue
        rows[ident]=row
        # Teach the complete selected route, including timely validation/publication.
        replay=clone(e)
        for step in plan.trace[len(e.trace):]:
            if len(w.menu(replay.state))>1:
                new=digest([replay.task['id'],replay.state])
                if new not in seen:queue.append(clone(replay))
            replay.step(step['action'])
        if len(rows)%20==0:
            print(json.dumps(dict(stage='route_teacher',states=len(rows),processed=cursor,queued=len(queue))),flush=True)
    ordered=sorted(rows.values(),key=lambda r:r['id'])
    for row in ordered:
        assert row['task_id'] in train
        assert row['options']==w.menu(row['state'])
        assert abs(sum(row['probabilities'])-1)<1e-8
        assert len(row['options'])==len(row['probabilities'])
        for prob, outcome in zip(row['probabilities'],row['outcomes']):
            assert prob>=0
            if prob: assert outcome and not outcome['unsafe'] and not outcome['invalid']
    with (OUT/'soft_targets.jsonl').open('x',encoding='utf-8') as f:
        for r in ordered:f.write(json.dumps(r,ensure_ascii=False)+'\n')
    audit=dict(states=len(ordered),clusters=len({r['task_id'] for r in ordered}),
        kinds=dict(Counter(r['kind'] for r in ordered)),publishable_states=sum(r['target_success'] for r in ordered),
        multi_positive_states=sum(sum(p>0 for p in r['probabilities'])>1 for r in ordered),
        historical_episode_prefix_mismatches=rejected,checked_pages=checked,
        no_site_or_hash_leakage=True,api_calls=0)
    assert audit['states']>=config['minimum_states'] and audit['clusters']>=config['minimum_clusters']
    write(OUT/'data_audit.json',audit)
    print(json.dumps(dict(stage='DATA_READY',**audit)),flush=True)


if __name__=='__main__':main()
