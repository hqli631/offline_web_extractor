import unittest

from tools.realweb17_candidates import rule
from tools.realweb18_evidence import BoundaryOracle
from tools.realweb18_supervision import paired_labels, verify_pair
from tools.realweb19_pilot import qualifies


def doc(*texts):
    return dict(title='', blocks=[dict(kind='paragraph', text=t) for t in texts])


class BoundaryEvidenceTests(unittest.TestCase):
    vue = b'<main><p>Article prose.</p><p class="edit-link"><a href="https://github.com/vuejs/docs/edit/main/src/guide.md">Edit this page on GitHub</a></p></main>'

    def test_vue_split_merged_and_partial(self):
        oracle = BoundaryOracle(self.vue, 'vue')
        silver = doc('Article prose.')
        kind = 'vue_edit_chrome'
        self.assertIn(kind, oracle.compare(doc('Article prose. Edit this', 'page on GitHub'), silver)['defects'])
        self.assertIn(kind, oracle.compare(doc('Article prose.'), silver)['boundary_known'])
        self.assertNotIn(kind, oracle.compare(doc('Article prose. Edit this page on'), silver)['boundary_known'])
        self.assertTrue(oracle.compare(silver, doc('Article prose. Edit this page on GitHub'))['conflicts'])

    def test_vue_ambiguous_or_unrelated_link(self):
        silver = doc('Article prose.')
        output = doc('Article prose.', 'Edit this page on GitHub')
        for raw in (self.vue.replace(b'</main>', b'<p>Edit this page on GitHub</p></main>'),
                    self.vue.replace(b'/vuejs/docs/edit/', b'/unrelated/repo/edit/'),
                    self.vue.replace(b'class="edit-link"', b'class="edit-link" hidden')):
            self.assertFalse(BoundaryOracle(raw, 'vue').compare(output, silver)['boundary_known'])

    def test_julia_icon_escape_and_inline_link_control(self):
        raw = (b'<main><header class="docs-navbar"><a class="docs-navbar-link" '
               b'href="https://github.com/JuliaLang/julia">\\uf09bGitHub</a></header><article><p>Article.</p></article></main>')
        pred, silver = doc('Article.', 'GitHub'), doc('Article.')
        self.assertIn('julia_repo_chrome', BoundaryOracle(raw, 'julia').compare(pred, silver)['defects'])
        self.assertFalse(BoundaryOracle(raw.replace(b'docs-navbar"', b'local-heading"'), 'julia')
                         .compare(pred, silver)['boundary_known'])

    def test_typescript_prose_only(self):
        note = 'Note that this compiler option preserves the ordering among the subsequent resolution attempts.'
        raw = f'<main><article><div class="markdown"><p>Content.</p><aside><p>{note}</p></aside></div></article></main>'.encode()
        self.assertIn('ts_missing_note', BoundaryOracle(raw, 'typescript').compare(doc('Content.'), doc('Content.', note))['defects'])
        self.assertFalse(BoundaryOracle(raw.replace(b'class="markdown"', b'class="related"'), 'typescript')
                         .compare(doc('Content.'), doc('Content.', note))['boundary_known'])


class VerificationTests(unittest.TestCase):
    kind = 'vue_edit_chrome'

    def test_all_removed_tied_routes_must_improve(self):
        old, kept, alternate = map(rule, ('//body', '//main', '//article'))
        routes = [dict(first={'rule': r}, rule=r, steps=8, score=99., severe=0.) for r in (old, kept, alternate)]

        def evidence(i, r):
            defects = {self.kind: [dict(path='/id')]} if r == old or (r == alternate and i == 0) else {}
            return dict(boundary_known=[self.kind], defects=defects, conflicts=[])

        pair = paired_labels(routes, [self.kind], evidence, [0])
        self.assertEqual(len(pair['A']['targets']), 3)
        self.assertEqual(len(pair['B']['targets']), 1)
        self.assertEqual(verify_pair({'verification': [1]}, pair, [self.kind], evidence), 'unconfirmed_tied_route')
        self.assertEqual(verify_pair({'verification': [0]}, pair, [self.kind], evidence), 'verified_benefit')

    def test_training_gate(self):
        rows = [dict(task_id=f't{i % 8}', A=True, B=True) for i in range(40)]
        verified = [('t0', 'verified_benefit'), ('t1', 'verified_benefit')]
        self.assertFalse(qualifies(rows[:-1], verified)[0])
        self.assertFalse(qualifies(rows, verified[:1])[0])
        self.assertFalse(qualifies(rows, verified + [('t2', 'new_defect')])[0])
        self.assertTrue(qualifies(rows, verified)[0])


if __name__ == '__main__':
    unittest.main()
