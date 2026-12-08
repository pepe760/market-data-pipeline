"""Cash-merger boundaries must not erase pre-halt gaps or admit later bars."""
import unittest

import pipeline as p
from test_source_recovery import Frame, GOOD, collect_history


class DecemberRetirementTests(unittest.TestCase):
    sessions = ['2026-11-30', '2026-12-01', '2026-12-02',
                '2026-12-03', '2026-12-04', '2026-12-07']

    def archive(self, ticker, days):
        rows = {}
        for day in days:
            row = p.price_row(ticker, day, GOOD, '2026-12-02T17:53:34+00:00')
            row['recovery_batch'] = '20261202T175334Z-0123456789ab'
            rows[ticker, day] = row
        return rows

    def test_retired_window_recovers_only_final_regular_sessions(self):
        for ticker in ['AES', 'TECH']:
            with self.subTest(ticker=ticker):
                archive = self.archive(ticker, self.sessions[:2])
                # Finite post-halt Yahoo responses are not valid live anchors.
                frames = [Frame([('2026-12-04', GOOD)])] * 2
                status, quality, rows, _ = collect_history(
                    frames, [ticker], self.sessions, archive)
                self.assertEqual(status, 'COMPLETE')
                check = quality['checks'][0]
                self.assertEqual(check['retired_after'], '2026-12-01')
                self.assertEqual(check['recovered_sessions'], self.sessions[:2])
                self.assertEqual([r['session'] for r in rows], self.sessions[:2])
                self.assertTrue(all(r['available_at'] == '2026-12-02T17:53:34+00:00'
                                    and r['pit_status'] == 'NOT_CERTIFIED'
                                    and r['recovery'] == 'VERIFIED_PRIOR_BATCH'
                                    and r['recovery_batch'] == '20261202T175334Z-0123456789ab'
                                    for r in rows))

    def test_pre_halt_gap_remains_partial_without_archive(self):
        for ticker in ['AES', 'TECH']:
            with self.subTest(ticker=ticker):
                status, quality, rows, _ = collect_history(
                    [Frame([]), Frame([])], [ticker], self.sessions)
                self.assertEqual(status, 'PARTIAL')
                self.assertEqual(quality['checks'][0]['missing_sessions'], self.sessions[:2])
                self.assertEqual(rows, [])
                self.assertEqual(p.run_result(status)[0], 2)

    def test_one_missing_pre_halt_bar_cannot_be_waived_by_retirement(self):
        for ticker in ['AES', 'TECH']:
            with self.subTest(ticker=ticker):
                status, quality, rows, _ = collect_history(
                    [Frame([]), Frame([])], [ticker], self.sessions,
                    self.archive(ticker, self.sessions[:1]))
                self.assertEqual(status, 'PARTIAL')
                self.assertEqual(quality['checks'][0]['missing_sessions'], ['2026-12-01'])
                self.assertEqual([r['session'] for r in rows], ['2026-11-30'])

    def test_post_halt_only_window_does_not_request_vendor_prices(self):
        status, quality, rows, vendor = collect_history(
            [], ['AES', 'TECH'], self.sessions[2:])
        self.assertEqual(status, 'COMPLETE')
        self.assertEqual(rows, [])
        self.assertEqual([c['status'] for c in quality['checks']],
                         ['NOT_EXPECTED_RETIRED'] * 2)
        vendor.Ticker.assert_not_called()

    def test_unrelated_active_ticker_still_requires_every_session(self):
        status, quality, rows, _ = collect_history(
            [Frame([('2026-12-01', GOOD)])] * 2,
            ['AAPL'], ['2026-12-01', '2026-12-02'])
        self.assertEqual(status, 'PARTIAL')
        self.assertEqual(quality['checks'][0]['missing_sessions'], ['2026-12-02'])
        self.assertNotIn('retired_after', quality['checks'][0])
        self.assertEqual(len(rows), 1)
