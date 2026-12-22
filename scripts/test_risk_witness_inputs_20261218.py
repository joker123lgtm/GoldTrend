"""V7.0 R03, 20261218. Synthetic tests only; no installed accounts or archive needed."""
from datetime import datetime
import json
import unittest
from unittest.mock import Mock

import risk_witness_inputs_20261218 as witness


class WitnessInputsTests(unittest.TestCase):
    def test_byte_pin(self):
        f = Mock()
        f.name = 'fake.json'
        f.read_bytes.return_value = b'{"vol":1}'
        digest = witness.sha256(b'{"vol":1}').hexdigest()
        self.assertEqual(witness.pinned(f,digest),b'{"vol":1}')
        f.read_bytes.return_value += b'\n'
        with self.assertRaises(ValueError):
            witness.pinned(f,digest)

    def test_local_receipt_time(self):
        start = datetime.fromisoformat('2020-01-03T18:45:00+08:00')
        witness.stamp('2020-01-03T18:45:01+08:00',start)
        for bad in ('2020-01-03T18:44:59+08:00','2020-01-04T18:45:01+08:00',
                    '2020-01-03T18:45:01','2020-01-03T18:45:01+09:00'):
            with self.subTest(received=bad), self.assertRaises(ValueError):
                witness.stamp(bad,start)

    def test_fomc_requires_original_anchor(self):
        template = (b'<rss><channel><item><title>Federal Reserve issues FOMC statement</title>'
                    b'<pubDate>%s</pubDate></item></channel></rss>')
        seen = datetime.fromisoformat('2026-12-18T18:45:00+08:00')
        original = b'Wed, 9 Dec 2026 19:00:00 GMT'
        self.assertEqual(witness.fomc(template % original,seen),'2026-12-10T03:00:00+08:00')
        for bad in (b'Tue, 8 Dec 2026 19:00:00 GMT',b'Thu, 10 Dec 2026 19:00:00 GMT',
                    b'Fri, 18 Dec 2026 19:00:00 GMT'):
            with self.subTest(date=bad), self.assertRaises(ValueError):
                witness.fomc(template % bad,seen)

    def test_dividend_amount_and_pay_date(self):
        sample = ('511260 除息日 折算日<tr><td>2026年</td><td>2026-12-22</td>'
                  '<td>2026-12-22</td><td>每10份派现金20.3810元</td><td>2026-12-23</td></tr>')
        result = witness.actions(sample.encode(),'511260')
        self.assertEqual(result,{'2026-12-22':{'pay':'2026-12-23','amount':2.0381}})
        with self.assertRaises(ValueError):
            witness.actions(sample.replace('2026-12-23','2026-12-21').encode(),'511260')
        with self.assertRaises(ValueError):
            witness.actions(sample.replace('511260','513100').encode(),'513100')
        with self.assertRaises(ValueError):
            witness.actions(sample.replace('20.3810','unknown').encode(),'511260')

    def test_dual_quotes_and_scale(self):
        days = ['2026-12-17','2026-12-18']
        left = [dict(day=d,open=1.,high=1.02,low=.98,close=1.01,volume=100025) for d in days]
        right = [[d,1.,1.01,1.02,.98,1000] for d in days]
        def quote(prior=1.01):
            return witness.quote(json.dumps(left),json.dumps({'data':{'sz159985':{'day':right}}}),
                                 '159985',days,prior)
        row, gaps = quote()
        self.assertEqual(row,(1.,1.01,100025))
        self.assertEqual(gaps,dict(share_gap=25,ohlc_gap=0))
        with self.assertRaises(ValueError):
            quote(1.02)
        right[-1][-1] = 1800
        with self.assertRaises(ValueError):
            quote()
        right[-1][-1] = 1000
        right[-1][2] = 1.013
        with self.assertRaises(ValueError):
            quote()
        right[-1][2] = 1.01
        right[-1][0] = days[0]
        with self.assertRaises(ValueError):
            quote()


if __name__ == '__main__':
    unittest.main()
