import unittest
from datetime import datetime,timedelta,timezone
from pathlib import Path
import collection_watchdog as w


class ExchangeHours(unittest.TestCase):
    start=datetime(2026,12,27,11,0,tzinfo=timezone.utc)

    def receipt(self,hour=0):
        t=self.start+timedelta(hours=hour,minutes=2)
        return dict(lane='crypto_options_ccxt',scope='BTC_ETH_PAIRED_NEAR_ATM_SAMPLE',
                    status='COMPLETE',schema_version=1,contracts=12,valid_contracts=12,target=12,
                    started_at=t.isoformat(),created_at=(t+timedelta(seconds=12)).isoformat())

    def test_reject_model_chain_partial_stale_or_mixed(self):
        r=self.receipt()
        self.assertEqual(w.ccxt_hour(r),self.start)
        for change in (dict(lane='crypto_options'),dict(scope=None),dict(status='PARTIAL'),dict(valid_contracts=11),
                       dict(created_at=None),dict(started_at='2026-12-27T10:59:59Z'),dict(created_at='2026-12-27T11:01:59Z')):
            self.assertIsNone(w.ccxt_hour(dict(r,**change)))

    def test_cutover_grace_and_gap(self):
        s={}
        self.assertTrue(w.reconcile_ccxt(s,[self.receipt()],self.start+timedelta(minutes=5)))
        self.assertFalse(w.reconcile_ccxt(s,[],self.start+timedelta(hours=2,minutes=9)))
        self.assertFalse(s['ccxt_missing_hours'])
        self.assertTrue(w.reconcile_ccxt(s,[self.receipt(2)],self.start+timedelta(hours=2,minutes=10)))
        self.assertEqual(s['ccxt_missing_hours'],[(self.start+timedelta(hours=1)).isoformat()])
        w.reconcile_ccxt(s,[self.receipt(1)],self.start+timedelta(hours=2,minutes=12))
        self.assertFalse(s['ccxt_missing_hours'])

    def test_old_gaps_and_dedup(self):
        s={'ccxt_monitor_start':self.start.isoformat()}
        rows=[self.receipt(i) for i in range(3,27)]
        self.assertTrue(w.reconcile_ccxt(s,rows*2,self.start+timedelta(hours=26,minutes=10)))
        self.assertEqual(len(s['ccxt_verified_hours']),24)
        self.assertEqual(s['ccxt_missing_hours'],[(self.start+timedelta(hours=2)).isoformat()])
        w.reconcile_ccxt(s,[],self.start+timedelta(hours=27,minutes=12))
        self.assertFalse(s['ccxt_missing_hours'])

    def test_enabled_only_in_private_guard(self):
        path=Path(__file__).resolve().parents[1]/'.github/workflows/collection_watchdog.yml'
        self.assertIn('BROAD_CRYPTO_CCXT_ENABLED: ${{ vars.BROAD_CRYPTO_CCXT_ENABLED }}',path.read_text())
