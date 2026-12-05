import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from src.webextractor.cluster_episode import run_episode, ACTIONS, semantic_trace, structural_checks
from src.webextractor.rule_registry import RuleRegistry, digest


class EpisodeTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.splits={r:[] for r in ('reference','development','holdout')}
        for i,role in enumerate(('reference','reference','development','holdout')):
            raw=f'<html><body><main><h1>Title</h1><p>Paragraph number {i}.</p><p>Ending.</p></main></body></html>'.encode()
            path=self.root/f'{i}.html';path.write_bytes(raw)
            self.splits[role].append(dict(id=str(i),path=str(path),sha256=hashlib.sha256(raw).hexdigest()))
        self.rule=dict(version=1,container_xpath='//main',exclude_xpaths=[])

    def episode(self,**kwargs):
        return run_episode('test',self.splits,self.root/'registry',**kwargs)

    def test_cluster_publish_three_splits_roles_actions_chain_and_replay(self):
        first=self.episode()
        self.assertEqual(first['publish_decision'],'publish',first.get('error'))
        self.assertEqual(set(first['validation']['splits']),{'reference','development','holdout'})
        self.assertEqual(first['tokens']['total_tokens'],0)
        for i,event in enumerate(first['trajectory']):
            self.assertIn(event['action'],ACTIONS)
            self.assertEqual(event['previous_sha256'],digest(first['trajectory'][i-1]) if i else None)
            self.assertIn('token_budget_remaining',event['state'])
        ref=first['role_calls'][0]['request']['payload']['representatives']
        self.assertEqual({p['id'] for p in ref},{'0','1'})
        second=run_episode('test',self.splits,self.root/'other')
        self.assertEqual(semantic_trace(first),semantic_trace(second))

    def test_feedback_removes_exclusion_reexecutes_then_publishes(self):
        out=self.episode(initial_rule=dict(self.rule,exclude_xpaths=['.//p']))
        self.assertEqual(out['publish_decision'],'publish',out.get('error'))
        self.assertEqual(out['repair_count'],1)
        actions=[r['action'] for r in out['trajectory']]
        self.assertIn('add_exclusion',actions);self.assertIn('remove_exclusion',actions)
        self.assertGreater(actions.count('run_rule'),1)
        self.assertTrue(any(r['tool_observation'].get('penalties') for r in out['trajectory']))

    def test_limits_reject_and_preserve_old_active_rule(self):
        old=self.episode()
        bad=self.episode(initial_rule=dict(self.rule,container_xpath='//missing'),max_repairs=0)
        self.assertEqual(bad['publish_decision'],'reject')
        self.assertEqual(RuleRegistry(self.root/'registry').active_version('test'),old['active_version'])
        limited=run_episode('test',self.splits,self.root/'limited',max_steps=1)
        self.assertEqual(limited['publish_decision'],'reject');self.assertLessEqual(limited['step_count'],1)
        self.assertIsNone(limited['active_version'])

    def test_holdout_failure_never_reaches_repair_or_publishes(self):
        page=self.splits['holdout'][0];raw=b'<body><article><h1>Different</h1><p>Other template.</p></article></body>'
        Path(page['path']).write_bytes(raw);page['sha256']=hashlib.sha256(raw).hexdigest()
        out=self.episode()
        self.assertEqual(out['publish_decision'],'reject')
        self.assertEqual(out['repair_count'],0)
        self.assertEqual(out['stop_reason'],'validation_failed_no_holdout_repair')
        serialized=json.dumps(out['role_calls'])
        self.assertNotIn('Other template.',serialized)

    def test_split_overlap_and_unapproved_token_metadata_refused(self):
        self.splits['holdout']=[dict(self.splits['reference'][0])]
        with self.assertRaises(ValueError):self.episode()

    def test_unapproved_usage_and_role_error_fail_closed(self):
        def unexpected(request):return dict(tokens=dict(prompt_tokens=1,completion_tokens=0,total_tokens=1))
        out=self.episode(role_handler=unexpected)
        self.assertEqual(out['publish_decision'],'reject')
        self.assertIn('unapproved model usage',out['error']['message'])
        self.assertEqual(out['api_calls'],0)
        def broken(request):raise RuntimeError('offline failure')
        out=self.episode(role_handler=broken)
        self.assertIn('offline failure',out['role_calls'][0]['error'])
        self.assertTrue(out['old_rule_preserved'])

    def test_whole_blocks_order_and_code_indentation(self):
        raw=b'<main><h1>Title</h1><pre>    repeated phrase\n</pre><p>Before <em>inline</em> text.</p><p>repeated phrase</p></main>'
        blocks=[dict(kind='code',text='    repeated phrase\n'),
                dict(kind='paragraph',text='Before inline text.'),dict(kind='paragraph',text='repeated phrase')]
        out=structural_checks(raw,dict(title='Title',blocks=blocks))
        self.assertTrue(out['structure']);self.assertTrue(out['format'])
        reversed_blocks=[blocks[2],blocks[1],blocks[0]]
        self.assertFalse(structural_checks(raw,dict(title='Title',blocks=reversed_blocks))['structure'])
        blocks[0]['text']='repeated phrase\n'
        self.assertFalse(structural_checks(raw,dict(title='Title',blocks=blocks))['format'])

    def test_holdout_quality_failure_preserves_previous_active(self):
        first=self.episode()
        page=self.splits['holdout'][0]
        raw=b'<body><article><h1>Drift</h1><p>Changed template.</p></article></body>'
        Path(page['path']).write_bytes(raw);page['sha256']=hashlib.sha256(raw).hexdigest()
        second=self.episode()
        self.assertEqual(second['publish_decision'],'reject')
        self.assertEqual(second['active_version'],first['active_version'])
        self.assertTrue(second['old_rule_preserved'])
        self.assertEqual(second['repair_count'],0)


if __name__=='__main__':unittest.main()
