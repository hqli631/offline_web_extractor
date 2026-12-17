"""Offline verification of published arithmetic, source identity and credit contracts."""
import ast
import hashlib
import json
import math
import re
import sys
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[2]
RESULTS = ROOT / 'results/rubrics_rsi'
HERE = Path(__file__).resolve().parent


def require(condition, message):
    if not condition:
        raise ValueError(message)


def load(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    summary = load(RESULTS / 'summary.json')
    clusters = load(RESULTS / 'cluster_results.json')
    for key, rows in clusters.items():
        model, seed = key.rsplit('_', 1)
        require(len(rows) == 23 and sum(r['quality']['page_count'] for r in rows) == 527, key + ' coverage')
        metrics = summary['menus'][model][seed]
        for field, values in {
            'score100': [r['quality']['score100'] if r['quality_observed'] else 0 for r in rows],
            'mean_steps': [r['search_steps'] for r in rows],
            'page_coverage': [r['quality']['coverage_rate'] for r in rows],
            'severe_rate': [r['quality']['severe_rate'] for r in rows],
        }.items():
            require(math.isclose(sum(values) / len(values), metrics[field], abs_tol=1e-9), key + ' ' + field)
        for row in rows:
            q = row['quality']
            require(math.isclose(.8 * q['page_mean_score100'] + .2 * q['p10_score100'], q['score100'], abs_tol=1e-9), 'cluster weighting')
    for model, arm in ((summary['models'][-2], 'CHAIN'), (summary['models'][-1], 'CHAIN_terminal')):
        require(model['quality_score'] == summary['menus'][arm]['17']['score100'], 'model table score')
        require(model['mean_steps'] == summary['menus'][arm]['17']['mean_steps'], 'model table steps')
    selected = summary['models'][-2]
    require(round(selected['quality_score'], 2) == 90.98 and selected['role'] == 'official_selected', 'selected result')
    require(summary['training']['selected_attempt'] == 18 and summary['training']['selected_updates'] == 16, 'selected checkpoint')
    require(summary['training']['api_calls'] == 0 and summary['training']['adoptable'] == [], 'training status')
    require(load(RESULTS / 'revision_boundary_before.json') == load(RESULTS / 'revision_boundary_after.json'), 'revision reset')
    for rnd, action in (('R1', 'trial_only'), ('R2', 'keep')):
        decision = load(RESULTS / (rnd + '_decision.json'))
        require(decision['action'] == action and decision['candidate']['expression'] == '0.1 * code_missing', rnd + ' decision')
    for manifest_dir in (RESULTS, ROOT / 'results/latest'):
        manifest = load(manifest_dir / 'manifest.json')
        for name, expected in manifest['files'].items():
            require(sha(manifest_dir / name) == expected, 'manifest ' + name)
    provenance = load(HERE / 'source_provenance.json')
    for name, expected in provenance['sha256'].items():
        file = HERE / 'scripts' / name
        require(sha(file) == expected, 'source identity ' + name)
        ast.parse(file.read_text(encoding='utf-8'))

    # Exercise archived reward contracts without importing any GPU stack.
    sys.path.insert(0, str(HERE / 'scripts'))
    import v3_rules as rules
    import reward_core
    from charter_revision import witnessed
    for expression in ("__import__('os')", 'missing_mass.__class__', 'score100', 'missing_mass ** 2'):
        try:
            rules.validate(dict(expression=expression, credit='all_edit'))
        except (ValueError, SyntaxError):
            pass
        else:
            raise ValueError('unsafe expression accepted')
    candidate = dict(expression='0.1 * code_missing', credit='all_edit')
    require(rules.value(candidate, dict(code_missing=1)) == .1, 'penalty cap')
    require(rules.value(candidate, dict(code_missing=0)) == 0, 'correct code penalty')
    require(reward_core.normalized([-.1] * 4) == [0.] * 4, 'zero-variance credit')
    require(not witnessed({'source_witnesses': []}, 'missing_source_code'), 'unsupported witness')
    decisions = [dict(options=[dict(action='revise_rule'), dict(action='stop_and_publish')], index=0),
                 dict(options=[dict(action='revise_rule'), dict(action='stop_and_publish')], index=1)]
    credit = dict(quality_advantages=[0.], publication_advantages=[0.], efficiency_advantages=[0.], source_advantages=[1.])
    require(rules.terms(decisions, credit, 0, candidate) == {0: .2}, 'selected-edit credit')

    audit = load(RESULTS / 'penalty_audit.json')
    require(audit['groups'] == 38 and audit['routes'] == 152 and audit['max_error'] < 1e-12, 'reward replay')
    # Resolve local documentation links, ignoring web URLs and heading anchors.
    docs = [ROOT / 'README.md', ROOT / 'docs/RUBRICS_RSI.md', HERE / 'README.md', RESULTS / 'README.md']
    pattern = re.compile(chr(92) + '[' + '[^]]+' + chr(92) + ']' + chr(92) + '(' + '([^)]*)' + chr(92) + ')')
    for doc in docs:
        for target in pattern.findall(doc.read_text(encoding='utf-8')):
            if target.startswith(('http:', 'https:', '#')):
                continue
            require((doc.parent / target.split('#', 1)[0]).exists(), 'broken link ' + target)
    print('RUBRICS_RSI_VERIFIED: 9 metric sets, 207 cluster rows, source hashes, manifests, reward contracts and links')


if __name__ == '__main__':
    main()
