import unittest,json
from pathlib import Path
from copy import deepcopy
from unittest.mock import patch
from tools.realweb15_prepare import partition
from tools import realweb15_runtime as r
class Tests(unittest.TestCase):
    def task(self):
        t=dict(id='x',cluster_id='x',reference_indices=[0,1,2],observation={},candidates=[],pages=[dict(id=str(i),sha256=str(i),source_path=str(i)) for i in range(23)])
        t['adaptation_partition']=partition(t);return t
    def test_disjoint_partitions(self):
        t=self.task();p=t['adaptation_partition'];sets=[set(p[k]) for k in ('adapt','select','test')]
        self.assertEqual([len(s) for s in sets],[10,3,10]);self.assertEqual(set.union(*sets),set(range(23)))
        for i in range(3):
            for j in range(i):self.assertFalse(sets[i]&sets[j])
    def test_teacher_view_has_no_held_pages(self):
        t=self.task();v=r.view(t,'adapt');ids={p['id'] for p in v['pages']}
        self.assertFalse(ids & {t['pages'][i]['id'] for i in t['adaptation_partition']['test']})
        self.assertNotIn('quality8',v);self.assertNotIn('adaptation_partition',v)
    def test_eval_excludes_representative_scores(self):
        t=self.task();v=r.view(t,'test');self.assertEqual(v['evaluation_indices'],list(range(3,13)))
        with patch.object(r,'original_quality',return_value={'ok':True}) as f:
            r.quality(v,None);self.assertEqual(f.call_args.args[2],list(range(3,13)))
            r.quality(v,None,[0,1,2]);self.assertEqual(f.call_args.args[2],[0,1,2])
    def test_teacher_does_not_receive_score(self):
        from tools.realweb15_teacher_bridge import SYSTEM
        self.assertIn('visible',SYSTEM);self.assertIn('Never infer hidden',SYSTEM)
    def test_actual_data_all_partitioned(self):
        from tools.realweb15_prepare import OUT
        if (OUT/'tasks.json').exists():
            ts=json.loads((OUT/'tasks.json').read_bytes())
            partitions=[t['adaptation_partition'] for t in ts]
        else:
            # Published page IDs permit offline checks without the raw corpus.
            published=Path(__file__).resolve().parents[1]/'results/per_cluster_adaptation.v15/partitions.json'
            partitions=[t['pages'] for t in json.loads(published.read_bytes())]
        self.assertEqual(len(partitions),65)
        self.assertEqual(sum(len(p['test']) for p in partitions),647)
        for p in partitions:
            sets=[set(p[k]) for k in ('adapt','select','test')]
            for i in range(3):
                for j in range(i):self.assertFalse(sets[i]&sets[j])
    def test_report_no_credit_for_unexecuted_rule(self):
        from tools.realweb15_report import summarize
        q=dict(score100=100,coverage_rate=1,severe_rate=0,page_mean_score100=100,p10_score100=100,page_count=10)
        row=dict(quality=q,quality_observed=False,search_steps=2,unsafe_publication=False,published=False)
        result=summarize([dict(methods=dict(base=row))],'base')
        self.assertEqual(result['quality_score'],0)
        self.assertEqual(result['qualified_page_coverage'],0)
        self.assertEqual(result['fallback_rate'],1)
    def test_report_preserves_quality_components(self):
        from tools.realweb15_report import summarize
        q=dict(score100=84,coverage_rate=.8,severe_rate=.1,page_mean_score100=90,p10_score100=60,page_count=10)
        row=dict(quality=q,quality_observed=True,search_steps=5,unsafe_publication=False,published=True)
        result=summarize([dict(methods=dict(base=row))],'base')
        self.assertAlmostEqual(result['quality_score'],.8*result['mean_page_score']+.2*result['mean_p10_score'])
if __name__=='__main__':unittest.main()
