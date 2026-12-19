"""Read-only audit of the frozen route targets; never generates new labels."""
import json
import math
from tools.realweb21_prepare import OUT, write
from tools.realweb21_teacher import probabilities


def main():
    rows = [json.loads(line) for line in (OUT/'soft_targets.jsonl').read_text(encoding='utf-8').splitlines()]
    failures = []
    shorter_comparisons = 0
    for row in rows:
        ps, outcomes = row['probabilities'], row['outcomes']
        expected = probabilities(outcomes)
        if (expected is None or len(ps) != len(outcomes) or
                any(not math.isfinite(p) or p < 0 for p in ps) or
                abs(sum(ps)-1) > 1e-10 or
                any(abs(p-q)>1e-10 for p,q in zip(ps,expected))):
            failures.append({'state':row['id'],'check':'distribution_reproduction'})
            continue
        positive = [o for p,o in zip(ps,outcomes) if p>0]
        valid = [o for o in outcomes if o and o['observed'] and not o['unsafe'] and not o['invalid']]
        if any(o is None or not o['observed'] or o['unsafe'] or o['invalid'] for o in positive):
            failures.append({'state':row['id'],'check':'unsafe_positive_mass'})
        if any(o['success'] for o in valid) and any(not o['success'] for o in positive):
            failures.append({'state':row['id'],'check':'rejection_preferred_to_success'})
        for i, p in enumerate(ps):
            for j, q in enumerate(ps):
                if p>0 and q>0 and outcomes[i]['steps']<outcomes[j]['steps']:
                    shorter_comparisons += 1
                    if p<=q:
                        failures.append({'state':row['id'],'check':'short_route_weight_direction'})
    audit = dict(passed=not failures,states=len(rows),failures=failures,
        comparable_shorter_route_pairs=shorter_comparisons,
        timing='supplementary read-only audit during training; no frozen data or targets changed',
        scope='Checks executable-route target direction, not independent semantic correctness of silver')
    write(OUT/'target_direction_audit.json',audit)
    print(json.dumps(audit,ensure_ascii=False))
    if failures:
        raise ValueError('Frozen target direction audit failed')


if __name__=='__main__':
    main()
