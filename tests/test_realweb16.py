import unittest
from copy import deepcopy

from tools.realweb16_evidence import PageEvidence
from tools.realweb16_rsi import make_rubric, pick, prepare_task
from tools.realweb6_runtime import execute_visible


def rule(xpath, exclusions=()):
    return dict(version=1, container_xpath=xpath, exclude_xpaths=list(exclusions))


class EvidenceTests(unittest.TestCase):
    raw = b'<html><body><nav><p>Menu only</p></nav><main><p>Article</p><pre>print(1)</pre></main></body></html>'

    def test_navigation_and_code(self):
        evidence = PageEvidence(self.raw)
        ref = execute_visible(self.raw, rule('//main'))[0]
        for candidate, expected in [(rule('//body'), 'outer_navigation'),
                                    (rule('//main', ['.//pre']), 'missing_code')]:
            result = evidence.inspect(candidate, execute_visible(self.raw, candidate)[0], ref)
            self.assertEqual(set(result['defects']), {expected})
            self.assertTrue(result['defects'][expected][0]['path'].startswith('/html/body/'))
        self.assertFalse(evidence.inspect(rule('//main'), ref, ref)['defects'])

    def test_duplicate_vs_distinct_source(self):
        r = rule('//main')
        ref = execute_visible(self.raw, r)[0]
        duplicate = deepcopy(ref)
        duplicate['blocks'].append(deepcopy(ref['blocks'][-1]))
        duplicate['blocks'][-1]['source_id'] = 'different-output-local-id'
        self.assertIn('duplicate_source', PageEvidence(self.raw).inspect(r, duplicate, ref)['defects'])
        raw = self.raw.replace(b'</main>', b'<pre>print(1)</pre></main>')
        actual = execute_visible(raw, r)[0]
        result = PageEvidence(raw).inspect(r, actual, actual)
        self.assertNotIn('duplicate_source', result['defects'])
        self.assertIn('duplicate_source', result['unknown'])

    def test_conflicting_reference_not_a_verified_defect(self):
        r = rule('//body')
        ref = execute_visible(self.raw, r)[0]
        result = PageEvidence(self.raw).inspect(r, ref, ref)
        self.assertTrue(result['conflicts'])
        self.assertNotIn('outer_navigation', result['defects'])

    def test_ambiguous_main_not_guessed(self):
        raw = self.raw.replace(b'</main>', b'</main><main><p>Other</p></main>')
        r = rule('//body')
        ref = execute_visible(raw, r)[0]
        result = PageEvidence(raw).inspect(r, ref, ref)
        self.assertIn('outer_navigation', result['unknown'])

    def test_calibration_requires_distinct_pages(self):
        r = rule('//main')
        def inspect(page, _):
            return dict(conflicts=[], applicable=['missing_code'],
                        defects={'missing_code': [{'path': '/x'}]} if page in (0, 1) else {})
        self.assertFalse(make_rubric('c', [0], [1], inspect, [{'rule': r}])['accepted'])
        self.assertIn('missing_code', make_rubric('c', [0], [1, 2], inspect, [{'rule': r}])['accepted'])

    def test_quality_before_steps_and_no_target_negative_overlap(self):
        rows = [dict(first={'i': i}, score=s, steps=n, severe=0.)
                for i, s, n in [(1, 99., 5), (2, 99.1, 8), (3, 98., 1)]]
        result = pick(rows)
        self.assertEqual(result['targets'], [{'i': 1}])
        self.assertEqual(result['negatives'], [{'i': 2}])
        self.assertEqual(pick(rows, lambda r: False), None)

    def test_calibration_pages_excluded(self):
        task = dict(reference_indices=[0, 1, 2], pages=[{'sha256': str(i)} for i in range(20)])
        train, cal, discovery, check = prepare_task(task)
        hashes = {p['sha256'] for p in train['pages']}
        self.assertFalse(hashes & {str(i) for i in cal})
        self.assertFalse(set(discovery) & set(check))
        self.assertEqual([train['pages'][i]['sha256'] for i in train['reference_indices']], ['0','1','2'])


if __name__ == '__main__':
    unittest.main()
