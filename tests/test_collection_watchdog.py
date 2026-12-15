import unittest, tempfile, json, hashlib
from pathlib import Path
import collection_watchdog as w
from broad_collect import forward_greeks
class GuardTests(unittest.TestCase):
    hour=w.stamp('2026-12-15T12:00:00Z')
    def test_wrong_hour_and_partial(self):
        q=dict(lane='crypto_options',status='COMPLETE',created_at='2026-12-15T12:01:00Z',contracts=3600,underlying_assets=list(range(7)))
        self.assertTrue(w.options_ok(q,self.hour))
        self.assertFalse(w.options_ok(q,self.hour+w.timedelta(hours=1)))
        self.assertFalse(w.options_ok(dict(q,status='PARTIAL'),self.hour))
    def test_running_and_limits(self):
        r=dict(created_at=self.hour.isoformat(),event='workflow_dispatch',status='completed')
        self.assertEqual(w.decision([r],self.hour),'REQUEST')
        self.assertEqual(w.decision([r,r],self.hour),'LIMIT')
        self.assertEqual(w.decision([dict(r,status='queued')],self.hour),'RUNNING')
    def test_receipts(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)
            (p/'quality.json').write_bytes(b'{}')
            m=json.dumps(dict(run_id=p.name,files={'quality.json':hashlib.sha256(b'{}').hexdigest()})).encode()
            (p/'manifest.json').write_bytes(m)
            (p/'COMMITTED.json').write_text(json.dumps(dict(manifest_sha256=hashlib.sha256(m).hexdigest())))
            self.assertEqual(w.verified(p),{})
            (p/'quality.json').write_bytes(b'{"status":"COMPLETE"}')
            with self.assertRaises(ValueError):w.verified(p)
    def test_spot_count_and_shard(self):
        q=dict(status='COMPLETE',date='2026-12-14',qualified_symbols=299,already_complete=0)
        self.assertFalse(w.spot_ok(q,q['date']))
        self.assertTrue(w.spot_ok(dict(q,already_complete=1),q['date']))
        self.assertFalse(w.stock_ok({},q['date']))
        s=dict(grid_last_session=q['date'],attempted=230,configured_symbols=230,capture={'unattempted':0},bars=400,already_complete=0)
        self.assertTrue(w.stock_ok(s,q['date']))
        self.assertFalse(w.stock_ok(s,'2026-12-15'))
    def test_model_separate(self):
        r=dict(underlying_price=100,strike=100,mark_iv_vendor_percent=20,option_type='call',observed_at=self.hour.isoformat(),expiry_timestamp_ms=(self.hour.timestamp()+365*86400)*1000,flags=[])
        c=forward_greeks(r)
        self.assertAlmostEqual(c['delta_forward'],0.539827837)
        self.assertAlmostEqual(c['delta_forward']-forward_greeks(dict(r,option_type='put'))['delta_forward'],1)
        self.assertIsNone(forward_greeks(dict(r,mark_iv_vendor_percent=None)))
