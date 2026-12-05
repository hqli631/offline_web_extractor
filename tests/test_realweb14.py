import unittest
import json
from pathlib import Path
from tools import realweb14_protocol as p
from tools.realweb5_common import prompt
from tools.realweb4_env import Episode
class Tests(unittest.TestCase):
    def test_original_prompt_is_identical(self):
        r=dict(version=1,container_xpath='//main',exclude_xpaths=[])
        s=Episode(dict(candidates=[r],observation={})).state;opts=p.memory.menu(s)
        expected=prompt(s,opts);s['search_memory']={'recent_attempts':[{'defects':['format']}]}
        self.assertEqual(expected,p.original_prompt(p.stripped(s),opts))
    def test_short_route_must_be_qualified_and_not_sacrifice_quality(self):
        b=dict(success=True,score100=95,severe_rate=0)
        self.assertTrue(p.acceptable(dict(b,score100=94.9),b))
        self.assertFalse(p.acceptable(dict(b,success=False),b))
        self.assertFalse(p.acceptable(dict(b,severe_rate=.01),b))
        self.assertFalse(p.acceptable(dict(b,score100=94),b))
    def test_repair_prompt_has_visible_changes_without_hidden_labels(self):
        r=dict(version=1,container_xpath='//main',exclude_xpaths=[])
        s=Episode(dict(candidates=[r],observation={})).state;s['rule']=r
        s['search_memory']={'recent_attempts':[{'defects':['format'],'rolled_back':True}]}
        messages=p.repair_prompt(s,p.memory.menu(s));visible=json.loads(messages[1]['content'])
        context=visible['state']['repair_context']
        self.assertEqual(context['recent_attempts'][0]['defects'],['format'])
        self.assertFalse(context['candidate_changes'][0]['container_changed'])
        self.assertNotIn('score100',str(visible));self.assertNotIn('silver',str(visible))
    def test_local_prepared_route_pairs(self):
        root=Path(__file__).resolve().parents[1]/'outputs/realweb_training.v14'
        if not (root/'data_audit.json').exists():self.skipTest('Local preparation not available')
        rows=json.loads((root/'rows.json').read_bytes());routes={r['id']:r for r in json.loads((root/'routes.json').read_bytes())}
        self.assertEqual(len(rows),len({r['id'] for r in rows}));sites={}
        for r in rows:
            self.assertEqual(sites.setdefault(r['site_id'],r['partition']),r['partition'])
            self.assertLess(r['short_steps'],r['long_steps'])
            self.assertTrue(p.repair_state(r['state'],p.memory.menu(r['state'])))
            self.assertFalse(any(a in r['targets'] for a in r['negatives']))
            for plan in routes[r['id']]['short']+routes[r['id']]['long']:
                self.assertTrue(plan['success']);self.assertFalse(plan['unsafe_publication'])
                self.assertEqual(len(plan['trace']),plan['search_steps'])
