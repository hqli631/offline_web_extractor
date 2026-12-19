"""Freeze, deploy, launch and collect OPD v20 on the already rented GPU host."""
import json
import shlex
import tarfile
from pathlib import Path, PurePosixPath

from tools.realweb20_prepare import OUT, ROOT, read
from tools.realweb4_env import dump
from tools.realweb9_delivery_audit import digest, secrets
from tools.realweb_remote import command
from tools.realweb20_ssh import connect


REMOTE = "/root/project3-realweb-v20"
PY = "/data/project3-stage5/venv/bin/python"
MODULES = """realweb4_core realweb4_env realweb4_score realweb4_worker
realweb5_common realweb5_worker realweb5_grpo realweb6_runtime realweb6_blocks
realweb7_grpo realweb8_protocol realweb10_protocol realweb11_plan
realweb12_repair_policy realweb12_runtime realweb20_routes realweb20_pilot""".split()


def prepare():
    if (OUT / "bundle.tar.gz").exists():
        raise FileExistsError("Refusing to overwrite frozen v20 bundle")
    freeze = read(OUT / "freeze.json")
    for rel, expected in freeze["files"].items():
        if digest(ROOT / rel) != expected:
            raise ValueError("Frozen input drift: " + rel)
    files = {f"tools/{name}.py": ROOT / "tools" / f"{name}.py" for name in MODULES}
    files.update({p.relative_to(ROOT).as_posix(): p for p in (ROOT / "src/webextractor").glob("*.py")})
    for name in ("tasks.json", "config.json", "episodes.jsonl", "route_dataset.jsonl",
                 "route_data_audit.json"):
        files[f"experiment20/{name}"] = OUT / name
    for p in files.values():
        if any(secret in p.read_bytes() for secret in secrets()):
            raise ValueError("Secret scan failed; bundle not created")
    write_once = OUT / "bundle_inputs.json"
    if write_once.exists():
        raise FileExistsError("Bundle manifest already exists")
    write_once.write_text(json.dumps({name: digest(path) for name, path in files.items()},
                                     indent=2, ensure_ascii=True), encoding="utf-8")
    files["experiment20/bundle_inputs.json"] = write_once
    with tarfile.open(OUT / "bundle.tar.gz", "x:gz") as archive:
        for name, path in files.items():
            archive.add(path, arcname=name)
    print(json.dumps(dict(status="BUNDLE_FROZEN", files=len(files),
                          bundle_sha256=digest(OUT / "bundle.tar.gz"),
                          bytes=(OUT / "bundle.tar.gz").stat().st_size), ensure_ascii=True))


def remote(client, script, timeout=60):
    result = command(client, script, timeout)
    if result["exit_code"]:
        raise RuntimeError(f"Remote operation failed ({result['exit_code']})")
    return result["stdout"].strip()


def preflight(client):
    config = read(OUT / "config.json")
    adapter = config["base_opd_path"]
    script = ("set -e; test ! -e " + REMOTE + "; "
              "echo ROOT_AVAILABLE_BYTES=$(df -PB1 / | awk 'NR==2{print $4}'); "
              "echo DATA_AVAILABLE_BYTES=$(df -PB1 /data | awk 'NR==2{print $4}'); "
              "echo GPU_NAME=$(nvidia-smi --query-gpu=name --format=csv,noheader | head -1); "
              "echo GPU_FREE_MIB=$(nvidia-smi --query-gpu=memory.free --format=csv,noheader,nounits | head -1); "
              "nvidia-smi --query-gpu=memory.total,utilization.gpu --format=csv,noheader; "
              "test -d /data/project3-realweb-v4/model; test -d /data/project3-realweb-v4/html; "
              "test -f " + adapter + "/adapter_config.json; test -f " + adapter + "/adapter_model.safetensors; "
              "sha256sum " + adapter + "/adapter_config.json " + adapter + "/adapter_model.safetensors")
    return remote(client, script)


def deploy():
    client = connect()
    try:
        status = preflight(client)
        fields = dict(line.split("=", 1) for line in status.splitlines() if "=" in line)
        if int(fields.get("ROOT_AVAILABLE_BYTES", "0")) < 1_500_000_000:
            raise ValueError("Insufficient /root space for the isolated run and adapter")
        if int(fields.get("DATA_AVAILABLE_BYTES", "0")) < 100_000_000:
            raise ValueError("Existing model/data mount is too close to full")
        if "3090" not in fields.get("GPU_NAME", "") or int(fields.get("GPU_FREE_MIB", "0")) < 20_000:
            raise ValueError("Expected RTX 3090 with at least 20 GiB free")
        expected = read(OUT / "config.json")["base_adapter_hashes"]
        for line in status.splitlines():
            fields = line.split()
            if len(fields) >= 2 and fields[1].endswith("adapter_config.json"):
                if fields[0] != expected["adapter_config.json"]:
                    raise ValueError("Base OPD config hash mismatch")
            if len(fields) >= 2 and fields[1].endswith("adapter_model.safetensors"):
                if fields[0] != expected["adapter_model.safetensors"]:
                    raise ValueError("Base OPD weights hash mismatch")
        remote(client, f"mkdir {REMOTE} && cd {REMOTE} && ln -s /data/project3-realweb-v4/model model && ln -s /data/project3-realweb-v4/html html")
        archive_path = OUT / "bundle.tar.gz"
        with client.open_sftp() as sftp:
            sftp.put(str(archive_path), REMOTE + "/bundle.tar.gz")
        received = remote(client, f"cd {REMOTE} && sha256sum bundle.tar.gz").split()[0]
        if received != digest(archive_path):
            raise ValueError("Bundle transfer checksum mismatch")
        remote(client, f"cd {REMOTE} && tar xzf bundle.tar.gz && {PY} -B -c 'import tools.realweb20_pilot'")
        (OUT / "remote_preflight.txt").write_text(status + "\n", encoding="utf-8")
        print("DEPLOYED_AND_IMPORTED")
    finally:
        client.close()


def launch():
    client = connect()
    try:
        config = read(OUT / "config.json")
        seconds = config["gpu_seconds_cap"]
        payload = (f"cd {REMOTE} && export HF_HUB_OFFLINE=1 TOKENIZERS_PARALLELISM=false "
                   "PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True && "
                   f"timeout --signal=TERM --kill-after=10 {seconds} {PY} -B -u -m tools.realweb20_pilot; "
                   "code=$?; printf '%s\\n' \"$code\" > exit_code")
        print(remote(client, f"cd {REMOTE} && test ! -e started && mkdir started && "
                             f"(nohup bash -c {shlex.quote(payload)} > training.log 2>&1 < /dev/null & echo $!)"))
    finally:
        client.close()


def status():
    client = connect()
    try:
        print(remote(client, f"cd {REMOTE} && if [ -f exit_code ]; then cat exit_code; else echo RUNNING; fi; "
                             "for f in route_dataset.jsonl loss.jsonl; do test ! -f run20/$f || wc -l run20/$f; done; "
                             "tail -n 5 training.log"))
    finally:
        client.close()


def collect():
    client = connect()
    try:
        expected = remote(client, f"cd {REMOTE} && test -f exit_code && "
                                   "tar czf delivery.tar.gz exit_code training.log run20 && sha256sum delivery.tar.gz", 180).split()[0]
        archive_path = OUT / "delivery.tar.gz"
        with client.open_sftp() as sftp, sftp.open(REMOTE + "/delivery.tar.gz", "rb") as source, archive_path.open("xb") as target:
            source.prefetch(max_concurrent_requests=16)
            for block in iter(lambda: source.read(1024 * 1024), b""):
                target.write(block)
        if digest(archive_path) != expected:
            raise ValueError("Delivery checksum mismatch")
        target_root = OUT / "downloaded"
        target_root.mkdir(exist_ok=True)
        with tarfile.open(archive_path, "r:gz") as archive:
            for member in archive.getmembers():
                if not PurePosixPath(member.name).parts or PurePosixPath(member.name).parts[0] not in ("run20", "exit_code", "training.log"):
                    raise ValueError("Unexpected delivery path")
                if member.issym() or member.islnk():
                    raise ValueError("Unsafe archive member")
                destination = (target_root / member.name).resolve()
                if not destination.is_relative_to(target_root.resolve()):
                    raise ValueError("Unsafe archive path")
            archive.extractall(target_root, filter="data")
        dump(OUT / "delivery_receipt.json", dict(sha256=expected, verified=True,
              bytes=archive_path.stat().st_size))
        generate_report()
        print("VERIFIED_DOWNLOAD")
    finally:
        client.close()


def generate_report():
    result_path = OUT / "downloaded/run20/result.json"
    if not result_path.is_file():
        raise FileNotFoundError(result_path)
    result = read(result_path)
    if result.get("status") != "TRAINING_ENDED":
        text = ("# OPD v20 训练报告\n\n"
                "本轮没有进入正式训练或训练未完成。详细原因见 `outputs/realweb_training.v20.r2/downloaded/run20/result.json`。\n")
    else:
        old, new = result.get("baseline", {}), result.get("improved_opd") or {}
        seconds = result.get("training", {}).get("gpu_seconds", 0)
        score_delta = new.get("score100", 0) - old.get("score100", 0)
        step_delta = new.get("mean_steps", 0) - old.get("mean_steps", 0)
        text = f"""# OPD v20：搜索效率改进结果

本轮把同一任务、同一搜索状态下实际跑通的多条 XPath 路线进行比较：先排除质量不合格、严重缺陷增加或错误发布的路线，再用质量相差不超过 0.25 分的更短路线训练 OPD。模型同时受到旧 OPD 的策略约束，防止只学会少走步骤、却损害提取质量。

| 指标 | 旧 OPD | 改进 OPD | 变化 |
|---|---:|---:|---:|
| 质量分 | {old.get('score100', 0):.2f} | {new.get('score100', 0):.2f} | {score_delta:+.2f} |
| 平均搜索步数 | {old.get('mean_steps', 0):.2f} | {new.get('mean_steps', 0):.2f} | {step_delta:+.2f} |
| 页面覆盖率 | {old.get('page_coverage', 0):.1%} | {new.get('page_coverage', 0):.1%} | {(new.get('page_coverage', 0)-old.get('page_coverage', 0)):+.1%} |
| 严重缺陷率 | {old.get('severe_rate', 0):.1%} | {new.get('severe_rate', 0):.1%} | {(new.get('severe_rate', 0)-old.get('severe_rate', 0)):+.1%} |
| 错误发布任务数 | {old.get('unsafe_publications', 0)} | {new.get('unsafe_publications', 0)} | {new.get('unsafe_publications', 0)-old.get('unsafe_publications', 0):+d} |
| 未发布/回退率 | {old.get('fallback_rate', 0):.1%} | {new.get('fallback_rate', 0):.1%} | {(new.get('fallback_rate', 0)-old.get('fallback_rate', 0)):+.1%} |

对照使用同一 23 个已反复使用的开发任务及其 527 页、相同工具和评分流程。它适合判断本轮新旧模型的相对变化，但不是独立测试。参考答案来自既有逐页 Teacher silver，不是人工金标；新增 API 调用 0 次。训练约 {seconds/60:.1f} 分钟，服务器租金金额未知。

**结论：** {'达到预先设定的替换门槛，可考虑采用改进 OPD。' if result.get('recommendation') else '没有同时达到质量护栏和至少 10% 步数下降门槛，保留旧 OPD。'}

路线数据、训练 loss、开发集逐任务轨迹、adapter、运行回执和交付哈希保存在 `outputs/realweb_training.v20.r2/downloaded/run20/`。
"""
    report_path = ROOT / "docs/OPD_RSI_V20_REPORT.md"
    report_path.write_text(text, encoding="utf-8")


if __name__ == "__main__":
    import sys
    mode = sys.argv[1]
    if mode == "prepare":
        prepare()
    elif mode == "preflight":
        client = connect()
        try:
            print(preflight(client))
        finally:
            client.close()
    elif mode == "deploy":
        deploy()
    elif mode == "launch":
        launch()
    elif mode == "status":
        status()
    elif mode == "collect":
        collect()
    elif mode == "report":
        generate_report()
    else:
        raise SystemExit("Choose prepare, preflight, deploy, launch, status, or collect")
