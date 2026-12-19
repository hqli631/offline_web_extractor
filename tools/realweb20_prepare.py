"""Freeze a migration-verified v20 input copy without changing earlier runs."""
import json
from hashlib import sha256
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
PARENT = ROOT.parent
CORPUS = PARENT / "web_corpus_10k_v1"
SOURCE = ROOT / "outputs/realweb_training.v19"
OUT = ROOT / "outputs/realweb_training.v20.r12"


def read(path):
    return json.loads(Path(path).read_bytes())


def write_once(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with Path(path).open("x", encoding="utf-8") as stream:
        json.dump(value, stream, indent=2, ensure_ascii=True)


def prepare():
    if OUT.exists():
        raise FileExistsError(f"Refusing to overwrite {OUT}")
    tasks_path = SOURCE / "tasks.json"
    config_path = SOURCE / "config.json"
    episodes_path = SOURCE / "downloaded/run19/episodes.jsonl"
    for path in (tasks_path, config_path, episodes_path):
        if not path.is_file():
            raise FileNotFoundError(path)

    tasks = read(tasks_path)
    checked = []
    for task in tasks:
        for page in task["pages"]:
            source_path = page.get("source_path")
            if not source_path:
                raise ValueError(f"Missing source_path: {page['id']}")
            target = (CORPUS / Path(source_path)).resolve()
            if not target.is_relative_to(CORPUS.resolve()) or not target.is_file():
                raise ValueError(f"Invalid or missing migrated HTML: {page['id']}")
            actual = sha256(target.read_bytes()).hexdigest()
            if actual != page["sha256"]:
                raise ValueError(f"HTML hash mismatch: {page['id']}")
            page["local_path"] = str(target)
            checked.append(dict(page_id=page["id"], source_path=source_path,
                                sha256=actual, split=page["split"], task_id=task["cluster_id"]))

    train = [task for task in tasks if task["split"] == "train"]
    development = [task for task in tasks if task["split"] == "validation"]
    if len(train) != 42 or len(development) != 23:
        raise ValueError(f"Unexpected cluster split: train={len(train)}, validation={len(development)}")
    episodes = [line for line in episodes_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if not episodes:
        raise ValueError("No historical OPD episodes available")
    route_source = ROOT / "outputs/realweb_training.v20.r9/local_route_audit"
    route_data_path = route_source / "route_dataset.jsonl"
    route_audit_path = route_source / "route_data_audit.json"
    if not route_data_path.is_file() or not route_audit_path.is_file():
        raise FileNotFoundError("Completed v20 same-state route audit is required")
    route_audit = read(route_audit_path)
    route_rows = [line for line in route_data_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if (route_audit.get("status") != "ROUTE_DATA_READY"
            or len(route_rows) != route_audit.get("accepted_states")):
        raise ValueError("Route audit receipt does not match the frozen route rows")

    parent_config = read(config_path)
    config = dict(
        source_version="realweb_training.v19",
        base_opd_path=parent_config["opd_path"],
        base_adapter_hashes=parent_config["adapter_hashes"],
        roles=parent_config["roles"],
        train_clusters=[task["id"] for task in train],
        development_clusters=[task["id"] for task in development],
        development_role="reused development set; not independent test",
        route_quality_tolerance=0.25,
        max_route_candidates_per_state=8,
        minimum_supervision_states=40,
        minimum_train_clusters=8,
        minimums=dict(states=40, clusters=8, paired_states=20),
        expected_baseline=dict(score100=92.14133333517763, mean_steps=8.521739130434783),
        seed=207,
        learning_rate=5e-7,
        epochs=2,
        batch_size=2,
        max_updates=40,
        eval_every=5,
        imitation_weight=1.0,
        preference_weight=0.25,
        preference_margin=0.2,
        kl_weight=0.10,
        api_calls=0,
        gpu_seconds_cap=10800,
        source_files={
            "tasks.json": sha256(tasks_path.read_bytes()).hexdigest(),
            "config.json": sha256(config_path.read_bytes()).hexdigest(),
            "episodes.jsonl": sha256(episodes_path.read_bytes()).hexdigest(),
        },
        route_data_source=dict(
            run="realweb_training.v20.r9/local_route_audit",
            route_dataset_sha256=sha256(route_data_path.read_bytes()).hexdigest(),
            route_audit_sha256=sha256(route_audit_path.read_bytes()).hexdigest(),
            accepted_states=route_audit["accepted_states"],
            paired_states=route_audit["counts"]["paired_states"],
            accepted_clusters=route_audit["accepted_clusters"],
        ),
    )
    write_once(OUT / "tasks.json", tasks)
    write_once(OUT / "config.json", config)
    for source, name in ((route_data_path, "route_dataset.jsonl"),
                         (route_audit_path, "route_data_audit.json")):
        with (OUT / name).open("xb") as stream:
            stream.write(source.read_bytes())
    write_once(OUT / "page_manifest.json", dict(
        corpus_root=str(CORPUS), page_count=len(checked), pages=checked))
    with (OUT / "episodes.jsonl").open("xb") as stream:
        stream.write(("\n".join(episodes) + "\n").encode("utf-8"))
    frozen_paths = [OUT / name for name in ("tasks.json", "config.json", "page_manifest.json",
                                             "episodes.jsonl", "route_dataset.jsonl", "route_data_audit.json")]
    frozen_paths += [ROOT / "tools/realweb20_prepare.py", ROOT / "tools/realweb20_routes.py",
                     ROOT / "tools/realweb20_pilot.py", ROOT / "tools/realweb20_remote.py",
                     ROOT / "tools/realweb20_ssh.py", ROOT / "docs/OPD_RSI_V20_PLAN.md"]
    write_once(OUT / "freeze.json", dict(
        files={path.relative_to(ROOT).as_posix(): sha256(path.read_bytes()).hexdigest()
               for path in frozen_paths},
        source_tasks_sha256=sha256(tasks_path.read_bytes()).hexdigest(),
        source_config_sha256=sha256(config_path.read_bytes()).hexdigest(),
        source_episodes_sha256=sha256(episodes_path.read_bytes()).hexdigest(),
    ))
    print(json.dumps(dict(status="FROZEN_LOCAL_INPUTS", train_clusters=len(train),
                          development_clusters=len(development), pages=len(checked),
                          historical_episodes=len(episodes), api_calls=0,
                          output=str(OUT)), ensure_ascii=True))


if __name__ == "__main__":
    prepare()
