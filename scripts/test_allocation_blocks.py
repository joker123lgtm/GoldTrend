"""GoldTrend V7.0 A01, 20261215. Synthetic paired resampling checks."""
import math
import random
import unittest

from allocation_blocks import intervals
from premium_blocks import intervals as n01


class AllocationIntervals(unittest.TestCase):
    paths = {
        "base": [10, 11, 13, 12, 9, 11, 11, 10],
        "W": [100, 96, 92, 94, 116, 115, 114, 125],
        "P": [100, 108, 94, 99, 103, 120, 115, 119],
    }

    def test_paired_cagr_with_wrap_tail_and_three_references(self):
        pairs = [("W", "base"), ("P", "W"), ("base", "P")]
        years = 2.3
        actual = intervals(self.paths, years, pairs, reps=241, seed=17, blocks=(1, 3, 7))
        for length in (1, 3, 7):
            rng = random.Random(17)
            draws = {pair: [] for pair in pairs}
            for _ in range(241):
                indices = []
                while len(indices) < 7:
                    start = rng.randrange(7)
                    indices.extend((start + j) % 7 for j in range(length))
                gains = {}
                for name, path in self.paths.items():
                    gross = math.prod(path[i + 1] / path[i] for i in indices[:7])
                    gains[name] = gross ** (1 / years) - 1
                for a, b in pairs:
                    draws[a, b].append(gains[a] - gains[b])
            for (a, b), sample in draws.items():
                sample.sort()
                lo, hi = actual[str(length)][a + "-" + b]
                # 240 steps place 0.025 / 3 precisely at step 2.
                self.assertAlmostEqual(lo, sample[2], places=13)
                self.assertAlmostEqual(hi, sample[-3], places=13)

    def test_matches_two_candidate_n01(self):
        opts = dict(years=1.4, blocks=(2, 3, 7), reps=250, seed=7)
        old = n01(self.paths, **opts)
        new = intervals(self.paths, pairs=[("W", "base"), ("P", "base")], **opts)
        for b, values in old.items():
            self.assertEqual(new[b], {k + "-base": v for k, v in values.items()})

    def test_equal_paths_and_reproducibility(self):
        state = random.getstate()
        paths = dict(self.paths, clone=self.paths["P"].copy())
        pairs = [("W", "P"), ("P", "clone")]
        both = intervals(paths, 1, pairs, reps=51, blocks=(1, 2))
        single = intervals(paths, 1, reversed(pairs), reps=51, blocks=(2,))
        self.assertEqual(random.getstate(), state)
        self.assertEqual(both["2"], single["2"])
        self.assertEqual(single["2"]["P-clone"], [0.0, 0.0])

    def test_single_full_block(self):
        bounds = intervals(self.paths, 2, [("P", "W")], reps=10, blocks=(7,))
        for endpoint in bounds["7"]["P-W"]:
            self.assertAlmostEqual(endpoint, math.sqrt(1.19) - math.sqrt(1.25))

    def test_rejects_bad_paths_pairs_and_parameters(self):
        defaults = dict(years=1, pairs=[("W", "P")], blocks=(2,))
        for bad in ([], [1] * 7, [1] * 7 + [0], [1] * 7 + [math.nan]):
            with self.assertRaises(ValueError):
                intervals(dict(self.paths, P=bad), **defaults)
        for bad in (dict(years=0), dict(reps=1), dict(blocks=(8,)), dict(pairs=[]),
                    dict(pairs=[("W", "unknown")]), dict(pairs=[("W", "P")] * 2)):
            with self.assertRaises(ValueError):
                intervals(self.paths, **(defaults | bad))


if __name__ == "__main__":
    unittest.main()
