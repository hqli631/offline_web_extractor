"""Quality-first same-state route distillation for shared OPD."""
import gc
import hashlib
import json
import random
import time
from collections import Counter, defaultdict
from copy import deepcopy
from pathlib import Path

from tools import realweb10_protocol as protocol
from tools import realweb11_plan as planner
from tools import realweb7_grpo as memory
from tools.realweb12_runtime import safe_metrics
from tools.realweb20_routes import choose_short_route, is_eligible_pair, is_safe_route, route_record
from tools.realweb4_env import rulekey
from tools.realweb5_common import digest, menu


ROOT = Path(__file__).resolve().parents[1]
EXP = ROOT / "experiment20"
OUT = ROOT / "outputs/realweb_training.v20.r12"
RUN = ROOT / "run20"
QUALITY_TOLERANCE = 0.25
MAX_REPAIRS_PER_CLUSTER = 4


def read(path):
    return json.loads(Path(path).read_bytes())


def write(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=True, indent=2), encoding="utf-8")


def verify_page_files(tasks):
    count = 0
    for task in tasks:
        for page in task["pages"]:
            path = Path(page["local_path"])
            if not path.is_file():
                raise FileNotFoundError(f"Missing HTML: {page['id']}")
            if hashlib.sha256(path.read_bytes()).hexdigest() != page["sha256"]:
                raise ValueError(f"HTML hash mismatch: {page['id']}")
            count += 1
    return count


def emit(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(value, ensure_ascii=True) + "\n")
        stream.flush()


def collect_states(w, tasks, episodes):
    by_id = {task["id"]: task for task in tasks if task["split"] == "train"}
    collected = defaultdict(dict)
    initial_states = {}
    for task in by_id.values():
        episode = w.Episode(task)
        state = deepcopy(episode.state)
        initial_states[task["id"]] = state
        collected[task["id"]][digest([task["id"], state])] = dict(
            id=digest([task["id"], state]), task_id=task["id"], site_id=task["site_id"],
            kind="initial_selection", state=state, observed_steps=None, observed_routes=[])

    quality_cache = {}
    for episode_index, logged in enumerate(episodes):
        task = by_id.get(logged.get("task_id"))
        if task is None:
            continue
        trace = logged.get("trace", [])
        if not trace or trace[0].get("state") != initial_states[task["id"]]:
            emit(RUN / "quarantined_episodes.jsonl", dict(
                index=episode_index, task_id=task["id"], reason="initial_state_mismatch"))
            continue
        valid, discovered = True, []
        for item_index, item in enumerate(trace):
            state = item.get("state")
            if not isinstance(state, dict):
                valid = False
                break
            options = w.menu(state)
            if item.get("action") not in options:
                valid = False
                break
            if (state.get("rule") is not None and state.get("feedback")
                    and not state["feedback"].get("passed") and state.get("validation") is None
                    and len(options) > 1):
                ident = digest([task["id"], state])
                discovered.append(dict(
                    id=ident, task_id=task["id"], site_id=task["site_id"],
                    kind="repair", state=state, observed_steps=None,
                    observed_routes=[], source_episode=episode_index))
        if not valid:
            emit(RUN / "quarantined_episodes.jsonl", dict(
                index=episode_index, task_id=task["id"], reason="illegal_logged_action"))
        else:
            for item_index, item in enumerate(trace):
                state = item["state"]
                ident = digest([task["id"], state])
                if not logged.get("rule"):
                    continue
                rule_id = rulekey(logged["rule"])
                cache_key = task["id"], rule_id
                if cache_key not in quality_cache:
                    quality_cache[cache_key] = w.quality(task, logged["rule"])
                quality = quality_cache[cache_key]
                suffix = trace[item_index:]
                route = dict(
                    rows=[dict(state=entry["state"], targets=[entry["action"]]) for entry in suffix],
                    steps=len(suffix), score=float(quality["score100"]),
                    severe=float(quality.get("severe_rate", 0.0)),
                    coverage=float(quality.get("coverage_rate", quality.get("robustness", 0.0))),
                    success=bool(logged.get("published") and quality.get("success")),
                    unsafe_publications=int(bool(logged.get("published") and not quality.get("success"))),
                    source="historical OPD action suffix; final rule rechecked on full training cluster")
                if route["success"]:
                    row = collected[task["id"]].get(ident)
                    if row is None:
                        row = next((candidate for candidate in discovered if candidate["id"] == ident), None)
                    if row is not None:
                        row["observed_routes"].append(route)
            for row in discovered:
                existing = collected[task["id"]].setdefault(row["id"], row)
                if existing is not row:
                    existing["observed_routes"].extend(row["observed_routes"])

    selected = []
    for task_id in sorted(collected):
        rows = list(collected[task_id].values())
        starts = [row for row in rows if row["kind"] == "initial_selection"]
        repairs = sorted((row for row in rows if row["kind"] == "repair"), key=lambda row: row["id"])
        selected.extend(starts[:1] + repairs[:MAX_REPAIRS_PER_CLUSTER])
    return selected


def route_options(w, task, state_row):
    episode = w.Episode(task)
    episode.state = deepcopy(state_row["state"])
    candidates = list(task["candidates"])
    current = episode.state.get("rule")
    if current and all(rulekey(current) != rulekey(rule) for rule in candidates):
        candidates.append(current)
    candidates = sorted({rulekey(rule): rule for rule in candidates}.values(), key=rulekey)
    candidates = candidates[:8]
    routes = []
    for candidate in candidates:
        plan = planner.continuation(episode, candidate)
        if plan is None:
            continue
        routes.append(dict(rule=deepcopy(candidate), **route_record(plan)))
    return routes


def build_supervision(w, tasks, episodes, config):
    train = {task["id"]: task for task in tasks if task["split"] == "train"}
    states = collect_states(w, tasks, episodes)
    records, route_counts = [], Counter()
    for state_row in states:
        task = train[state_row["task_id"]]
        routes = route_options(w, task, state_row)
        chosen = choose_short_route(routes, QUALITY_TOLERANCE)
        if chosen is None:
            route_counts["no_safe_route"] += 1
            emit(RUN / "route_exclusions.jsonl", dict(
                state_id=state_row["id"], task_id=task["id"], reason="no_safe_qualified_route",
                route_summaries=[{k: route.get(k) for k in ("steps", "score", "severe", "coverage", "success")}
                                 for route in routes]))
            continue
        longer = [route for route in routes + state_row.get("observed_routes", [])
                  if is_eligible_pair(chosen, route, QUALITY_TOLERANCE)]
        longer.sort(key=lambda route: (-route["steps"], -route["score"]))
        pair = longer[0] if longer else None
        record = dict(
            **state_row,
            selected_route=chosen,
            comparison_route=pair,
            all_route_summaries=[{k: route.get(k) for k in ("steps", "score", "severe", "coverage", "success")}
                                 for route in routes],
            observed_route_count=len(state_row.get("observed_routes", [])),
            label_source="existing per-page Teacher silver; executable full-cluster route check",
        )
        records.append(record)
        route_counts["accepted_states"] += 1
        route_counts["paired_states"] += bool(pair)
        route_counts["initial_states"] += state_row["kind"] == "initial_selection"
        route_counts["repair_states"] += state_row["kind"] == "repair"
        route_counts["strictly_shorter_than_comparison"] += bool(pair and chosen["steps"] < pair["steps"])
        emit(RUN / "route_dataset.jsonl", record)

    clusters = {row["task_id"] for row in records}
    minimums = config["minimums"]
    passed = (len(records) >= minimums["states"] and len(clusters) >= minimums["clusters"]
              and route_counts["paired_states"] >= minimums["paired_states"])
    result = dict(status="ROUTE_DATA_READY" if passed else "ROUTE_DATA_GATE_FAILED",
                  total_states=len(states), accepted_states=len(records),
                  accepted_clusters=len(clusters), counts=dict(route_counts),
                  minimums=minimums, api_calls=0)
    write(RUN / "route_data_audit.json", result)
    result["records"] = records
    return result


def load_frozen_supervision(w, tasks, config):
    audit = read(EXP / "route_data_audit.json")
    records = [json.loads(line) for line in (EXP / "route_dataset.jsonl").read_text(encoding="utf-8").splitlines()
               if line.strip()]
    if (audit.get("status") != "ROUTE_DATA_READY"
            or len(records) != audit.get("accepted_states")
            or len(records) < config["minimums"]["states"]):
        raise ValueError("Frozen route dataset fails its receipt")
    train_ids = {task["id"] for task in tasks if task["split"] == "train"}
    actual_clusters = {record["task_id"] for record in records}
    actual_pairs = sum(record.get("comparison_route") is not None for record in records)
    if (len(actual_clusters) != audit.get("accepted_clusters")
            or len(actual_clusters) < config["minimums"]["clusters"]
            or actual_pairs != audit.get("counts", {}).get("paired_states")
            or actual_pairs < config["minimums"]["paired_states"]):
        raise ValueError("Frozen route counts do not match their receipt or minimum gates")
    for record in records:
        if record["task_id"] not in train_ids:
            raise ValueError("Route supervision contains a nontraining cluster")
        selected = record["selected_route"]
        if not selected.get("rows") or not is_safe_route(selected):
            raise ValueError("Selected route is not a safe completed route")
        if selected["rows"][0]["state"] != record["state"]:
            raise ValueError("Selected route does not start at its labeled state")
        for route in (selected, record.get("comparison_route")):
            if route is None:
                continue
            for step in route["rows"]:
                options = w.menu(step["state"])
                if not options or any(action not in options for action in step["targets"]):
                    raise ValueError("Frozen route contains an illegal action")
        comparison = record.get("comparison_route")
        if comparison and (comparison["rows"][0]["state"] != record["state"]
                           or not is_eligible_pair(selected, comparison, QUALITY_TOLERANCE)):
            raise ValueError("Frozen long/short route pair is invalid")
    return dict(audit, records=records)


def route_log_probability(policy, route_rows, temperature=1.0):
    import torch
    values = []
    for row in route_rows:
        options = menu(row["state"])
        targets = [i for i, action in enumerate(options) if action in row["targets"]]
        if not targets:
            raise ValueError("Route contains an action outside the current menu")
        logps = policy.distribution(row["state"], options, temperature)
        values.append(torch.logsumexp(logps[targets], dim=0))
    if not values:
        raise ValueError("Empty route")
    return torch.stack(values).sum(), values


class FixedAdapterPolicy(memory.MemoryPolicy):
    def __init__(self, model, tokenizer, adapter):
        super().__init__(model, tokenizer)
        self.adapter = adapter

    def distribution(self, state, options, temperature=1.0):
        self.model.set_adapter(self.adapter)
        return super().distribution(state, options, temperature)


def train_route_policy(w, model, tokenizer, dataset, dev, config, baseline, deadline):
    import torch

    policy = memory.MemoryPolicy(model, tokenizer)
    policy.deadline = deadline - 240
    routed = FixedAdapterPolicy(model, tokenizer, "policy")
    routed.deadline = deadline - 180
    model.set_adapter("policy")
    trainable = [p for p in model.parameters() if p.requires_grad]
    initial = {name: value.detach().cpu().clone() for name, value in model.named_parameters()
               if ".policy." in name and "lora_" in name}
    reference = {name: value.detach().cpu().clone() for name, value in model.named_parameters()
                 if ".reference." in name}
    if not initial or not reference:
        raise ValueError("Missing policy/reference adapter")
    optimizer = torch.optim.AdamW(trainable, lr=config["learning_rate"])
    ordered = list(range(len(dataset["records"])))
    random.Random(config["seed"]).shuffle(ordered)
    updates = min(config["max_updates"], (len(ordered) + config["batch_size"] - 1) // config["batch_size"]
                  * config["epochs"])
    best, best_path, checks, step = None, None, [], 0
    stop = "max_updates"
    cursor = 0
    while step < updates and cursor < len(ordered) * config["epochs"]:
        if time.monotonic() > deadline - 300:
            stop = "time_limit"
            break
        batch_ids = ordered[cursor % len(ordered):min(len(ordered), cursor % len(ordered) + config["batch_size"])]
        if not batch_ids:
            cursor += 1
            continue
        cursor += len(batch_ids)
        batch = [dataset["records"][i] for i in batch_ids]
        optimizer.zero_grad(set_to_none=True)
        losses, route_deltas, kls = [], [], []
        for record in batch:
            chosen = record["selected_route"]["rows"]
            model.set_adapter("reference")
            with torch.no_grad():
                ref_distributions = [policy.distribution(row["state"], w.menu(row["state"])).detach()
                                     for row in chosen]
            model.set_adapter("policy")
            chosen_score, chosen_logps = route_log_probability(policy, chosen)
            imitation = -torch.stack(chosen_logps).mean()
            kl_values = []
            for row, ref in zip(chosen, ref_distributions):
                lp = policy.distribution(row["state"], w.menu(row["state"]))
                kl_values.append((lp.exp() * (lp - ref)).sum())
            kl = torch.stack(kl_values).mean()
            preference = chosen_score.new_zeros(())
            comparison = record.get("comparison_route")
            if comparison:
                long_score, _ = route_log_probability(policy, comparison["rows"])
                if chosen[0]["state"] != comparison["rows"][0]["state"]:
                    raise ValueError("Preference pair does not share the same starting state")
                preference = torch.nn.functional.softplus(
                    config["preference_margin"] - (chosen_score - long_score))
                route_deltas.append(float((chosen_score - long_score).detach()))
            loss = (config["imitation_weight"] * imitation
                    + config["preference_weight"] * preference
                    + config["kl_weight"] * kl) / len(batch)
            if not torch.isfinite(loss):
                raise ValueError("Nonfinite route loss")
            loss.backward()
            losses.append(float(loss.detach()))
            kls.append(float(kl.detach()))
        grad_norm = float(torch.nn.utils.clip_grad_norm_(trainable, 1.0, error_if_nonfinite=True))
        optimizer.step()
        step += 1
        emit(RUN / "loss.jsonl", dict(step=step, loss=sum(losses), grad_norm=grad_norm,
                 mean_kl=sum(kls) / max(1, len(kls)),
                 mean_short_long_logprob_gap=(sum(route_deltas) / len(route_deltas) if route_deltas else None),
                 records=[row["id"] for row in batch]))
        if step % config["eval_every"] == 0 or step == updates:
            stats = w.evaluate(dev, routed, "OPD v20 step " + str(step), RUN / f"development-step-{step}.jsonl")
            stats.update(step=step, safe=safe_metrics(stats, baseline))
            checks.append(stats)
            write(RUN / "checks.json", checks)
            if not stats["safe"]:
                stop = "quality_guard"
                break
            if best is None or (stats["mean_steps"], -stats["score100"]) < (best["mean_steps"], -best["score100"]):
                best = deepcopy(stats)
                checkpoint = RUN / "best"
                if checkpoint.exists():
                    import shutil
                    shutil.rmtree(checkpoint)
                model.save_pretrained(checkpoint, selected_adapters=["policy"])
                best_path = str(checkpoint)
                best["path"] = best_path
            if step % 5 == 0:
                print(json.dumps(dict(stage="development", metrics=stats), ensure_ascii=True), flush=True)

    delta = sum(float((value.detach().cpu().float() - initial[name].float()).abs().sum())
                for name, value in model.named_parameters() if name in initial)
    reference_delta = sum(float((value.detach().cpu().float() - reference[name].float()).abs().sum())
                          for name, value in model.named_parameters() if name in reference)
    if reference_delta:
        raise ValueError("Reference adapter changed")
    receipt = dict(stop=stop, optimizer_updates=step, parameter_delta=delta,
                   reference_parameter_delta=reference_delta, checks=checks, best=best,
                   best_path=best_path,
                   peak_memory_bytes=torch.cuda.max_memory_allocated(),
                   model_input_tokens=policy.inputs, model_forward_calls=policy.calls,
                   api_calls=0, gpu_seconds=time.monotonic() - GPU_STARTED)
    write(RUN / "training_receipt.json", receipt)
    return receipt


def main():
    global STARTED, GPU_STARTED, RUN, EXP
    STARTED = time.monotonic()
    route_only = "--routes-only" in __import__("sys").argv[1:]
    if route_only:
        EXP = OUT
        RUN = OUT / "local_route_audit"
    config = read(EXP / "config.json")
    w = protocol.configure(ROOT)
    w.EXP, w.RUN = EXP, RUN
    memory.w = w
    if not route_only:
        w.seed(config["seed"])
    tasks = read(EXP / "tasks.json")
    for task in tasks:
        for page in task["pages"]:
            path = Path(page["local_path"])
            if not path.is_file():
                page["local_path"] = str(ROOT / "html" / page["source_path"].rsplit("/", 1)[-1])
    train = [task for task in tasks if task["split"] == "train"]
    dev = [task for task in tasks if task["split"] == "validation"]
    verified_pages = verify_page_files(tasks)
    episodes = [json.loads(line) for line in (EXP / "episodes.jsonl").read_text(encoding="utf-8").splitlines() if line]
    if RUN.exists():
        raise FileExistsError(f"Refusing to overwrite prior run: {RUN}")
    RUN.mkdir(parents=True)
    if route_only:
        data = build_supervision(w, tasks, episodes, config)
        print(json.dumps({k: v for k, v in data.items() if k != "records"}, ensure_ascii=True), flush=True)
        return
    data = load_frozen_supervision(w, tasks, config)
    if data["status"] != "ROUTE_DATA_READY":
        write(RUN / "result.json", dict(status=data["status"],
                    data={k: v for k, v in data.items() if k != "records"},
                    api_calls=0, training_started=False))
        return

    import torch
    GPU_STARTED = time.monotonic()
    gpu_deadline = GPU_STARTED + config["gpu_seconds_cap"]
    base, tokenizer, model = memory.load_policy(config["base_opd_path"])
    model.set_adapter("reference")
    original = FixedAdapterPolicy(model, tokenizer, "reference")
    original.deadline = gpu_deadline - 300
    baseline = w.evaluate(dev, original, "OPD original", RUN / "development-original.jsonl")
    write(RUN / "baseline.json", baseline)
    if abs(baseline["score100"] - config["expected_baseline"]["score100"]) > 0.02:
        raise ValueError("Original OPD baseline did not reproduce within tolerance")

    receipt = train_route_policy(w, model, tokenizer, data, dev, config,
                                 baseline, gpu_deadline - 300)
    selected = receipt.get("best")
    final = None
    if selected and selected.get("path"):
        del original, model, base
        gc.collect()
        torch.cuda.empty_cache()
        from peft import PeftModel
        base, tokenizer = w.load()
        model = PeftModel.from_pretrained(base, selected["path"])
        model.eval()
        policy = FixedAdapterPolicy(model, tokenizer, "default")
        policy.deadline = gpu_deadline - 10
        final = w.evaluate(dev, policy, "OPD v20 selected reloaded", RUN / "development-selected.jsonl")
        final["safe"] = safe_metrics(final, baseline)
        if (abs(final["score100"] - selected["score100"]) > 1e-6
                or abs(final["mean_steps"] - selected["mean_steps"]) > 1e-12):
            raise ValueError("Reloaded adapter metrics do not match the selected checkpoint")
    result = dict(status="TRAINING_ENDED", baseline=baseline, improved_opd=final,
                  training=receipt, recommendation=bool(final and final["safe"]
                      and final["mean_steps"] <= baseline["mean_steps"] * 0.90),
                  development_only=True, verified_page_count=verified_pages,
                  api_calls=0, total_seconds=time.monotonic() - STARTED,
                  gpu_seconds=time.monotonic() - GPU_STARTED)
    write(RUN / "result.json", result)
    print(json.dumps(result, ensure_ascii=True), flush=True)


if __name__ == "__main__":
    main()
