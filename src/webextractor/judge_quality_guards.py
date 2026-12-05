"""Deterministic evidence guards, separate from semantic Judge calibration."""
import ast
import re

VERSION = 'judge-quality-guards-0.1.0'


def _fold(value):
    return ' '.join(value.split())


def inspect(prompt):
    """Return locatable facts. Never execute code or manufacture a Judge score.

    A clean guard result means no supported check fired, never semantic pass.
    Source labels and human grades are not accepted as input.
    """
    candidate = prompt['candidate']
    source_nodes = prompt['source']['nodes']
    issues = []
    def issue(code, severity, source_ref=None, candidate_ref=None, detail=None):
        issues.append(dict(code=code, severity=severity, source_ref=source_ref,
                           candidate_ref=candidate_ref, detail=detail))
    blocks = candidate['blocks']
    body_nodes = [n for n in source_nodes if n['tag'] in ('p','pre','li','dt','dd','td','th')
                  and _fold(n['text']) and not any(
                      a['tag'] in ('nav','footer','header','form')
                      for a in n.get('ancestors', []))]
    empty = not any(b['text'].strip() for b in blocks)
    if empty:
        # This is an observable missing-output fact; semantic article selection
        # remains the evaluator's responsibility and is explicitly provisional.
        issue('empty_output', 'critical' if body_nodes else 'unknown',
              body_nodes[0]['ref'] if body_nodes else None,
              detail='No body text emitted; source substantive-content status is provisional.')
    explicit_titles = [n for n in source_nodes if n['tag']=='h1' or (
        n['tag']=='h2' and any(a['tag']=='header' for a in n.get('ancestors', [])))]
    if not candidate.get('title','').strip() and len(explicit_titles)==1:
        issue('missing_explicit_title', 'critical', explicit_titles[0]['ref'], 'p:title')
    for b in blocks:
        if b['kind']=='code':
            matches=[n for n in source_nodes if n['tag']=='pre' and _fold(n['text'])==_fold(b['text'])]
            if len(matches)!=1:
                continue
            node=matches[0]
            contexts=[node]+node.get('ancestors',[])
            python=any('python' in str(c.get('attributes',{}).get('class','')).lower() for c in contexts)
            if not python:
                continue
            try:
                ast.parse(node['text'])
            except (SyntaxError, ValueError, RecursionError):
                continue  # source snippets may be partial/REPL; never invent defects
            try:
                ast.parse(b['text'])
            except (SyntaxError, ValueError, RecursionError):
                issue('python_syntax_damaged', 'major', node['ref'], b['ref'],
                      'Whitespace-aligned valid source Python no longer parses; no code was executed.')
        if b['kind']=='footnote' and b.get('footnote_label'):
            matches=[n for n in source_nodes if _fold(n['text'])==_fold(b['text'])]
            labels=set()
            for n in matches:
                if any(a.get('attributes',{}).get('role')=='doc-footnote' for a in n.get('ancestors',[])):
                    marker=re.match(r'\s*(\[\d+\])',n['text'])
                    if marker:
                        labels.add(marker.group(1))
            if len(labels)==1 and b['footnote_label'] not in labels:
                issue('footnote_label_mismatch','minor',matches[0]['ref'],b['ref'],
                      dict(source_label=next(iter(labels)), candidate_label=b['footnote_label']))
    return dict(version=VERSION, issues=issues, body_empty=empty,
                status='guard_reject' if any(i['severity'] in ('major','critical') for i in issues)
                       else 'semantic_judgement_required',
                semantic_quality_proven=False, reward_eligible=False, model_calls=0)
