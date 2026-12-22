"""Synthetic checks of the four fixed combinations in R05."""
import unittest

from risk_channels_20261218 import combine, effect


class TestChannels(unittest.TestCase):
    def test_input_pair(self):
        old,new = [.1,.2], [.3,.4]
        self.assertEqual(combine('G',old,new),[.3,.2])
        self.assertEqual(combine('N',old,new),[.1,.4])
        with self.assertRaises(ValueError):
            combine('K',old,new)
        self.assertEqual(old,[.1,.2])

    def test_interaction_split(self):
        row = effect(.1,.11,.08,.13)
        self.assertAlmostEqual(row['interaction'],.04)
        self.assertAlmostEqual(row['gold'],.03)
        self.assertAlmostEqual(row['nas'],0)
        self.assertAlmostEqual(row['gold']+row['nas'],row['joint'])
        self.assertLess(row['nas_margins'][0],0)
        self.assertGreater(row['nas_margins'][1],0)
