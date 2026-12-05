import unittest
from copy import deepcopy
from unittest.mock import patch
from src.webextractor.cluster_reward_v2 import document_quality, reward, quality, make_task
from src.webextractor.cluster_episode import execute_page


def value(q, **changes):
    args=dict(published=q['success'],steps=5,output_tokens=150,invalid=0,regressions=0)
    args.update(changes)
    return reward(q,**args)['value']


class RewardV2Tests(unittest.TestCase):
    def setUp(self):
        self.gold=make_task(0,'offline-unit')['expected'][0]

    def test_heading_list_and_note_attributes_reject(self):
        for index,key,val in [(1,'heading_level',3),(3,'list_type','ul'),(3,'depth',1),
                              (3,'ordinal',9),(6,'footnote_label','[2]')]:
            with self.subTest(field=key):
                pred=deepcopy(self.gold);pred['blocks'][index][key]=val
                q=document_quality(pred,self.gold)
                self.assertFalse(q['success']);self.assertEqual(q['dimensions']['structure'],0)
                self.assertLess(value(q),value(document_quality(self.gold,self.gold)))

    def test_ids_are_provenance_not_semantic_attributes(self):
        pred=deepcopy(self.gold)
        for b in pred['blocks']:b.update(source_id='changed',ref='other',xpath='/different')
        self.assertTrue(document_quality(pred,self.gold)['success'])

    def test_duplicate_occurrence_precision_and_missing_duplicate_recall(self):
        pred=deepcopy(self.gold);pred['blocks'].append(deepcopy(pred['blocks'][1]))
        q=document_quality(pred,self.gold)
        self.assertEqual(q['diagnostics']['excess_occurrences'],1)
        self.assertAlmostEqual(q['dimensions']['cleanliness'],7/8)
        repeated=deepcopy(self.gold);repeated['blocks'].append(deepcopy(repeated['blocks'][1]))
        self.assertAlmostEqual(document_quality(self.gold,repeated)['dimensions']['completeness'],7/8)
        self.assertTrue(document_quality(repeated,repeated)['success'])

    def test_actual_multiline_indent_is_not_whitespace_normalized(self):
        pred=deepcopy(self.gold);code=pred['blocks'][5]['text']
        self.assertEqual(len(code.splitlines()),3);self.assertIn(chr(10)+'        return',code)
        pred['blocks'][5]['text']=chr(10).join(x.lstrip() for x in code.splitlines())
        q=document_quality(pred,self.gold)
        self.assertEqual(q['dimensions']['format'],0);self.assertFalse(q['success'])

    def test_empty_delete_noise_reorder_and_title_lose_even_at_zero_cost(self):
        good=document_quality(self.gold,self.gold);floor=value(good,steps=100000,output_tokens=10000000)
        cases=[]
        pred=deepcopy(self.gold);pred['blocks']=[];cases.append(pred)
        pred=deepcopy(self.gold);pred['blocks']=pred['blocks'][:1];cases.append(pred)
        pred=deepcopy(self.gold);pred['blocks'].append(dict(kind='paragraph',text='Advertisement'));cases.append(pred)
        pred=deepcopy(self.gold);pred['blocks'][1],pred['blocks'][3]=pred['blocks'][3],pred['blocks'][1];cases.append(pred)
        pred=deepcopy(self.gold);pred['title']='Wrong';cases.append(pred)
        for pred in cases:
            q=document_quality(pred,self.gold);self.assertFalse(q['success'])
            self.assertLess(value(q,steps=0,output_tokens=0),floor)
            self.assertLess(value(q,published=True,steps=0,output_tokens=0),floor)

    def test_runtime_multimatch_and_cost_counts_fail_closed(self):
        for kw in (dict(match_count=0),dict(match_count=2),dict(runtime_error=True)):
            q=document_quality(self.gold,self.gold,**kw);self.assertFalse(q['success'])
        q=document_quality(self.gold,self.gold)
        for key in ('steps','output_tokens','invalid','regressions'):
            for bad in (-1,True,1.5):
                with self.assertRaises(ValueError):value(q,**{key:bad})
        for key in ('invalid','regressions'):
            self.assertLess(value(q,**{key:1}),value(q))
        self.assertLess(value(q,steps=6),value(q));self.assertLess(value(q,output_tokens=200),value(q))

    def test_independent_gold_is_not_created_by_extractor(self):
        with patch('src.webextractor.cluster_reward_v2.execute_page',side_effect=AssertionError('No extraction to label')):
            t=make_task(0,'offline-unit')
        self.assertEqual(len(t['pages']),6);self.assertEqual(len(t['expected']),6)

    def test_new_html_fixture_roundtrip_two_layouts(self):
        for i in range(2):
            t=make_task(i,'closeout-development')
            self.assertTrue(quality(t,t['rule'],range(6))['success'])

    def test_failure_results_and_cluster_robustness(self):
        t=make_task(0,'offline-unit')
        for rule in (None,dict(version=1,container_xpath='//missing',exclude_xpaths=[]),
                     dict(version=1,container_xpath='//p',exclude_xpaths=[]),
                     dict(version=1,container_xpath='//main',exclude_xpaths=['.//p'])):
            self.assertFalse(quality(t,rule,[0])['success'])
        good=dict(status='ok',extraction=self.gold,match_count=1)
        bad=dict(status='runtime_error',extraction={},match_count=0)
        with patch('src.webextractor.cluster_reward_v2.execute_page',side_effect=[good,bad]):
            q=quality(t,t['rule'],[0,1])
        self.assertEqual(q['robustness'],.5);self.assertFalse(q['success']);self.assertEqual(q['runtime_error'],1)

    def test_invalid_reference_or_metrics_rejected(self):
        with self.assertRaises(ValueError):document_quality(self.gold,dict(title='',blocks=[]))
        q=document_quality(self.gold,self.gold);q['dimensions']['structure']=float('nan')
        with self.assertRaises(ValueError):value(q)
        q=document_quality(self.gold,self.gold);q['multiple']=1
        with self.assertRaises(ValueError):value(q)


if __name__=='__main__':unittest.main()
