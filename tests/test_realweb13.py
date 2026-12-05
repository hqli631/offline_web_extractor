import unittest
from unittest.mock import patch
from tools import realweb13_protocol as p
from tools.realweb4_env import action,rulekey
class MemoryTests(unittest.TestCase):
    def test_memory_contains_only_past_reference_attempts_and_rollback(self):
        a=dict(version=1,container_xpath='//main',exclude_xpaths=[]);b=dict(version=1,container_xpath='//nav',exclude_xpaths=[])
        task=dict(id='t',cluster_id='t',candidates=[a,b],observation={},reference_indices=[0])
        def quality(t,r,indices=None):
            self.assertEqual(indices,[0]);v=.95 if r==a else .1
            return dict(score100=v*100,severe_rate=0 if r==a else 1,coverage_rate=1 if r==a else 0,success=r==a,dimensions={'completeness':v})
        with patch('tools.realweb4_env.quality',quality):
            e=p.Episode(task,a);self.assertNotIn('search_memory',e.state)
            e.step(action('run_rule',tool='execute_reference'));e.step(action('inspect_feedback'))
            e.step(action('revise_rule',rule=b));e.step(action('run_rule',tool='execute_reference'))
            mem=e.state['search_memory'];self.assertEqual(len(mem['recent_attempts']),2)
            self.assertTrue(mem['recent_attempts'][-1]['rolled_back']);self.assertEqual(mem['recent_attempts'][-1]['attempted_rule'],{'candidate_index':1})
            self.assertNotIn('score100',str(mem));self.assertEqual(mem['remaining_candidate_indices'],[])
    def test_menu_order_does_not_change_due_to_memory(self):
        from tools.realweb4_env import Episode
        r=dict(version=1,container_xpath='//main',exclude_xpaths=[])
        e=Episode(dict(candidates=[r],observation={}))
        a=p.menu(e.state);e.state['search_memory']={'recent_attempts':[{'defects':['format']}]}
        self.assertEqual(a,p.menu(e.state))
if __name__=='__main__':unittest.main()
