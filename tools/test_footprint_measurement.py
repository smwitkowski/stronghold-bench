"""Offline classification checks for the real-game footprint probe."""
import unittest

import real_smoke


def sample(gap, after=None, baseline=None, observed=True):
    return {"gap": gap, "baseline": baseline, "after": after, "observed": observed}


class FootprintClassificationTest(unittest.TestCase):
    def test_first_allowed_is_a_sample_not_an_interpolated_boundary(self):
        result = real_smoke.classify_footprint_samples([
            sample(0, "blocked"), sample(4, "blocked"), sample(12), sample(24),
        ])
        self.assertEqual(result["first_allowed_gap"], 12)
        self.assertFalse(result["uncertain"])

    def test_all_refused_and_all_allowed(self):
        refused = real_smoke.classify_footprint_samples([sample(0, "blocked"), sample(8, "blocked")])
        allowed = real_smoke.classify_footprint_samples([sample(0), sample(8)])
        self.assertIsNone(refused["first_allowed_gap"])
        self.assertEqual(allowed["first_allowed_gap"], 0)

    def test_baseline_refused_is_not_an_eligible_allowed_result(self):
        result = real_smoke.classify_footprint_samples([
            sample(0, baseline="terrain"), sample(4, "blocked"), sample(8),
        ])
        self.assertEqual(result["first_allowed_gap"], 8)
        self.assertTrue(result["uncertain"])

    def test_unobserved_is_not_an_allowed_result(self):
        result = real_smoke.classify_footprint_samples([
            sample(0, observed=False), sample(4, "blocked"), sample(8),
        ])
        self.assertEqual(result["first_allowed_gap"], 8)
        self.assertTrue(result["uncertain"])

    def test_nonmonotonic_samples_are_uncertain(self):
        result = real_smoke.classify_footprint_samples([
            sample(0, "blocked"), sample(4), sample(8, "blocked"), sample(12),
        ])
        self.assertEqual(result["first_allowed_gap"], 4)
        self.assertTrue(result["uncertain"])
        self.assertEqual(result["flips"], [(0, 4), (4, 8), (8, 12)])
        self.assertEqual(result["reason_codes"], ["blocked"])

    def test_zero_reason_is_refusal_not_allowed(self):
        result = real_smoke.classify_footprint_samples([
            sample(0, 0), sample(4),
        ])
        self.assertEqual(result["first_allowed_gap"], 4)
        self.assertEqual(result["reason_codes"], ["0"])
        self.assertEqual(result["flips"], [(0, 4)])

    def test_no_eligible_samples(self):
        result = real_smoke.classify_footprint_samples([
            sample(0, baseline="terrain"), sample(4, observed=False),
        ])
        self.assertIsNone(result["first_allowed_gap"])
        self.assertTrue(result["uncertain"])


if __name__ == "__main__":
    unittest.main()
