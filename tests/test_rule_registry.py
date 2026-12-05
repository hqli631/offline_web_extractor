import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from src.webextractor.rule_registry import RuleRegistry
from tools.stage3_rules import assess


RULE=dict(version=1,container_xpath="//*[@role='main']",exclude_xpaths=[])


class RegistryTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.registry=RuleRegistry(self.root/'registry')
        self.pages={name:[] for name in ('reference','development','holdout')}
        for i,split in enumerate(('reference','reference','development','holdout')):
            raw=f'<html><body><main role="main"><h1>Title {i}</h1><p>Content number {i}.</p><p>Last paragraph.</p></main></body></html>'.encode()
            path=self.root/f'p{i}.html';path.write_bytes(raw)
            self.pages[split].append(dict(id=f'p{i}',path=str(path),sha256=hashlib.sha256(raw).hexdigest()))

    def register(self,rule=None):
        return self.registry.register('demo',rule or RULE,self.pages,provenance={'kind':'test'})

    def validate(self,version,evaluator=None):
        return self.registry.validate('demo',version,evaluator or (lambda source,rule:dict(success=True,status='ok',fallback=None)),
                                      thresholds=dict(reference=1.0,development=1.0,holdout=1.0))

    def test_publish_rollback_reject_and_reload_preserve_old_versions(self):
        self.register();self.validate(1);self.registry.publish('demo',1)
        original=(self.root/'registry/demo/v1.json').read_bytes()
        self.register();self.validate(2);self.registry.publish('demo',2)
        self.assertEqual(self.registry.rollback('demo','demo'),1)
        self.register();self.validate(3,lambda s,r:dict(success=False,status='quality_fail',fallback=True))
        with self.assertRaises(ValueError):self.registry.publish('demo',3)
        self.assertEqual(RuleRegistry(self.root/'registry').active_version('demo'),1)
        self.assertEqual(self.registry.view('demo',2)['status'],'rollback')
        self.assertEqual(self.registry.view('demo',3)['status'],'rejected')
        self.assertEqual((self.root/'registry/demo/v1.json').read_bytes(),original)

    def test_failed_reference_does_not_expose_later_splits(self):
        self.register();seen=[]
        def fail(source,rule):
            seen.append(source);return dict(success=False,status='partial_coverage')
        report=self.validate(1,fail)
        self.assertEqual(set(report['splits']),{'reference'})
        self.assertEqual(len(seen),2)
        with self.assertRaises(ValueError):self.registry.publish('demo',1)
        with self.assertRaises(ValueError):self.validate(1)

    def test_split_overlap_and_html_drift_rejected(self):
        self.pages['holdout'][0]=dict(self.pages['reference'][0])
        with self.assertRaisesRegex(ValueError,'overlap'):self.register()
        self.pages['holdout'][0]['id']='different'
        with self.assertRaisesRegex(ValueError,'overlap'):self.register()

    def test_record_and_validation_tamper_block_publication(self):
        self.register();self.validate(1)
        path=self.root/'registry/demo/validation-v1.json'
        obj=json.loads(path.read_bytes());obj['report']['passed']=False;path.write_text(json.dumps(obj))
        with self.assertRaises(ValueError):self.registry.publish('demo',1)
        path=self.root/'registry/demo/v1.json'
        obj=json.loads(path.read_bytes());obj['record']['container_xpath']='//body';path.write_text(json.dumps(obj))
        with self.assertRaisesRegex(ValueError,'hash'):self.registry.record('demo',1)

    def test_changed_source_never_validates(self):
        self.register()
        Path(self.pages['reference'][0]['path']).write_text('<p>changed</p>')
        with self.assertRaisesRegex(ValueError,'HTML changed'):self.validate(1)

    def test_real_failure_classes_and_exclusion_execution(self):
        raw=b'<html><body><main role="main"><h1>T</h1><p>First.</p><p>Last.</p></main><article><p>Other.</p></article></body></html>'
        for selector,expected in [('//*[false()]','rule_no_match'),('//p','rule_ambiguous'),('//article','partial_coverage'),('//*[','runtime_error')]:
            result=assess(raw,dict(RULE,container_xpath=selector),allow_fallback=False)
            self.assertEqual(result['status'],expected)
        self.assertEqual(assess(raw,dict(RULE,exclude_xpaths=['.//p']),allow_fallback=False)['status'],'partial_coverage')
        self.assertEqual(assess(b'<main><h1>T</h1><p>Text.</p></main>',dict(RULE,container_xpath='//main'),allow_fallback=False)['status'],'quality_fail')


if __name__=='__main__':unittest.main()
