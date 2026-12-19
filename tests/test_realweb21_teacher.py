import unittest
from tools.realweb21_teacher import probabilities


def route(steps=5,q=99.,success=True,severe=0.,coverage=1.,unsafe=False):
    return dict(steps=steps,quality=q,success=success,severe=severe,coverage=coverage,
                unsafe=unsafe,invalid=0,observed=True)


class DistributionTests(unittest.TestCase):
    def test_short_same_quality_preferred(self):
        p=probabilities([route(5),route(8)])
        self.assertGreater(p[0],p[1]);self.assertAlmostEqual(sum(p),1.)

    def test_early_reject_not_efficiency(self):
        self.assertEqual(probabilities([route(1,success=False),route(5)]),[0.,1.])

    def test_quality_precedes_length(self):
        self.assertEqual(probabilities([route(5,q=90),route(8,q=99)]),[0.,1.])

    def test_unsafe_route_zero(self):
        self.assertEqual(probabilities([route(1,unsafe=True),route(5)]),[0.,1.])

    def test_no_observed_route(self):
        self.assertIsNone(probabilities([None]))

    def test_soft_targets_for_ties(self):
        self.assertEqual(probabilities([route(),route()]),[.5,.5])


if __name__=='__main__':unittest.main()
