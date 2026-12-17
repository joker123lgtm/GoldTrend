"""N01 synthetic tests. All paths are generated in memory."""
import math
import random
import unittest

from premium_blocks import intervals


class PairedIntervals(unittest.TestCase):
    paths = {
        "base": [100, 107, 92, 96, 110, 121, 114, 120],
        "W": [100, 105, 93, 97, 110, 118, 114, 125],
        "P": [100, 103, 97, 100, 103, 120, 114, 119],
    }

    def test_matches_day_by_day_resampling_with_wrap_and_tail(self):
        years = 2.35
        result = intervals(self.paths, years, reps=161, seed=13, blocks=(1, 3, 7))
        for length in (1, 3, 7):
            rng = random.Random(13)
            samples = {"P": [], "W": []}
            for _ in range(161):
                indices = []
                while len(indices) < 7:
                    start = rng.randrange(7)
                    indices.extend((start + j) % 7 for j in range(length))
                gains = {}
                for k, path in self.paths.items():
                    gross = math.prod(path[i + 1] / path[i] for i in indices[:7])
                    gains[k] = gross ** (1 / years) - 1
                for k in samples:
                    samples[k].append(gains[k] - gains["base"])
            for k, sample in samples.items():
                sample.sort()
                low, high = result[str(length)][k]
                # 160 equal percentile steps put 1.25% and 98.75% at 2 and 158.
                self.assertAlmostEqual(low, sample[2], places=13)
                self.assertAlmostEqual(high, sample[158], places=13)

    def test_matches_are_zero_and_seed_is_local(self):
        paths = dict(self.paths, W=self.paths["base"].copy())
        state = random.getstate()
        both = intervals(paths, 1, reps=51, blocks=(2, 3))
        single = intervals(paths, 1, reps=51, blocks=(3,))
        self.assertEqual(random.getstate(), state)
        self.assertEqual(both["3"], single["3"])
        self.assertEqual(single["3"]["W"], [0.0, 0.0])

    def test_full_length_recovers_compounded_gap(self):
        r = intervals(self.paths, 2, reps=8, blocks=(7,))["7"]
        for k, final in (("P", 119), ("W", 125)):
            for endpoint in r[k]:
                self.assertAlmostEqual(endpoint, math.sqrt(final / 100) - math.sqrt(1.2))

    def test_rejects_invalid_paths_and_sampling_parameters(self):
        for bad in ([], [100] * 7, [100] * 7 + [0], [100] * 7 + [math.nan]):
            with self.assertRaises(ValueError):
                intervals(dict(self.paths, W=bad), 1, blocks=(3,))
        for opts in (dict(years=0), dict(blocks=(8,)), dict(reps=1)):
            with self.assertRaises(ValueError):
                intervals(self.paths, **(dict(years=1, blocks=(2,)) | opts))


if __name__ == "__main__":
    unittest.main()
