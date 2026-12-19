"""Offline diagnosis of historical OPD steps; no model or API calls."""
import json
import time
from collections import Counter
from pathlib import Path

from tools.realweb20_prepare import OUT, ROOT, read
from tools import realweb10_protocol as protocol

DEST = ROOT/'outputs/opd_step_diagnosis.v1'


def main():
    DEST.mkdir(exist_ok=False)
    w=protocol.configure(ROOT)
    episodes=[json.loads(line) for line in (OUT/'recovery_downloaded/run20/development-original.jsonl').read_text(encoding='utf-8').splitlines()]
    tasks={t['id']:t for t in read(OUT/'tasks.json') if t['split']=='validation'}
    counts,forced,trials=Counter(),Counter(),Counter()
    per_cluster=[]
    for episode in episodes:
        attempts=[]
        for step in episode['trace']:
            action=step['action']
            key=action['action']+(':'+action['params']['tool'] if action['action']=='run_rule' else '')
            counts[key]+=1
            if len(w.menu(step['state']))==1:
                forced[key]+=1
            if key=='run_rule:execute_reference':
                obs=step['tool_observation']
                obs=obs.get('attempted_reference_quality',obs)
                attempts.append(bool(obs.get('success')))
        trials[len(attempts)]+=1
        per_cluster.append(dict(cluster=episode['task_id'],steps=episode['search_steps'],attempts=len(attempts),first_reference_pass=attempts[0],published=episode['published'],success=episode['success']))
    summary=dict(clusters=len(episodes),steps=sum(counts.values()),mean_steps=sum(counts.values())/len(episodes),
                 actions=dict(counts),single_option_steps=dict(forced),attempt_distribution=dict(trials),
                 total_attempts=sum(row['attempts'] for row in per_cluster),
                 first_reference_pass_count=sum(row['first_reference_pass'] for row in per_cluster),
                 per_cluster=per_cluster,qualification='Repeated development set; CPU diagnostic only; no parameter updates or new model/API calls')
    (DEST/'steps.json').write_text(json.dumps(summary,indent=2),encoding='utf-8')
    audits=[]
    started=time.monotonic()
    for i,episode in enumerate(episodes):
        task=tasks[episode['task_id']]
        if episode['published']:
            continue
        candidates=[]
        for rule in task['candidates']:
            reference=w.quality(task,rule,task['reference_indices'])
            whole=w.quality(task,rule) if reference['success'] else None
            candidates.append(dict(rule=rule,reference_pass=reference['success'],reference_score=reference['score100'],
                                   full_score=whole['score100'] if whole else None,
                                   full_pass=whole['success'] if whole else None,
                                   full_coverage=whole['coverage_rate'] if whole else None))
        audit=dict(cluster=task['id'],candidate_count=len(candidates),
                   reference_pass_count=sum(row['reference_pass'] for row in candidates),
                   fully_publishable_count=sum(bool(row['full_pass']) for row in candidates),candidates=candidates)
        audits.append(audit)
        with (DEST/'candidate_audit.jsonl').open('a',encoding='utf-8') as stream:
            stream.write(json.dumps(audit)+'\n')
        print(json.dumps(dict(done=len(audits),cluster=task['id'],reference_pass=audit['reference_pass_count'],fully_publishable=audit['fully_publishable_count'],seconds=time.monotonic()-started)),flush=True)
    result=dict(failed_to_publish_clusters=len(audits),
                no_reference_passing_candidate=sum(row['reference_pass_count']==0 for row in audits),
                at_least_one_fully_publishable_candidate=sum(row['fully_publishable_count']>0 for row in audits),
                audits=audits,seconds=time.monotonic()-started)
    (DEST/'candidate_summary.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    print(json.dumps({k:v for k,v in result.items() if k!='audits'}),flush=True)


def routes():
    from tools import realweb11_plan as planner
    from tools.realweb4_env import action
    w=protocol.configure(ROOT)
    episodes=[json.loads(line) for line in (OUT/'recovery_downloaded/run20/development-original.jsonl').read_text(encoding='utf-8').splitlines()]
    tasks={t['id']:t for t in read(OUT/'tasks.json')}
    comparisons=[]
    for old in episodes:
        if not old['success'] or old['search_steps']<=5:
            continue
        task=tasks[old['task_id']]
        alternatives=[]
        for rule in task['candidates']:
            episode=w.Episode(task)
            first=action('revise_rule',rule=rule)
            if first not in w.menu(episode.state):
                continue
            episode.step(first)
            plan=planner.continuation(episode,old['rule'])
            if not plan:
                continue
            result=plan['result']
            q=result['quality'];base=old['quality']
            if (result['success'] and q['score100']>=base['score100']-.25
                    and q['coverage_rate']>=base['coverage_rate']-.01
                    and q['severe_rate']<=base['severe_rate']+1e-12):
                alternatives.append(dict(steps=result['search_steps'],quality=q['score100'],
                    coverage=q['coverage_rate'],rule=result['rule'],
                    actions=[first]+[r['targets'][0] for r in plan['rows']]))
        if alternatives:
            best=min(alternatives,key=lambda r:(r['steps'],-r['quality']))
            if best['steps']<old['search_steps']:
                comparisons.append(dict(cluster=task['id'],old_steps=old['search_steps'],old_quality=old['quality']['score100'],route=best))
    saved=sum(r['old_steps']-r['route']['steps'] for r in comparisons)
    n=len(episodes);original=sum(r['search_steps'] for r in episodes)
    result=dict(changed_clusters=comparisons,total_saved_steps=saved,
        hypothetical_mean_steps=(original-saved)/n,relative_reduction=saved/original,
        qualification='Post-hoc executable route diagnostic on reused development clusters. Not a trained model result; these development routes must not become training labels.')
    with (DEST/'short_route_replay.json').open('x',encoding='utf-8') as stream:
        json.dump(result,stream,indent=2)
    print(json.dumps(result),flush=True)


if __name__=='__main__':
    import sys
    routes() if '--routes' in sys.argv else main()
