"""Small persistent rule registry; immutable records and explicit lifecycle events."""
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re

from .agent_rules import execute_rule, validate_rule


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                      separators=(',', ':')).encode()).hexdigest()


def now():
    return datetime.now(timezone.utc).isoformat()


class RuleRegistry:
    """Single-writer local registry. Events are authoritative; records never change."""
    def __init__(self, directory):
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)

    def _cluster(self, cluster_id):
        if not re.fullmatch('[a-zA-Z0-9_-]+', cluster_id):
            raise ValueError('Invalid cluster id')
        path = self.directory/cluster_id
        path.mkdir(exist_ok=True)
        return path

    def _events(self, cluster_id):
        path = self._cluster(cluster_id)/'events.jsonl'
        return [json.loads(line) for line in path.read_text(encoding='utf8').splitlines()] if path.exists() else []

    def _event(self, cluster_id, event):
        events = self._events(cluster_id)
        event = dict(event, sequence=len(events)+1, at=now(),
                     previous_sha256=digest(events[-1]) if events else None)
        with (self._cluster(cluster_id)/'events.jsonl').open('a', encoding='utf8') as stream:
            stream.write(json.dumps(event, ensure_ascii=False)+chr(10))

    def record(self, cluster_id, version):
        envelope = json.loads((self._cluster(cluster_id)/f'v{version}.json').read_bytes())
        if digest(envelope['record']) != envelope['sha256']:
            raise ValueError('Registry record hash mismatch')
        return envelope['record']

    def active_version(self, cluster_id):
        active = None
        events = self._events(cluster_id)
        for index, event in enumerate(events):
            if event['sequence'] != index+1 or event['previous_sha256'] != (digest(events[index-1]) if index else None):
                raise ValueError('Registry event chain mismatch')
            if event['action'] in ('publish', 'rollback'):
                active = event['active_version']
        return active

    def register(self, cluster_id, rule, split_pages, *, provenance):
        rule = validate_rule(rule)
        if set(split_pages) != {'reference', 'development', 'holdout'}:
            raise ValueError('Three validation splits required')
        if not 2 <= len(split_pages['reference']) <= 5 or any(not pages for pages in split_pages.values()):
            raise ValueError('Need 2-5 representatives and nonempty validation splits')
        rows = [page for pages in split_pages.values() for page in pages]
        for field in ('id', 'path', 'sha256'):
            if len({page[field] for page in rows}) != len(rows):
                raise ValueError('Split overlap: '+field)
        directory = self._cluster(cluster_id)
        versions = [int(path.stem[1:]) for path in directory.glob('v*.json') if re.fullmatch('v[0-9]+', path.stem)]
        version = max(versions, default=0)+1
        record = dict(cluster_id=cluster_id, rule_version=version,
                      parent_version=self.active_version(cluster_id), **rule,
                      reference_ids=[p['id'] for p in split_pages['reference']],
                      development_ids=[p['id'] for p in split_pages['development']],
                      holdout_ids=[p['id'] for p in split_pages['holdout']],
                      input_pages=deepcopy(split_pages), provenance=deepcopy(provenance),
                      validated_page_count=0, success_rate=0.0, holdout_success_rate=0.0,
                      fallback_rate=0.0, failure_breakdown={}, status='candidate', created_at=now())
        with (directory/f'v{version}.json').open('x', encoding='utf8') as stream:
            json.dump(dict(record=record, sha256=digest(record)), stream, ensure_ascii=False, indent=2)
        self._event(cluster_id, dict(action='register', version=version, status='candidate', record_sha256=digest(record)))
        return record

    def validate(self, cluster_id, version, evaluator, *, thresholds):
        record = self.record(cluster_id, version)
        target = self._cluster(cluster_id)/f'validation-v{version}.json'
        if target.exists():
            raise ValueError('Validation already consumed')
        required = {'reference': 1.0, 'development': 1.0, 'holdout': 1.0}
        if thresholds != required:
            raise ValueError('This project release requires all pages passing')
        report = dict(cluster_id=cluster_id, rule_version=version, rule_sha256=digest(record),
                      thresholds=thresholds, splits={}, rows=[], passed=False)
        rule = {key: record[key] for key in ('version', 'container_xpath', 'exclude_xpaths')}
        for split in ('reference', 'development', 'holdout'):
            pages = record['input_pages'][split]
            rows = []
            for page in pages:
                source = Path(page['path']).read_bytes()
                if hashlib.sha256(source).hexdigest() != page['sha256']:
                    raise ValueError('Input HTML changed')
                row = dict(evaluator(source, rule), id=page['id'], split=split, sha256=page['sha256'])
                rows.append(row)
            rate = sum(row['success'] is True for row in rows)/len(rows)
            report['rows'].extend(rows)
            report['splits'][split] = dict(success_rate=rate, count=len(rows))
            if rate < thresholds[split]:
                break
        report['passed'] = len(report['splits']) == 3 and all(s['success_rate'] == 1 for s in report['splits'].values())
        report['validated_page_count'] = len(report['rows'])
        report['success_rate'] = sum(row['success'] is True for row in report['rows'])/len(report['rows'])
        report['holdout_success_rate'] = report['splits'].get('holdout', {}).get('success_rate')
        failures = {}
        for row in report['rows']:
            if not row['success']:
                failures[row['status']] = failures.get(row['status'], 0)+1
        report['failure_breakdown'] = failures
        report['fallback_rate'] = sum(bool(row.get('fallback')) for row in report['rows'])/len(report['rows'])
        with target.open('x', encoding='utf8') as stream:
            json.dump(dict(report=report, sha256=digest(report)), stream, ensure_ascii=False, indent=2)
        self._event(cluster_id, dict(action='validate', version=version, status='validated' if report['passed'] else 'rejected', validation_sha256=digest(report)))
        return report

    def publish(self, cluster_id, version):
        record = self.record(cluster_id, version)
        envelope = json.loads((self._cluster(cluster_id)/f'validation-v{version}.json').read_bytes())
        report = envelope['report']
        if digest(report) != envelope['sha256'] or report['rule_sha256'] != digest(record) or not report['passed']:
            raise ValueError('Cannot publish unverified rule')
        events = self._events(cluster_id)
        if any(e['action'] in ('publish', 'rollback') and e.get('version') == version for e in events):
            raise ValueError('Version already published or rolled back')
        if record['parent_version'] != self.active_version(cluster_id):
            raise ValueError('Active parent changed')
        self._event(cluster_id, dict(action='publish', version=version, active_version=version,
                                    status='active', validation_sha256=envelope['sha256']))

    def rollback(self, cluster_id, reason):
        version = self.active_version(cluster_id)
        if version is None:
            raise ValueError('No active version')
        parent = self.record(cluster_id, version)['parent_version']
        if parent is None:
            raise ValueError('No parent to restore')
        self.record(cluster_id, parent)
        self._event(cluster_id, dict(action='rollback', version=version, active_version=parent,
                                    status='rollback', reason=reason))
        return parent

    def view(self, cluster_id, version):
        record = self.record(cluster_id, version)
        for event in self._events(cluster_id):
            if event.get('version') == version:
                record['status'] = event['status']
                if event['action'] == 'publish':
                    record['published_at'] = event['at']
        path = self._cluster(cluster_id)/f'validation-v{version}.json'
        if path.exists():
            envelope = json.loads(path.read_bytes())
            if digest(envelope['report']) != envelope['sha256']:
                raise ValueError('Validation hash mismatch')
            for key in ('validated_page_count', 'success_rate', 'holdout_success_rate', 'fallback_rate', 'failure_breakdown'):
                record[key] = envelope['report'][key]
            record['validation_sha256'] = envelope['sha256']
        if record['status'] == 'active' and self.active_version(cluster_id) != version:
            record['status'] = 'superseded'
        elif self.active_version(cluster_id) == version:
            record['status'] = 'active'
        return record


def runtime_result(source, rule):
    result = execute_rule(source, rule, timeout_seconds=8)
    status = result['status']
    if status == 'empty_body':
        status = 'partial_coverage'
    elif status not in ('ok', 'rule_no_match', 'rule_ambiguous'):
        status = 'runtime_error'
    return result, status
