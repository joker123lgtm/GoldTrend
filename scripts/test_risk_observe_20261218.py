"""R03 local witness integrity and time bounds, using synthetic receipts only."""
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import risk_observe_20261218 as ro


class ObserveTests(unittest.TestCase):
    def setUp(self):
        self.early = ro.DEADLINE-timedelta(days=2)
        self.data = {'inputs': {'evidence': {'batches': [{'last_received':self.early.isoformat()}]}}}

    def test_strict_deadline(self):
        for stamp in (self.early-timedelta(seconds=1), ro.DEADLINE,
                      ro.DEADLINE+timedelta(hours=1), self.early.replace(tzinfo=None)):
            with self.assertRaises(ValueError):
                ro.encode(self.data,stamp)
        ro.encode(self.data,ro.DEADLINE-timedelta(microseconds=1))

    def test_one_record_and_later_verification(self):
        with TemporaryDirectory() as tmp, patch.object(ro,'datetime',wraps=ro.datetime) as clock:
            clock.now.return_value = self.early
            dest = Path(tmp)/'session'
            first = ro.record(dest,self.data)
            clock.now.return_value = ro.DEADLINE+timedelta(days=1)
            self.assertEqual(ro.record(dest,self.data),first)
            with self.assertRaises(ValueError):
                ro.record(dest,dict(self.data,changed=True))
            self.assertEqual(ro.record(dest,self.data),first)
            (dest/'pair.sha256').write_bytes(b'bad')
            with self.assertRaises(ValueError):
                ro.record(dest,self.data)
            self.assertEqual((dest/'pair.sha256').read_bytes(),b'bad')

    def test_no_late_creation(self):
        with TemporaryDirectory() as tmp, patch.object(ro,'datetime',wraps=ro.datetime) as clock:
            clock.now.return_value = ro.DEADLINE
            dest = Path(tmp)/'session'
            with self.assertRaises(ValueError):
                ro.record(dest,self.data)
            self.assertFalse(dest.exists())
