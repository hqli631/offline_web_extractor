import unittest
from tempfile import TemporaryDirectory
from src.webextractor.cpu_batch import VersionCache, execute_cpu, BatchExecutor

RULE=dict(version=1,container_xpath='//main',exclude_xpaths=[])
SOURCE=b'<html><body><main><h1>Title</h1><p>Article text with a complete main result.</p></main></body></html>'
GATES=dict(reference=True,development=True,holdout=True)

class CPUBatchTests(unittest.TestCase):
    def cache(self,path):
        c=VersionCache(path);c.add('test',1,RULE,now=0,ttl_seconds=100,validation=GATES,provenance={'kind':'unit'})
        c.activate('test',1,now=0);return c

    def test_exclusions_and_unique_match(self):
        self.assertTrue(execute_cpu(SOURCE,RULE)['success'])
        self.assertEqual(execute_cpu(SOURCE,dict(RULE,container_xpath='//missing'))['status'],'rule_no_match')
        self.assertEqual(execute_cpu(SOURCE.replace(b'</main>',b'</main><main><p>two</p></main>'),RULE)['status'],'rule_ambiguous')
        noise=SOURCE.replace(b'</main>',b'<div class="noise"><p>Advertisement</p></div></main>')
        r=execute_cpu(noise,dict(RULE,exclude_xpaths=['.//div']))
        self.assertNotIn('Advertisement',str(r['extraction']))

    def test_cache_ttl_restart_and_version_choice(self):
        with TemporaryDirectory() as d:
            c=self.cache(d);self.assertEqual(c.select('test',now=99)[1],'hit')
            self.assertEqual(c.select('test',now=100)[1],'expired')
            self.assertEqual(c.select('test',now=1,version=2)[1],'version_not_active')
            self.assertEqual(VersionCache(d).active_version('test'),1)

    def test_activation_and_rollback(self):
        with TemporaryDirectory() as d:
            c=self.cache(d)
            c.add('test',2,RULE,now=1,ttl_seconds=200,validation=GATES,provenance={})
            c.activate('test',2,now=1);self.assertEqual(c.rollback('test',now=2,reason='demo'),1)
            c.add('test',3,RULE,now=1,ttl_seconds=200,validation=dict(GATES,holdout=False),provenance={})
            with self.assertRaises(ValueError):c.activate('test',3,now=2)
            with self.assertRaises(ValueError):c.add('test',1,RULE,now=0,ttl_seconds=1,validation=GATES,provenance={})

    def test_expired_parent_cannot_be_restored(self):
        with TemporaryDirectory() as d:
            c=self.cache(d);c.add('test',2,RULE,now=1,ttl_seconds=200,validation=GATES,provenance={});c.activate('test',2,now=1)
            with self.assertRaises(ValueError):c.rollback('test',now=101,reason='expired')

    def test_bounded_fallback_and_reasons(self):
        with TemporaryDirectory() as d:
            c=self.cache(d);calls=[]
            def agent(req):calls.append(req);return dict(rule=dict(RULE,container_xpath='//section'),provider='offline-unit')
            b=BatchExecutor(c,agent,max_fallback_calls=1)
            drift=SOURCE.replace(b'main',b'section')
            r=b.run('test','page1',drift,now=1)
            self.assertTrue(r['fallback']);self.assertTrue(r['final']['success'])
            self.assertEqual(calls[0]['reasons'],['rule_no_match'])
            self.assertEqual(b.run('test','page2',drift,now=1)['fallback_status'],'budget_exhausted')
            self.assertEqual(c.active_version('test'),1)

    def test_outside_exclusion_fail_closed(self):
        self.assertFalse(execute_cpu(SOURCE,dict(RULE,exclude_xpaths=['..']))['success'])

    def test_empty_code_placeholder_is_not_missing_code(self):
        raw=SOURCE.replace(b'</main>',b'<pre>   </pre></main>')
        self.assertTrue(execute_cpu(raw,RULE)['success'])

if __name__=='__main__':unittest.main()
