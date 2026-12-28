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
    def test_derivatives_reserve_timing(self):
        for minute, due in [(3, False), (4, True), (7, True), (20, True)]:
            t = self.hour.replace(minute=minute, second=59)
            self.assertEqual(w.market5_retry_due(t,t),due)
        self.assertFalse(w.market5_retry_due(self.hour.replace(minute=58),self.hour+w.timedelta(hours=1)))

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
        s=dict(grid_last_session=q['date'],attempted=230,configured_symbols=230,capture={'unattempted':0,'capture_status':'CAPTURED_WITH_DATA_GAPS'},bars=400,already_complete=0)
        self.assertTrue(w.stock_ok(s,q['date']))
        self.assertFalse(w.stock_ok(dict(s,capture={'unattempted':0,'capture_status':'CAPTURE_FAILED'}),q['date']))
        self.assertFalse(w.stock_ok(s,'2026-12-15'))
        s['last_sample_session']=s.pop('grid_last_session')
        self.assertTrue(w.stock_ok(s,q['date']))
        self.assertFalse(w.stock_ok(s,'2026-12-15'))
    def test_model_separate(self):
        r=dict(underlying_price=100,strike=100,mark_iv_vendor_percent=20,option_type='call',observed_at=self.hour.isoformat(),expiry_timestamp_ms=(self.hour.timestamp()+365*86400)*1000,flags=[])
        c=forward_greeks(r)
        self.assertAlmostEqual(c['delta_forward'],0.539827837)
        self.assertAlmostEqual(c['delta_forward']-forward_greeks(dict(r,option_type='put'))['delta_forward'],1)
        self.assertIsNone(forward_greeks(dict(r,mark_iv_vendor_percent=None)))
    def test_reconstructed_range(self):
        daily={'High':102,'Low':98,'Open':103,'Close':100,'Adj Close':99,'Volume':202}
        quote=dict(open=[103,101,100],high=[104,102,100],low=[98,97,100],close=[101,100,100],volume=[90,110,0])
        result=dict(meta=dict(symbol='X',dataGranularity='15m'),timestamp=[0,900,1800],indicators={'quote':[quote]})
        def run():
            return w.pipeline.reconstruct_range('X','X','2026-12-15',daily,{'chart':{'result':[result]}},0,1800,self.hour.isoformat())
        out=run()
        self.assertEqual(out['values'],dict(daily,High=104,Low=97))
        self.assertEqual(out['original_daily_range'],[98,102])
        quote['open'][0]=102
        with self.assertRaises(ValueError):run()
        quote['open'][0]=103
        result['timestamp'][1]=800
        with self.assertRaises(ValueError):run()

class IncidentTests(unittest.TestCase):
    def test_once_until_verified_recovery(self):
        first={'core':'RETRY_LIMIT'}
        active,new=w.transition({}, {'core'},first,{'core'})
        self.assertEqual(new,['core'])
        for checks,failed,pending in [({'core'},first,{'core'}),(set(),{},set()),({'core'},{},{'core'})]:
            active,new=w.transition(active,checks,failed,pending)
            self.assertEqual((active,new),(first,[]))
        self.assertEqual(w.transition(active,{'core'},{'core':'VERIFY_ValueError'},set())[1],['core'])
        active,new=w.transition(active,{'core'},{},set())
        self.assertEqual(active,{})
        self.assertEqual(w.transition(active,{'core'},first,set())[1],['core'])

    def test_lunch_page_needs_new_snapshot_after_reopen_grace(self):
        x = dict(generated_at='2026-12-28T05:08:43Z', markets=[{'market':'HK'}])
        self.assertFalse(w.page_due(x,w.stamp('2026-12-28T05:30:00Z')))
        self.assertTrue(w.page_due(x,w.stamp('2026-12-28T06:08:35Z')))
        x['generated_at']='2026-12-28T05:41:00Z'
        self.assertFalse(w.page_due(x,w.stamp('2026-12-28T06:08:35Z')))

    def test_page_age_independent_of_sparse_quote(self):
        x=dict(generated_at='2026-12-16T00:00:00Z')
        self.assertFalse(w.page_due(x,w.stamp('2026-12-16T00:45:00Z')))
        self.assertTrue(w.page_due(x,w.stamp('2026-12-16T01:31:00Z')))

class CoverageTests(unittest.TestCase):
    def test_subset_does_not_realert(self):
        prev={'quote_coverage':'ETF,US'}
        active,new=w.transition(prev,{'quote_coverage'},{'quote_coverage':'US'},set())
        self.assertEqual((active,new),(prev,[]))
        self.assertEqual(w.transition(active,set(),{'quote_coverage':'US,FX'},set())[1],['quote_coverage'])

    def test_recovery(self):
        state={}
        for fresh,expected in [(30,0),(95,1),(60,0),(97,1),(92,2)]:
            issue=w.coverage_issue([dict(market='US',target=100,fresh=fresh)],state)
            self.assertEqual(issue,'US' if fresh<50 else None)
            self.assertEqual(state['healthy_quotes'],expected)

    def test_recovery_needs_two_distinct_snapshots(self):
        state={}
        group=[dict(market='FX',target=12,fresh=12)]
        for at in ['2026-12-25T15:00:00Z','2026-12-25T15:00:00+00:00']:
            self.assertIsNone(w.coverage_issue(group,state,at))
            self.assertEqual(state['healthy_quotes'],1)
        with self.assertRaises(ValueError):
            w.coverage_issue(group,state,'2026-12-25T14:30:00Z')
        self.assertIsNone(w.coverage_issue(group,state,'2026-12-25T15:30:00Z'))
        self.assertEqual(state['healthy_quotes'],2)

    def test_snapshot_history_same_gap_stays_open_without_repeat(self):
        previous={'snapshot_history':'2026-12-25T23:00:00+00:00'}
        checked=set(previous)
        self.assertEqual(w.transition(previous,checked,previous,set()),(previous,[]))
        self.assertEqual(w.transition(previous,checked,{},set()),({},[]))
