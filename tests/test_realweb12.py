import unittest
from tools.realweb12_repair_policy import branch_for
class RoutingTests(unittest.TestCase):
    def setUp(self):
        self.options=[dict(action='revise_rule'),dict(action='stop_and_publish')]
    def test_initial_selection_stays_original(self):
        self.assertEqual(branch_for(dict(rule=None,feedback=None,execution=None,validation=None),self.options),'original')
    def test_passed_feedback_stays_original(self):
        self.assertEqual(branch_for(dict(rule={},execution={},feedback={'passed':True},validation=None),self.options),'original')
    def test_failed_feedback_can_route(self):
        self.assertEqual(branch_for(dict(rule={},execution={},feedback={'passed':False},validation=None),self.options),'repair')
    def test_validation_and_single_option_not_overridden(self):
        s=dict(rule={},execution={},feedback={'passed':False},validation={'reference':True})
        self.assertEqual(branch_for(s,self.options),'original')
        s['validation']=None
        self.assertEqual(branch_for(s,self.options[:1]),'original')
class SafetyTests(unittest.TestCase):
    def test_shorter_cannot_trade_for_unsafe_publication(self):
        from tools.realweb12_runtime import safe_result
        base=dict(quality={'score100':92.,'severe_rate':.1},published=True)
        r=dict(quality_observed=True,unsafe_publication=False,quality={'score100':92.,'severe_rate':.1},published=True)
        self.assertTrue(safe_result(r,base))
        r['published']=False
        self.assertFalse(safe_result(r,base))
        r['published']=True;r['unsafe_publication']=True
        self.assertFalse(safe_result(r,base))
    def test_quality_guard_checks_coverage_and_severe_errors(self):
        from tools.realweb12_runtime import safe_metrics
        b=dict(score100=92.,severe_rate=.1,unsafe_publications=1,page_coverage=.6)
        self.assertTrue(safe_metrics(dict(b),b))
        self.assertFalse(safe_metrics(dict(b,severe_rate=.11),b))
        self.assertFalse(safe_metrics(dict(b,page_coverage=.58),b))
    def test_data_gate_needs_distinct_clusters_and_qualified_routes(self):
        from tools.realweb12_runtime import sufficient
        rows=[dict(task_id=str(i%25),planned_qualified_publish=i<20,planned_total_steps=8,original_total_steps=11) for i in range(80)]
        self.assertTrue(sufficient(rows));self.assertFalse(sufficient(rows[:79]))
if __name__=='__main__':unittest.main()
