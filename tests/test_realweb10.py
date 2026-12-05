import unittest
from unittest.mock import patch
from tools import realweb10_objective as o
from tools import realweb10_protocol as p
from tools.realweb4_env import action
def row(q=90,steps=5,published=False,success=True,severe=0,unsafe=False,observed=True):
    return dict(quality=dict(score100=q,severe_rate=severe,success=success),published=published,
        quality_observed=observed,search_steps=steps,unsafe_publication=unsafe,invalid_actions=0)
class Tests(unittest.TestCase):
    def test_efficiency_subset_survives_bad_member(self):
        rs=[row(90,5),row(90,8),row(40,2,success=False),row(0,1,observed=False)]
        c=o.credit(rs,row());self.assertTrue(c['efficiency_active']);self.assertEqual(c['efficiency_members'],[0,1])
        self.assertGreater(c['efficiency_advantages'][0],c['efficiency_advantages'][1]);self.assertEqual(c['efficiency_advantages'][3],0)
    def test_publication_credit_hits_stop(self):
        rs=[row(published=True),row(published=True,unsafe=True),row(),row(success=False)]
        c=o.credit(rs,row());ds=[dict(options=[action('stop_and_publish',decision='publish'),action('stop_and_publish',decision='reject')])]
        self.assertGreater(o.terms(ds,c,0)[0],o.terms(ds,c,1)[0])
    def test_no_fake_variance(self):
        c=o.credit([row()]*4,row());self.assertFalse(any(c[k] for k in ('quality_active','publication_active','efficiency_active')))
    def test_low_quality_shortcut_cannot_get_efficiency(self):
        c=o.credit([row(10,1,success=False),row(90,8),row(90,6),row(0,1,observed=False)],row())
        self.assertEqual(c['efficiency_advantages'][0],0)
        self.assertEqual(c['efficiency_advantages'][3],0)
        self.assertGreater(c['efficiency_advantages'][2],c['efficiency_advantages'][1])
    def test_unsafe_publication_not_efficiency_eligible(self):
        c=o.credit([row(90,2,published=True,unsafe=True),row(90,8),row(90,6),row(90,7)],row())
        self.assertNotIn(0,c['efficiency_members'])
        self.assertEqual(c['efficiency_advantages'][0],0)
    def test_severe_bad_rules_lower_quality(self):
        c=o.credit([row(severe=.5),row(),row(20,success=False),row(0,observed=False)],row())
        self.assertGreater(c['quality_advantages'][1],c['quality_advantages'][0])
    def test_best_rule_retained_from_reference_only(self):
        a=dict(version=1,container_xpath='//main',exclude_xpaths=[]);b=dict(version=1,container_xpath='//nav',exclude_xpaths=[])
        task=dict(id='t',cluster_id='t',candidates=[a,b],observation={},reference_indices=[0])
        q=lambda n:dict(score100=n,severe_rate=0 if n==90 else 1,coverage_rate=1 if n==90 else 0,success=n==90,dimensions=dict(c=n/100))
        def quality(t,r,indices=None):
            self.assertEqual(indices,[0]);return q(90 if r==a else 0)
        with patch('tools.realweb4_env.quality',quality):
            e=p.Episode(task,a);e.step(action('run_rule',tool='execute_reference'));e.step(action('inspect_feedback'))
            e.step(action('revise_rule',rule=b));e.step(action('run_rule',tool='execute_reference'))
            self.assertEqual(e.state['rule'],a);self.assertEqual(e.rollbacks,1)
            self.assertTrue(e.trace[-1]['tool_observation']['rollback'])
if __name__=='__main__':unittest.main()
