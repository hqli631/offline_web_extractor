import json,unittest
from pathlib import Path
from tools import realweb10_protocol as protocol
from tools import realweb11_plan as teacher
ROOT=Path(__file__).resolve().parents[1]
class PlannerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not (ROOT/'outputs/realweb_training.v11/tasks.json').exists():raise unittest.SkipTest('Local full task data required; published evidence tested separately')
        cls.w=protocol.configure(ROOT)
        cls.tasks=[t for t in json.loads((ROOT/'outputs/realweb_training.v11/tasks.json').read_bytes()) if t['split']=='train']
    def test_train_dev_isolation(self):
        tasks=json.loads((ROOT/'outputs/realweb_training.v11/tasks.json').read_bytes())
        train=[t for t in tasks if t['split']=='train'];dev=[t for t in tasks if t['split']=='validation']
        self.assertFalse({t['site_id'] for t in train}&{t['site_id'] for t in dev})
        self.assertFalse({p['sha256'] for t in train for p in t['pages']}&{p['sha256'] for t in dev for p in t['pages']})
    def test_executable_and_bounded_teacher(self):
        for t in self.tasks:
            e=self.w.Episode(t);p=teacher.teach(e);self.assertIsNotNone(p)
            self.assertLessEqual(p['extra_steps'],5);self.assertFalse(p['result']['unsafe_publication'])
            self.assertFalse(p['result']['invalid_actions']);self.assertTrue(p['result']['quality_observed'])
            self.assertIsNone(e.state['rule'])
    def test_stop_targets_require_actual_validation(self):
        qualified=0
        for t in self.tasks:
            p=teacher.teach(self.w.Episode(t))
            if not p['result']['success']:continue
            qualified+=1;row=p['rows'][-1]
            self.assertEqual(row['targets'][0]['params']['decision'],'publish')
            self.assertTrue(all(row['state']['validation'].values()))
        self.assertGreater(qualified,0)
if __name__=='__main__':unittest.main()
