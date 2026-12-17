"""Validate isolated snapshot, or explicitly run frozen GRPO reproduction on GPU."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import sys
import time

sys.dont_write_bytecode = True
os.environ['PYTHONDONTWRITEBYTECODE'] = '1'
os.environ['HF_HUB_OFFLINE'] = '1'
os.environ['TRANSFORMERS_OFFLINE'] = '1'


def validate(prep):
    snapshot = prep / 'snapshot'
    hashes = json.loads((prep / 'snapshot_hashes.json').read_bytes())
    for name, expected in hashes.items():
        path = snapshot / name
        if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
            raise ValueError('Snapshot integrity failure: ' + name)
    sys.path.insert(0, str(snapshot / 'code'))
    from tools import realweb10_protocol as protocol
    from tools import realweb5_common as common
    from tools import realweb8_protocol as scoring
    worker = protocol.configure(snapshot)
    tasks = json.loads((snapshot / 'data/development.json').read_bytes())
    for task in tasks:
        if 'quality8' in task:
            raise ValueError('Baseline must bypass all historical quality caches')
        for page in task['pages']:
            source = (snapshot / page['local_path']).resolve()
            if not source.is_relative_to(snapshot.resolve()):
                raise ValueError('HTML path escapes snapshot')
            page['local_path'] = str(source)
        episode = worker.Episode(task)
        before = json.dumps(episode.state, ensure_ascii=False, sort_keys=True)
        opts = common.menu(episode.state, seed=17)
        if not opts or any(a['action'] not in {'revise_rule','stop_and_publish'} for a in opts):
            raise ValueError('Unexpected initial menu')
        if before != json.dumps(episode.state, ensure_ascii=False, sort_keys=True):
            raise ValueError('Menu creation changed the Actor state')
    return worker, common, scoring, tasks


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--prep', type=Path, required=True)
    parser.add_argument('--validate-only', action='store_true')
    parser.add_argument('--run-gpu-reproduction', action='store_true')
    parser.add_argument('--base-model', type=Path)
    parser.add_argument('--output', type=Path)
    parser.add_argument('--seconds', type=int, default=1800)
    args = parser.parse_args()
    if args.validate_only == args.run_gpu_reproduction:
        raise SystemExit('Select exactly one explicit mode')
    prep = args.prep.resolve()
    w, common, scoring, tasks = validate(prep)
    if args.validate_only:
        print(json.dumps({'status':'CPU_CONTRACT_VALIDATED','tasks':len(tasks),
                          'pages':sum(len(t['pages']) for t in tasks),'model_loads':0,
                          'GPU_reproduction':'NOT_RUN','score_recomputation':'NOT_RUN'}))
        return
    if args.base_model is None or args.output is None:
        raise SystemExit('GPU mode requires existing base model and new output directory')
    if not 1 <= args.seconds <= 1800:
        raise SystemExit('Reproduction stage cap must be 1..1800 seconds')
    output = args.output.resolve()
    if output.exists() or not output.is_relative_to(prep.parent) or output.is_relative_to(prep / 'snapshot'):
        raise SystemExit('Require a new output outside the frozen snapshot')
    base_path = args.base_model.resolve()
    cfg = json.loads((base_path / 'config.json').read_bytes())
    # Avoid the older small model that also exists on the same GPU host.
    if cfg.get('model_type') != 'qwen3' or cfg.get('hidden_size') != 4096 or cfg.get('num_hidden_layers') != 36:
        raise SystemExit('Unexpected base architecture; require pinned Qwen3-8B')
    inventory=json.loads((prep.parent/'remote_pinned_model.json').read_bytes())
    pins=inventory['assets']['/data/project3-realweb-v9/model']
    for name,expected_hash in {**pins['weight_hashes'],**pins['hashes']}.items():
        path=base_path/name
        h=hashlib.sha256()
        with path.open('rb') as stream:
            for block in iter(lambda:stream.read(1048576),b''):
                h.update(block)
        if h.hexdigest()!=expected_hash:
            raise SystemExit('Base model pin mismatch; do not train')
    import torch
    from transformers import AutoTokenizer, AutoModelForCausalLM, BitsAndBytesConfig
    from peft import PeftModel, prepare_model_for_kbit_training
    start = time.monotonic()
    output.mkdir(parents=True)
    tokenizer = AutoTokenizer.from_pretrained(str(base_path), local_files_only=True)
    tokenizer.pad_token = tokenizer.eos_token
    quant = BitsAndBytesConfig(load_in_4bit=True,bnb_4bit_quant_type='nf4',bnb_4bit_compute_dtype=torch.bfloat16,bnb_4bit_use_double_quant=True)
    model = AutoModelForCausalLM.from_pretrained(str(base_path),local_files_only=True,
                quantization_config=quant,device_map={'':0},torch_dtype=torch.bfloat16,attn_implementation='sdpa')
    model = prepare_model_for_kbit_training(model,use_gradient_checkpointing=True)
    model = PeftModel.from_pretrained(model,str(prep/'snapshot/checkpoint'),is_trainable=False,local_files_only=True)
    model.eval(); w.seed(17)
    policy = w.Policy(model,tokenizer); policy.deadline = start + args.seconds
    expected = {r['cluster_id']:r for r in map(json.loads,(prep/'snapshot/expected/grpo.jsonl').read_text(encoding='utf8').splitlines())}
    results=[]; mismatches=[]
    with (output/'episodes.jsonl').open('x',encoding='utf8') as stream:
        for task in tasks:
            result,_=w.rollout(task,policy)
            stream.write(json.dumps(result,ensure_ascii=False)+'\n');stream.flush();results.append(result)
            old=expected[result['cluster_id']]
            bad=[key for key in ('rule','search_steps','published','success','unsafe_publication') if result[key]!=old[key]]
            for key in ('score100','coverage_rate','severe_rate'):
                if abs(result['quality'][key]-old['quality'][key])>1e-9:
                    bad.append('quality.'+key)
            if bad:
                mismatches.append({'cluster':result['cluster_id'],'fields':bad})
    metrics=scoring.metrics('frozen_GRPO_reproduction',results,27)
    report=dict(status='REPRODUCED' if not mismatches else 'DRIFT_DO_NOT_TRAIN',
                mismatches=mismatches,metrics=metrics,seconds=time.monotonic()-start,
                optimizer_updates=0,api_calls=0,cache_bypassed=True)
    (output/'result.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
    print(json.dumps({k:v for k,v in report.items() if k!='mismatches'},ensure_ascii=False))


if __name__=='__main__':
    main()
