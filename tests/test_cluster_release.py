import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from src.webextractor.cluster_release import shell_features, clustering, OfflineRuleProvider, monitor_batch, evaluate
from src.webextractor.rule_registry import RuleRegistry


def source(text='Article',tag='main',attributes=''):
    return f'<html><body><nav>Menu</nav><{tag} {attributes}><h1>Title</h1><p>{text}</p><p>Last paragraph.</p></{tag}></body></html>'.encode()


class ClusterReleaseTests(unittest.TestCase):
    def test_features_ignore_prose_and_labels_but_distinguish_dom_shells(self):
        a=source('short');b=source('long '*500)
        self.assertEqual(shell_features(a),shell_features(b))
        self.assertNotEqual(shell_features(a),shell_features(source(tag='article')))
        with tempfile.TemporaryDirectory() as td:
            pages=[]
            for index,raw in enumerate((a,b,source(tag='article'),source('Other',tag='article'))):
                path=Path(td)/f'{index}.html';path.write_bytes(raw)
                pages.append(dict(id=str(index),path=str(path),manual_group=str(index//2)))
            result=clustering(pages)
            self.assertEqual(sorted(map(len,result['partition']['clusters'])),[2,2])
            self.assertEqual(result['metrics']['false_merge_rate'],0)
            self.assertEqual(result['metrics']['false_split_rate'],0)

    def test_generator_sees_only_reference_payload_and_outputs_observed_exclusions(self):
        raw=source().decode().replace('<p>Article','<nav>Other menu</nav><p>Article')
        output=OfflineRuleProvider().generate(dict(reference_pages=[dict(html=raw),dict(html=raw)]))
        self.assertEqual(output['content']['container_xpath'],'//main')
        self.assertIn('.//nav',output['content']['exclude_xpaths'])
        self.assertIsNone(output['usage'])

    def test_batch_monitor_reports_container_change_rates_and_executes_fallback(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);pages=[]
            for i in range(4):
                raw=source('Article number '+str(i));path=root/f'{i}.html';path.write_bytes(raw)
                pages.append(dict(id=str(i),path=str(path),sha256=hashlib.sha256(raw).hexdigest()))
            registry=RuleRegistry(root/'registry')
            rule=dict(version=1,container_xpath='//main',exclude_xpaths=[])
            registry.register('test',rule,dict(reference=pages[:2],development=pages[2:3],holdout=pages[3:]),provenance={})
            baseline=registry.validate('test',1,evaluate,thresholds=dict(reference=1.0,development=1.0,holdout=1.0))
            self.assertTrue(baseline['passed'],baseline['rows'])
            registry.publish('test',1)
            raw=source('Article '*100,tag='section');path=root/'drift.html';path.write_bytes(raw)
            drift=dict(id='drift',path=str(path),sha256=hashlib.sha256(raw).hexdigest())
            report=monitor_batch(registry,'test',[pages[0],drift],dict(shell_features(source())),baseline,batch_id='test')
            self.assertEqual(report['success_rate'],.5)
            self.assertEqual(report['fallback_rate'],.5)
            self.assertEqual(report['cumulative']['unique_pages'],2)
            self.assertTrue(report['success_rate_dropped'])
            self.assertTrue(report['fallback_rate_increased'])
            self.assertTrue(report['rows'][1]['candidate_container_changed'])
            self.assertIsNotNone(report['rows'][1]['result']['fallback'])
            with self.assertRaises(FileExistsError):
                monitor_batch(registry,'test',[drift],dict(shell_features(source())),baseline,batch_id='test')
            with self.assertRaises(ValueError):
                monitor_batch(registry,'test',[],{},baseline,batch_id='empty')
            with self.assertRaises(ValueError):
                monitor_batch(registry,'test',[drift],{},baseline,batch_id='../escape')

    def test_all_required_failure_classes(self):
        raw=source();base=dict(version=1,container_xpath='//main',exclude_xpaths=[])
        for xpath,status in [('//missing','rule_no_match'),('//p','rule_ambiguous'),('//*[' ,'runtime_error'),('//nav','partial_coverage')]:
            self.assertEqual(evaluate(raw,dict(base,container_xpath=xpath),False)['status'],status)
        self.assertEqual(evaluate(b'<aside><p>Text</p></aside>',dict(base,container_xpath='//aside'),False)['status'],'quality_fail')

    def test_dom_text_boundaries_do_not_create_false_impurity(self):
        raw=source('Article number 0')
        r=evaluate(raw,dict(version=1,container_xpath='//main',exclude_xpaths=[]),False)
        self.assertTrue(r['success'])
        self.assertEqual(r['purity'],1)

    def test_multisite_result_has_real_negative_pairs_and_rejected_release(self):
        root=Path(__file__).resolve().parents[1]/'results/engineering'
        result=json.loads((root/'release_results.json').read_bytes())
        plan=json.loads((root/'release_plan.json').read_bytes())
        self.assertEqual(sum(len(r['members']) for r in result['clusters']),31)
        self.assertEqual(sum(r['status']=='active' for r in result['clusters']),3)
        self.assertEqual(sum(r['status']=='rejected' for r in result['clusters']),1)
        m=plan['cluster_result']['metrics']
        self.assertEqual(m['pair_count'],465)
        self.assertGreater(m['pair_count'],m['manual_same_pairs'])
        self.assertGreater(m['false_split_rate'],0)
        for g in plan['groups']:
            if 'splits' not in g:continue
            hashes=[p['sha256'] for rows in g['splits'].values() for p in rows]
            self.assertEqual(len(hashes),len(set(hashes)))
            trace=json.loads((root/'traces'/(g['cluster_id']+'.json')).read_bytes())
            self.assertEqual({r['id'] for r in trace['references']},{p['id'] for p in g['splits']['reference']})


if __name__=='__main__':unittest.main()

