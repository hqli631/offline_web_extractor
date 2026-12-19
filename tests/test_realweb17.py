import unittest
from copy import deepcopy

from tools.realweb17_candidates import mutations, rule, qualified
from tools.realweb17_closeout import structure_components
from tools.realweb17_labels import SourceOracle, page_roles, validate_roles, calibrate, assign, verify_change
from tools.realweb17_replay import inspector, label_task
from tools.realweb17_types import missing_typed_positions, witnesses
from tools.realweb6_runtime import execute_visible


class TestV17(unittest.TestCase):
    raw = b'<html><body><nav><p>Menu only</p></nav><main><p>Article</p><pre>print(1)</pre><aside class="related"><p>Related</p></aside></main></body></html>'

    def test_mutations_stable_and_bounded(self):
        existing = [rule('//body'), rule('//main', ['.//aside'])]
        first = mutations([self.raw], existing, per_family=1)
        self.assertEqual(first, mutations([self.raw], existing, per_family=1))
        self.assertTrue(first)
        self.assertEqual(len(first), len({family for family, _ in first}))
        self.assertTrue(all(r not in existing for _, r in first))
        self.assertFalse(qualified({'representative': {'success': True}, 'full': {'success': False}}))

    def test_disjoint_roles(self):
        t = dict(id='c', reference_indices=[0, 1, 2], pages=[{'sha256': str(i)} for i in range(23)])
        roles = page_roles(t)
        all_indices = [i for group in roles.values() for i in group]
        self.assertEqual(sorted(all_indices), list(range(23)))
        self.assertEqual(roles, page_roles(t))
        with self.assertRaises(ValueError):
            validate_roles([t, dict(t, id='other')])
        t['pages'][4]['sha256'] = '3'
        with self.assertRaises(ValueError):
            page_roles(t)

    def test_label_task_cannot_score_on_verification_pages(self):
        pages = [{'id': i} for i in range(5)]
        task = dict(pages=pages, reference_indices=[3], quality8=[{'indices': [0, 1, 2, 3, 4]}],
                    _cache8={'full': 'would leak'})
        roles = dict(representative=[3], proposal=[0], label=[1], calibration=[2], verification=[4])
        reduced = label_task(task, roles)
        self.assertEqual(reduced['pages'], [pages[3], pages[1]])
        self.assertEqual(reduced['reference_indices'], [0])
        self.assertNotIn('quality8', reduced)
        self.assertNotIn('_cache8', reduced)
        with self.assertRaisesRegex(ValueError, 'outside its assigned role'):
            inspector(task, set(roles['label']))(4, rule('//main'))

    def test_structure_mismatch_is_not_text_mismatch(self):
        text = 'A distinct source heading'
        raw = b'<main><h2>A distinct source heading</h2></main>'
        pred = dict(title='', blocks=[dict(kind='heading', text=text, heading_level=2)])
        silver = dict(title='', blocks=[dict(kind='paragraph', text=text)])
        parts = structure_components(pred, silver)
        self.assertTrue(parts['exact_body_tokens'])
        self.assertEqual(parts['typed_sequence'], 0)
        self.assertEqual(list(witnesses(raw, pred, silver))[0]['agreement'], 'output')
        self.assertEqual(list(witnesses(raw + raw, pred, silver)), [])

    def test_missing_typed_positions_follow_xpath(self):
        text = 'A distinct source heading'
        raw = b'<body><h2>A distinct source heading</h2><main><p>Body</p></main></body>'
        pred = dict(title='', blocks=[dict(kind='paragraph', text='Body')])
        silver = dict(title='', blocks=[dict(kind='heading', text=text)])
        for r, region in [(rule('//main'), 'outside_container'),
                          (rule('//body', ['.//h2']), 'excluded'), (rule('//body'), 'selected')]:
            self.assertEqual([x['region'] for x in missing_typed_positions(raw, pred, silver, r)], [region])

    def test_oracle_and_conflict(self):
        oracle = SourceOracle(self.raw)
        ref = execute_visible(self.raw, rule('//main'))[0]
        nav = execute_visible(self.raw, rule('//body'))[0]
        missing = execute_visible(self.raw, rule('//main', ['.//pre']))[0]
        self.assertIn('outer_navigation', oracle.compare(nav, ref)['defects'])
        self.assertIn('missing_code', oracle.compare(missing, ref)['defects'])
        self.assertTrue(oracle.compare(ref, nav)['conflicts'])
        self.assertFalse(oracle.compare(ref, ref)['defects'])
        duplicate = deepcopy(ref)
        duplicate['blocks'].append(next(b for b in ref['blocks'] if b['kind'] == 'code'))
        self.assertIn('duplicate_source', oracle.compare(duplicate, ref)['defects'])
        raw = self.raw.replace(b'</main>', b'<pre>print(1)</pre></main>')
        self.assertIn('duplicate_source', SourceOracle(raw).compare(duplicate, ref)['unknown'])

    def test_roles_and_verification_veto(self):
        roles = dict(proposal=[0], calibration=[1, 2], label=[3], verification=[4])
        old, new = rule('//body'), rule('//main')
        def inspect(i, r):
            return dict(known=['outer_navigation'], conflicts=[], defects={'outer_navigation': [{'path': '/nav'}]} if r == old else {})
        rubric = calibrate(roles, [old, new], inspect)
        self.assertIn('outer_navigation', rubric['accepted'])
        routes = [dict(first={'rule': r}, rule=r, score=99., severe=0., steps=5+j) for j,r in enumerate([old,new])]
        def label_only(i, r):
            self.assertIn(i, roles['label'])
            return inspect(i, r)
        labels = assign(roles, routes, rubric['accepted'], label_only)
        self.assertNotEqual(labels['A']['targets'], labels['B']['targets'])
        def verify_only(i, r):
            self.assertIn(i, roles['verification'])
            return inspect(i, r)
        self.assertEqual(verify_change(roles, labels, rubric['accepted'], verify_only)['status'], 'verified_benefit')
        def adverse(i, r):
            x = inspect(i, r)
            if r == new: x['defects']['missing_code'] = [{'path': '/pre'}]
            return x
        self.assertEqual(verify_change(roles, labels, rubric['accepted'], adverse)['status'], 'new_defect')


if __name__ == '__main__':
    unittest.main()
