"""Fresh natural OPD sampling and gated, paired repair-only distillation."""
import gc
import random
import time
from collections import Counter
from copy import deepcopy
from hashlib import sha256
from pathlib import Path

from tools import realweb10_protocol as protocol, realweb7_grpo as memory
from tools.realweb4_env import rulekey
from tools.realweb5_common import digest
from tools.realweb12_repair_policy import branch_for
from tools.realweb12_runtime import RoutedPolicy, safe_metrics
from tools.realweb16_rsi import MIN_BENEFIT, MIN_CLUSTERS, MIN_ROWS, candidate_routes, read
from tools.realweb17_candidates import raw_page, write_once
from tools.realweb17_replay import label_task
from tools.realweb18_supervision import inspector, paired_labels, verify_pair

ROOT = Path(__file__).resolve().parents[1]
EXP, RUN = ROOT / 'experiment19', ROOT / 'run19'
V8 = protocol.prior


def qualifies(rows, statuses):
    common = [r for r in rows if r['A'] and r['B']]
    benefit = {tid for tid, status in statuses if status == 'verified_benefit'}
    adverse = [status for _, status in statuses if status != 'verified_benefit']
    counts = dict(states=len(common), clusters=len({r['task_id'] for r in common}),
                  verified_clusters=sorted(benefit), adverse=adverse)
    passed = len(common) >= MIN_ROWS and counts['clusters'] >= MIN_CLUSTERS and len(benefit) >= MIN_BENEFIT and not adverse
    return passed, counts


def environment(task, indices):
    # No verification/proposal/calibration data are attached to a live episode.
    episode_task = label_task(task, indices)
    for p in episode_task['pages']:
        raw_page(p)
    return episode_task


def sample(w, p, tasks, cfg, stop):
    groups, seen = {}, set()
    envs = {tid: environment(t, cfg['roles'][tid]) for tid, t in tasks.items()}
    p.deadline = stop
    episodes = 0
    for n in range(cfg['rounds']):
        order = sorted(tasks)
        random.Random(cfg['seed'] + n).shuffle(order)
        for tid in order:
            if time.monotonic() >= stop:
                return groups, episodes
            t = envs[tid]
            local = []
            try:
                epi = w.Episode(t)
                while not epi.done:
                    opts = w.menu(epi.state)
                    before = deepcopy(epi) if branch_for(epi.state, opts) == 'repair' else None
                    a, _ = p.pick(epi.state, sample=n > 0)
                    if before is not None:
                        local.append((before, a))
                    epi.step(a, 1)
            except TimeoutError:
                return groups, episodes
            w.emit(RUN / 'episodes.jsonl', dict(epi.result(), sampling_round=n, exploration=False))
            episodes += 1
            for visit, observed in local:
                ident = digest([tid, visit.state])
                if ident not in seen:
                    seen.add(ident)
                    groups.setdefault(tid, []).append((ident, visit, observed))
    return groups, episodes


def freeze_and_verify(w, tasks, groups, cfg):
    rows = []
    for tid, states in groups.items():
        t, roles = tasks[tid], cfg['roles'][tid]
        ins = inspector(t, set(roles['label']))
        active = cfg['active'].get(tid, [])
        quality_cache = {}
        for ident, visit, observed in states:
            routes = []
            for route in candidate_routes(w, visit):
                key = rulekey(route['rule'])
                if key not in quality_cache:
                    quality_cache[key] = V8.quality(t, route['rule'], roles['label'])
                quality = quality_cache[key]
                if quality['success']:
                    routes.append(dict(route, score=quality['score100'], severe=quality['severe_rate']))
            rows.append(dict(id=ident, task_id=tid, state=visit.state, observed=observed,
                             **paired_labels(routes, active, ins, roles['label'])))
    path = RUN / 'label_selection.json'
    write_once(path, rows)
    rows = read(path)
    inspectors, statuses = {}, []
    for row in rows:
        tid = row['task_id']
        if not row['A'] or not row['B'] or {digest(a) for a in row['A']['targets']} == {digest(a) for a in row['B']['targets']}:
            continue
        roles = cfg['roles'][tid]
        if tid not in inspectors:
            inspectors[tid] = inspector(tasks[tid], set(roles['verification']))
        status = verify_pair(roles, row, cfg['active'].get(tid, []), inspectors[tid])
        statuses.append((tid, status))
        w.emit(RUN / 'verification.jsonl', dict(task_id=tid, id=row['id'], status=status))
    passed, counts = qualifies(rows, statuses)
    write_once(RUN / 'gate.json', dict(passed=passed, **counts, repair_states=len(rows),
               verification=dict(Counter(s for _, s in statuses))))
    return [r for r in rows if r['A'] and r['B']] if passed else []


def evaluate(w, policy, tasks, name):
    rs = []
    for t in tasks:
        row, _ = w.rollout(t, policy)
        rs.append(row)
        w.emit(RUN / (name + '.jsonl'), row)
    return w.metrics(name, rs, len(tasks))


def train_pair(w, m, tok, p, rows, dev, cfg, stop):
    import torch

    def is_policy(name):
        return '.policy.' in name and 'lora_' in name

    def activate(adapter):
        m.set_adapter(adapter)
        for name, value in m.named_parameters():
            value.requires_grad_(adapter == 'policy' and is_policy(name))

    p.deadline = stop
    activate('reference')
    initial = {n: v.detach().cpu().clone() for n, v in m.named_parameters() if is_policy(n)}
    reference = {n: v.detach().cpu().clone() for n, v in m.named_parameters() if '.reference.' in n}
    baseline = evaluate(w, p, dev, 'original')
    if not initial or not reference:
        raise ValueError('Missing adapters')
    ordered = w.epoch_order(rows, cfg['seed'], 0)
    batches = [ordered[i:i + 4] for i in range(0, len(ordered), 4)][:cfg['updates']]
    metrics = {}
    for arm in ('A', 'B'):
        w.seed(cfg['seed'])
        activate('policy')
        with torch.no_grad():
            for n, v in m.named_parameters():
                if n in initial:
                    v.copy_(initial[n])
        params = [v for v in m.parameters() if v.requires_grad]
        opt = torch.optim.AdamW(params, lr=cfg['lr'])
        for step, batch in enumerate(batches, 1):
            opt.zero_grad(set_to_none=True)
            for i in batch:
                r = rows[i]
                state = r['state']
                opts = w.menu(state)
                targets = [j for j, a in enumerate(opts) if a in r[arm]['targets']]
                if not targets or branch_for(state, opts) != 'repair':
                    raise ValueError('Invalid training target')
                activate('reference')
                with torch.no_grad():
                    ref = p.distribution(state, opts).detach()
                activate('policy')
                lp = p.distribution(state, opts)
                kl = (lp.exp() * (lp - ref)).sum()
                loss = (-torch.logsumexp(lp[targets], 0) + cfg['kl'] * kl) / len(batch)
                if not torch.isfinite(loss):
                    raise ValueError('Nonfinite loss')
                loss.backward()
            norm = torch.nn.utils.clip_grad_norm_(params, 1, error_if_nonfinite=True)
            opt.step()
            w.emit(RUN / 'updates.jsonl', dict(arm=arm, step=step, grad_norm=float(norm), rows=[rows[i]['id'] for i in batch]))
        if any(not torch.equal(reference[n], v.detach().cpu()) for n, v in m.named_parameters() if n in reference):
            raise ValueError('Reference adapter changed')
        delta = sum(float((v.detach().cpu().float() - initial[n].float()).abs().sum())
                    for n, v in m.named_parameters() if n in initial)
        if not delta > 0:
            raise ValueError('No weight change')
        out = RUN / arm
        m.save_pretrained(out, selected_adapters=['policy'])
        routed = RoutedPolicy(m, tok)
        routed.deadline = stop
        stats = evaluate(w, routed, dev, arm)
        metrics[arm] = dict(stats, guarded=(safe_metrics(stats, baseline) and stats['fallback_rate'] <= baseline['fallback_rate']),
                            updates=len(batches), parameter_delta=delta)
        write_once(RUN / f'development_{arm}.json', metrics[arm])
        del opt, routed
        gc.collect()
        torch.cuda.empty_cache()
    return dict(original=baseline, **metrics)


def main():
    import torch
    started = time.monotonic()
    RUN.mkdir()
    cfg = read(EXP / 'config.json')
    for rel, expected in read(EXP / 'inputs.json').items():
        if sha256((ROOT / rel).read_bytes()).hexdigest() != expected:
            raise ValueError('Frozen input drift: ' + rel)
    if not (0 < cfg['updates'] <= 20 and 0 < cfg['sample_seconds'] < cfg['gpu_seconds'] <= 10800):
        raise ValueError('Invalid GPU or update budget')
    w = protocol.configure(ROOT)
    w.EXP = EXP
    memory.w = w
    w.seed(cfg['seed'])
    ts = w.tasks()
    tasks = {t['id']: t for t in ts if t['split'] == 'train'}
    dev = [t for t in ts if t['split'] == 'validation']
    for t in dev:
        for p in t['pages']:
            raw_page(p)
    base, tok, model = memory.load_policy(cfg['opd_path'])
    model.set_adapter('reference')
    policy = memory.MemoryPolicy(model, tok)
    with torch.no_grad():
        groups, episodes = sample(w, policy, tasks, cfg, started + cfg['sample_seconds'])
    rows = freeze_and_verify(w, tasks, groups, cfg)
    outcome = dict(status='DATA_GATE_NOT_PASSED', episodes=episodes, api_calls=0,
                   optimizer_updates=0, gate=read(RUN / 'gate.json'))
    if rows:
        outcome['development'] = train_pair(w, model, tok, policy, rows, dev, cfg, started + cfg['gpu_seconds'] - 40)
        outcome['optimizer_updates'] = sum(outcome['development'][a]['updates'] for a in ('A', 'B'))
        outcome['status'] = 'PAIRED_PILOT_ENDED'
    outcome['worker_seconds'] = time.monotonic() - started
    write_once(RUN / 'result.json', outcome)
    print(outcome, flush=True)


if __name__ == '__main__':
    main()
