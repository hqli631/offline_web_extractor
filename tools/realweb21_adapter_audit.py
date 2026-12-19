"""CPU-only selected-adapter verification after training has exited."""
import hashlib
import json
from pathlib import Path
from safetensors.torch import load_file


def main():
    root=Path(__file__).resolve().parents[1]
    run=root/('run21-final' if (root/'run21-final/result.json').exists() else 'run21')
    result=json.loads((run/'result.json').read_bytes())
    config=json.loads((root/'experiment21/config.json').read_bytes())
    old=Path(config['base_opd_path'])/'adapter_model.safetensors'
    new=Path(result['candidate_path'])/'adapter_model.safetensors'
    if not any(new.resolve().is_relative_to((root/name).resolve()) for name in ('run21','run21-final')):
        raise ValueError('Selected adapter outside this run')
    old_hash=hashlib.sha256(old.read_bytes()).hexdigest()
    if old_hash!=config['base_adapter_hashes']['adapter_model.safetensors']:
        raise ValueError('Old adapter was modified')
    a,b=load_file(str(old),device='cpu'),load_file(str(new),device='cpu')
    if set(a)!=set(b):raise ValueError('Adapter tensor keys differ')
    delta=0.;changed=0
    for key in a:
        if a[key].shape!=b[key].shape:raise ValueError('Adapter tensor shape mismatch')
        value=float((a[key].float()-b[key].float()).abs().sum())
        delta+=value;changed+=value>0
    if delta<=0:raise ValueError('Selected adapter has no actual parameter change')
    receipt=dict(passed=True,tensor_count=len(a),changed_tensors=changed,
        selected_parameter_delta_l1=delta,selected_step=result['selected_step'],
        old_sha256=old_hash,new_sha256=hashlib.sha256(new.read_bytes()).hexdigest(),
        cpu_only=True)
    (run/'selected_adapter_audit.json').write_text(json.dumps(receipt,indent=2))
    print(json.dumps(receipt))


if __name__=='__main__':main()
