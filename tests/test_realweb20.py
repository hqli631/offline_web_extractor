import unittest

from tools.realweb20_routes import choose_short_route, is_eligible_pair


class RoutePreferenceTests(unittest.TestCase):
    def test_short_route_requires_quality_and_safety_parity(self):
        short = dict(steps=5, score=91.8, severe=0.0, success=True,
                     unsafe_publications=0, coverage=0.96)
        long = dict(steps=8, score=92.0, severe=0.0, success=True,
                    unsafe_publications=0, coverage=0.96)
        self.assertTrue(is_eligible_pair(short, long, tolerance=0.25))
        self.assertIs(choose_short_route([long, short], tolerance=0.25), short)

    def test_quality_loss_outside_margin_is_rejected(self):
        short = dict(steps=5, score=91.7, severe=0.0, success=True,
                     unsafe_publications=0, coverage=0.96)
        long = dict(steps=8, score=92.0, severe=0.0, success=True,
                    unsafe_publications=0, coverage=0.96)
        self.assertFalse(is_eligible_pair(short, long, tolerance=0.25))
        self.assertIs(choose_short_route([long, short], tolerance=0.25), long)

    def test_severe_defect_or_unsafe_publish_blocks_efficiency_label(self):
        safe = dict(steps=8, score=92.0, severe=0.0, success=True,
                    unsafe_publications=0, coverage=0.96)
        severe_short = dict(steps=5, score=92.1, severe=0.01, success=True,
                            unsafe_publications=0, coverage=0.96)
        unsafe_short = dict(steps=5, score=92.1, severe=0.0, success=True,
                            unsafe_publications=1, coverage=0.96)
        self.assertFalse(is_eligible_pair(severe_short, safe, tolerance=0.25))
        self.assertFalse(is_eligible_pair(unsafe_short, safe, tolerance=0.25))


if __name__ == "__main__":
    unittest.main()
