from datetime import datetime, timezone
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import public_terminal as terminal


class TerminalTests(unittest.TestCase):
    def cash_chart(self, received, session, market="ETF", quote_end=None):
        zone = "Asia/Hong_Kong" if market == "HK" else "America/New_York"
        opened = datetime.fromisoformat(session + ("T01:30:00+00:00" if market == "HK" else "T14:30:00+00:00"))
        quote = min(received, datetime.fromisoformat(session + (quote_end or ("T08:00:00+00:00" if market == "HK" else "T21:00:00+00:00"))))
        payload = {"chart": {"result": [{
            "meta": {"symbol": "TEST", "currency": "HKD" if market == "HK" else "USD",
                     "regularMarketTime": quote.timestamp(), "regularMarketPrice": 101,
                     "exchangeTimezoneName": zone,
                     # Simulate a provider advancing its metadata to the next session.
                     "currentTradingPeriod": {"regular": {"end": received.timestamp()+259200}}},
            "timestamp": [opened.timestamp()],
            "indicators": {"quote": [{"close": [101], "volume": [100]}],
                           "adjclose": [{"adjclose": [100]}]}}]}}
        instrument = {"symbol": "TEST", "market": market, "currency": "USD"}
        with patch.object(terminal, "fetch", return_value=payload), patch.object(terminal, "utc_now", return_value=received):
            return terminal.yahoo_row(instrument, received)

    def test_completed_cash_close_ignores_next_session_metadata(self):
        now = datetime(2026, 11, 20, 22, 31, tzinfo=timezone.utc)
        row = self.cash_chart(now, "2026-11-20")
        self.assertFalse(row["analytics_partial"])
        self.assertEqual(row["analytics_completion_basis"], "XNYS_CLOSE_PLUS_90_MIN")
        self.assertFalse(terminal.missing_cash_close(row, "2026-11-20"))

    def test_cash_close_stays_partial_until_publication_allowance(self):
        now = datetime(2026, 11, 20, 22, 29, tzinfo=timezone.utc)
        row = self.cash_chart(now, "2026-11-20")
        self.assertTrue(row["analytics_partial"])
        self.assertTrue(terminal.missing_cash_close(row, "2026-11-20"))

    def test_current_intraday_daily_bar_is_not_certified_as_close(self):
        now = datetime(2026, 11, 20, 18, tzinfo=timezone.utc)
        row = self.cash_chart(now, "2026-11-20")
        self.assertTrue(row["analytics_partial"])
        self.assertEqual(row["analytics_last_completed_session"], "2026-11-19")

    def test_half_day_uses_actual_exchange_close(self):
        now = datetime(2026, 11, 27, 19, 31, tzinfo=timezone.utc)
        row = self.cash_chart(now, "2026-11-27", quote_end="T18:00:00+00:00")
        self.assertFalse(row["analytics_partial"])
        self.assertEqual(row["analytics_last_completed_session"], "2026-11-27")
        self.assertEqual(row["analytics_session_close"], "2026-11-27T18:00:00+00:00")

    def test_elapsed_time_does_not_upgrade_cached_intraday_quote(self):
        now = datetime(2026, 11, 20, 22, 31, tzinfo=timezone.utc)
        row = self.cash_chart(now, "2026-11-20", quote_end="T15:00:00+00:00")
        self.assertTrue(row["analytics_partial"])
        self.assertFalse(row["analytics_quote_reaches_close"])
        self.assertTrue(terminal.missing_cash_close(row, "2026-11-20"))

    def test_legacy_complete_flag_does_not_certify_preclose_quote(self):
        row = {"market": "US", "price_asof": "2026-11-20T15:00:00+00:00",
               "analytics_asof": "2026-11-20", "analytics_partial": False,
               "series": [{"date": "2026-11-20", "close": 100}]}
        self.assertTrue(terminal.missing_cash_close(row, "2026-11-20"))

    def test_forced_refresh_retains_existing_completed_close_when_source_regresses(self):
        now = datetime(2026, 11, 21, 9, tzinfo=timezone.utc)
        instrument = {"symbol": "2800.HK", "market": "HK", "currency": "HKD"}
        old = dict(terminal.empty_row(instrument), price=25, price_asof="2026-11-20T08:08:00+00:00",
                   analytics_asof="2026-11-20", analytics_partial=False,
                   series=[{"date": "2026-11-20", "close": 25}])
        regressed = dict(old, analytics_asof="2026-11-19",
                         series=[{"date": "2026-11-19", "close": 24}])
        universe = {"instruments": [instrument], "directory_us_available": 5000, "directory_errors": []}
        with tempfile.TemporaryDirectory() as tmp, patch.object(terminal, "fetch", return_value=[]), \
             patch.object(terminal, "assemble_universe", return_value=universe), \
             patch.object(terminal, "yahoo_row", return_value=regressed), \
             patch.object(terminal, "utc_now", return_value=now):
            result = terminal.collect({"markets": [old]}, Path(tmp), max_requests=1,
                                      intraday_budget=0, workers=1, force=True, now=now)
        row = result["markets"][0]
        self.assertEqual(row["analytics_asof"], "2026-11-20")
        self.assertEqual(row["series"], old["series"])
        self.assertTrue(row["fresh"])
        self.assertEqual(row["errors"][0]["error"], "HK_CLOSE_NOT_AVAILABLE")

    def test_cash_holiday_bar_is_rejected(self):
        now = datetime(2026, 11, 26, 22, 31, tzinfo=timezone.utc)
        with self.assertRaisesRegex(terminal.SourceError, "CASH_NON_SESSION_BAR"):
            self.cash_chart(now, "2026-11-26")

    def test_hong_kong_auction_and_publication_allowance(self):
        before = datetime(2026, 11, 20, 9, 39, tzinfo=timezone.utc)
        after = datetime(2026, 11, 20, 9, 41, tzinfo=timezone.utc)
        self.assertTrue(self.cash_chart(before, "2026-11-20", "HK")["analytics_partial"])
        row = self.cash_chart(after, "2026-11-20", "HK")
        self.assertFalse(row["analytics_partial"])
        self.assertEqual(row["analytics_completion_basis"], "XHKG_CLOSE_PLUS_100_MIN")

    def test_rejected_close_records_clocks_and_retains_previous_values(self):
        now = datetime(2026, 11, 21, 2, 30, tzinfo=timezone.utc)
        instrument = {"symbol": "SPY", "market": "ETF", "currency": "USD"}
        old = dict(terminal.empty_row(instrument), price=99, price_asof="2026-11-19T21:00:00+00:00",
                   analytics_asof="2026-11-19", analytics_partial=False,
                   series=[{"date": "2026-11-19", "close": 99}])
        incomplete = dict(old, price=101, price_asof="2026-11-20T21:00:00+00:00",
                          analytics_asof="2026-11-20", analytics_partial=True,
                          analytics_completion_basis="VENDOR_TRADING_PERIOD")
        universe = {"instruments": [instrument], "directory_us_available": 5000, "directory_errors": []}
        with tempfile.TemporaryDirectory() as tmp, patch.object(terminal, "fetch", return_value=[]), \
             patch.object(terminal, "assemble_universe", return_value=universe), \
             patch.object(terminal, "yahoo_row", return_value=incomplete), \
             patch.object(terminal, "utc_now", return_value=now):
            result = terminal.collect({"markets": [old]}, Path(tmp), max_requests=1,
                                      intraday_budget=0, workers=1, now=now)
        row = result["markets"][0]
        self.assertEqual(row["price"], 99)
        self.assertEqual(row["price_asof"], old["price_asof"])
        self.assertEqual(row["errors"][0]["error"], "US_CLOSE_NOT_AVAILABLE")
        self.assertEqual(row["errors"][0]["close_check"]["expected_session"], "2026-11-20")
        self.assertTrue(row["errors"][0]["close_check"]["analytics_partial"])

    def test_returns_sma_and_vol_are_calculated_from_daily_closes(self):
        series=[{"date":str(i),"close":float(i+1)} for i in range(250)]
        returns,sma,vol=terminal.analytics(series,252)
        self.assertAlmostEqual(returns["d20"],250/230-1)
        self.assertAlmostEqual(sma["d200"],150.5)
        self.assertGreater(vol,0)

    def test_short_history_leaves_long_window_metrics_unknown(self):
        returns,sma,vol=terminal.analytics([{"close":10},{"close":11}],252)
        self.assertAlmostEqual(returns["d1"],.1)
        self.assertIsNone(returns["d20"])
        self.assertIsNone(sma["d200"])
        self.assertIsNone(vol)

    def test_stock_chart_alias_and_missing_prices_remain_gaps(self):
        now=datetime(2026,11,4,15,tzinfo=timezone.utc)
        instrument={"symbol":"BRK.B","name":"Berkshire","market":"US","currency":"USD","sector":"Financials"}
        payload={"chart":{"result":[{"meta":{"symbol":"BRK-B","currency":"USD","regularMarketTime":now.timestamp(),
                   "regularMarketPrice":11,"exchangeTimezoneName":"America/New_York"},
                   "timestamp":[now.timestamp()-86400,now.timestamp()],
                   "indicators":{"quote":[{"close":[10,None],"volume":[1,None]}],
                                 "adjclose":[{"adjclose":[9,None]}]}}]}}
        with patch.object(terminal,"fetch",return_value=payload) as call,patch.object(terminal,"utc_now",return_value=now):
            result=terminal.yahoo_row(instrument,now)
        self.assertIn("BRK-B",call.call_args.args[0])
        self.assertEqual(result["series"],[{"date":"2026-11-03","close":9,"volume":1}])
        self.assertEqual(result["price"],11)
        self.assertEqual(result["received_at"],now.isoformat())
        payload["chart"]["result"][0]["meta"]["symbol"]="WRONG"
        with patch.object(terminal,"fetch",return_value=payload),patch.object(terminal,"utc_now",return_value=now):
            with self.assertRaisesRegex(terminal.SourceError,"CHART_SYMBOL_MISMATCH"):
                terminal.yahoo_row(instrument,now)

    def test_source_failure_retains_previous_price_clock_and_series(self):
        now=datetime(2026,11,4,15,tzinfo=timezone.utc)
        instrument={"symbol":"TEST","name":"Test","market":"US","currency":"USD","sector":"Other"}
        old=dict(terminal.empty_row(instrument),price=10,price_asof="2026-11-03T21:00:00+00:00",
                 received_at="2026-11-03T21:01:00+00:00",last_attempt="2026-11-03T21:01:00+00:00",
                 series=[{"date":"2026-11-03","close":10,"volume":100}])
        universe={"asof":now.isoformat(),"instruments":[instrument],"directory_us_available":5000,
                  "directory_errors":[]}
        with tempfile.TemporaryDirectory() as tmp, patch.object(terminal,"fetch",return_value=[]), \
             patch.object(terminal,"assemble_universe",return_value=universe), \
             patch.object(terminal,"yahoo_row",side_effect=terminal.SourceError("HTTP_429")):
            result=terminal.collect({"markets":[old]},Path(tmp),max_requests=1,now=now)
        row=result["markets"][0]
        self.assertEqual(row["price_asof"],old["price_asof"])
        self.assertEqual(row["received_at"],old["received_at"])
        self.assertEqual(row["series"],old["series"])
        self.assertEqual(row["quality"],"SOURCE_ERROR_PREVIOUS_RETAINED")
        self.assertEqual(result["status"],"PARTIAL")

    def test_holidays_early_closes_and_lunch(self):
        for market, day, clock, active in [
            ("HK",24,"03:59",True), ("HK",24,"05:08",False),
            ("HK",25,"02:07",False), ("HK",23,"04:35",False),
            ("HK",23,"05:02",True), ("US",24,"17:59",True),
            ("ETF",24,"19:08",False), ("US",25,"16:00",False),
            ("Crypto",25,"16:00",True)]:
            now = datetime.fromisoformat(f"2026-12-{day}T{clock}:00+00:00")
            self.assertEqual(terminal.active_market(market, now), active, (market,day,clock))

    def test_hk_reopen_counts_trading_minutes_only_for_successful_refresh(self):
        now = datetime(2026,12,28,5,8,tzinfo=timezone.utc)
        row = dict(market='HK',price_asof='2026-12-28T03:59:00Z',
                   received_at='2026-12-28T05:07:00Z',quality='OBSERVED',errors=[])
        self.assertTrue(terminal.freshness(row,now))
        self.assertTrue(terminal.freshness(row,now.replace(minute=39)))
        self.assertFalse(terminal.freshness(row,now.replace(minute=40)))
        self.assertFalse(terminal.freshness(row,now,'2026-12-28'))
        for changes in (dict(price_asof='2026-12-28T03:25:00Z'),
                        dict(received_at='2026-12-28T04:01:00Z'), dict(errors=['timeout']),
                        dict(quality='SOURCE_ERROR_PREVIOUS_RETAINED'), dict(market='Crypto')):
            self.assertFalse(terminal.freshness(dict(row,**changes),now))
        self.assertIsNone(terminal.hk_lunch(now.replace(day=24)))
        self.assertIsNone(terminal.hk_lunch(now.replace(day=27)))

    def test_weekend_crypto_and_unobserved_stock_freshness(self):
        now=datetime(2026,11,7,15,tzinfo=timezone.utc)
        self.assertTrue(terminal.active_market("Crypto",now))
        self.assertFalse(terminal.active_market("US",now))
        self.assertFalse(terminal.freshness({"market":"US","price_asof":None},now))

    def test_preopen_run_catches_up_missing_completed_us_session(self):
        now = datetime(2026, 11, 12, 9, 58, tzinfo=timezone.utc)
        instruments = [
            {"symbol": symbol, "market": market, "currency": "USD"}
            for symbol, market in (("SPY", "ETF"), ("AAPL", "US"), ("QQQ", "ETF"), ("NVDA", "US"))
        ]
        old = [
            dict(terminal.empty_row(instrument), price=10, price_asof=stamp,
                 analytics_asof=stamp[:10], analytics_partial=partial,
                 series=[{"date": stamp[:10], "close": 10}])
            for instrument, stamp, partial in zip(
                instruments,
                ("2026-11-10T21:00:00+00:00", "2026-11-11T19:00:00+00:00",
                 "2026-11-11T21:00:00+00:00", "2026-11-10T21:00:00+00:00"),
                (False, True, False, False),
            )
        ]
        universe = {"instruments": instruments, "directory_us_available": 5000, "directory_errors": []}

        def refresh(instrument, _now):
            return dict(terminal.empty_row(instrument), price=11, price_asof="2026-11-11T21:00:00+00:00",
                        analytics_asof="2026-11-11", analytics_partial=False,
                        series=[{"date": "2026-11-11", "close": 11}])

        with tempfile.TemporaryDirectory() as tmp, patch.object(terminal, "fetch", return_value=[]), \
             patch.object(terminal, "assemble_universe", return_value=universe), \
             patch.object(terminal, "yahoo_row", side_effect=refresh) as fetch, \
             patch.object(terminal, "utc_now", return_value=now):
            result = terminal.collect(
                {"markets": old}, Path(tmp), max_requests=2, intraday_budget=0, workers=1, now=now
            )
        self.assertEqual([call.args[0]["symbol"] for call in fetch.call_args_list], ["SPY", "AAPL"])
        rows = {row["symbol"]: row for row in result["markets"]}
        self.assertTrue(rows["SPY"]["fresh"])
        self.assertTrue(rows["AAPL"]["fresh"])
        self.assertTrue(rows["QQQ"]["fresh"])
        self.assertFalse(rows["NVDA"]["fresh"])
        self.assertEqual(result["coverage"]["daily_attempted"], 2)

    def test_hong_kong_close_catches_up_after_session_without_refreshing_current_us(self):
        now = datetime(2026, 11, 12, 14, tzinfo=timezone.utc)
        hk = {"symbol": "2800.HK", "market": "HK", "currency": "HKD"}
        us = {"symbol": "AAPL", "market": "US", "currency": "USD"}
        previous = [
            dict(terminal.empty_row(hk), price=24, price_asof="2026-11-12T02:00:00+00:00",
                 analytics_asof="2026-11-12", analytics_partial=True,
                 series=[{"date": "2026-11-12", "close": 24}]),
            dict(terminal.empty_row(us), price=355, price_asof="2026-11-11T21:00:00+00:00",
                 analytics_asof="2026-11-11", analytics_partial=False,
                 series=[{"date": "2026-11-11", "close": 355}]),
        ]
        universe = {"instruments": [hk, us], "directory_us_available": 5000, "directory_errors": []}
        close = dict(terminal.empty_row(hk), price=25, price_asof="2026-11-12T08:00:00+00:00",
                     analytics_asof="2026-11-12", analytics_partial=False,
                     series=[{"date": "2026-11-12", "close": 25}])
        with tempfile.TemporaryDirectory() as tmp, patch.object(terminal, "fetch", return_value=[]), \
             patch.object(terminal, "assemble_universe", return_value=universe), \
             patch.object(terminal, "yahoo_row", return_value=close) as source, \
             patch.object(terminal, "utc_now", return_value=now):
            result = terminal.collect({"markets": previous}, Path(tmp), max_requests=1,
                                      intraday_budget=0, workers=1, now=now)
        source.assert_called_once_with(hk, now)
        rows = {row["symbol"]: row for row in result["markets"]}
        self.assertTrue(rows["2800.HK"]["fresh"])
        self.assertEqual(rows["2800.HK"]["price"], 25)
        self.assertTrue(rows["AAPL"]["fresh"])

    def test_intraday_quote_does_not_hide_missing_prior_close(self):
        row = {
            "symbol": "AAPL",
            "market": "US",
            "price_asof": "2026-11-12T15:00:00+00:00",
            "analytics_asof": "2026-11-12",
            "analytics_partial": True,
            "series": [{"date": "2026-11-12", "close": 356}],
        }
        self.assertTrue(terminal.missing_cash_close(row, "2026-11-11"))
        row["series"].insert(0, {"date": "2026-11-11", "close": 355})
        self.assertFalse(terminal.missing_cash_close(row, "2026-11-11"))

    def test_cached_universe_honors_hong_kong_removals(self):
        now = datetime(2026, 11, 12, 14, tzinfo=timezone.utc)
        instruments = [{"symbol": "0011.HK", "market": "HK"},
                       {"symbol": "2800.HK", "market": "HK"},
                       {"symbol": "SPY", "market": "ETF"}]
        previous = {"universe": {"asof": now.isoformat(), "instruments": instruments}}
        config = {"hk": [["2800.HK", "盈富"]]}
        result = terminal.assemble_universe(config, previous, now, [])
        self.assertEqual([row["symbol"] for row in result["instruments"]], ["2800.HK", "SPY"])
        self.assertEqual(len(previous["universe"]["instruments"]), 3)

    def test_acaa_official_close_keeps_yahoo_history_separate(self):
        now = datetime(2026, 11, 12, 14, tzinfo=timezone.utc)
        instrument = {"symbol": "ACAA", "market": "US", "currency": "USD"}
        history = [{"date": "2026-11-05", "close": 10.05, "volume": 310}]
        old = dict(terminal.empty_row(instrument), price=10.05,
                   price_asof="2026-11-05T21:00:00+00:00", analytics_asof="2026-11-05",
                   series=history, errors=[{"error": "US_CLOSE_NOT_AVAILABLE"}])
        universe = {"instruments": [instrument], "directory_us_available": 5000, "directory_errors": []}
        table = [{"date": "11/11/2026", "price": "$10.01"}, {"date": "11/10/2026", "price": "$10"}]
        payload = {"status": {"rCode": 200}, "data": {"nocp": {"nocpTable": table}}}
        with tempfile.TemporaryDirectory() as tmp, patch.object(terminal, "fetch", side_effect=[[], payload]), \
             patch.object(terminal, "assemble_universe", return_value=universe), \
             patch.object(terminal, "utc_now", return_value=now):
            result = terminal.collect(
                {"markets": [old]}, Path(tmp), max_requests=1, intraday_budget=0, workers=1, now=now
            )
        row = result["markets"][0]
        self.assertTrue(row["fresh"])
        self.assertEqual(row["quality"], "OFFICIAL_CLOSE")
        self.assertEqual(row["price"], 10.01)
        self.assertEqual(row["price_asof"], "2026-11-11T21:00:00+00:00")
        self.assertEqual(row["analytics_asof"], "2026-11-05")
        self.assertEqual(row["series"], history)
        self.assertEqual(row["official_close"]["date"], "2026-11-11")
        with patch.object(terminal, "fetch", return_value=payload):
            with self.assertRaisesRegex(terminal.SourceError, "NASDAQ_NOCP_UNAVAILABLE"):
                terminal.nasdaq_official_close(old, "2026-11-12")

    def test_crypto_directory_excludes_stale_delisted_ticker(self):
        now=datetime(2026,11,4,15,tzinfo=timezone.utc)
        rows=[{"symbol":"BTCUSDT","quoteVolume":"100","lastPrice":"10","closeTime":now.timestamp()*1000},
              {"symbol":"OLDUSDT","quoteVolume":"100","lastPrice":"10","closeTime":(now.timestamp()-86400)*1000}]
        coins=[{"id":"old-coin","symbol":"old","name":"OldCoin"},{"id":"bitcoin","symbol":"btc","name":"Bitcoin"}]
        with patch.object(terminal,"fetch",return_value=coins):
            selected=terminal.fresh_crypto_universe(1,rows,now)
        self.assertEqual([row["symbol"] for row in selected],["BTCUSDT"])
        self.assertEqual(selected[0]["identity_status"],"UNVERIFIED_SYMBOL_MATCH")

    def test_rs_uses_common_dates_and_never_unmatched_headlines(self):
        left=[{"date":str(i).zfill(3),"close":i+100} for i in range(25)]
        right=[{"date":str(i).zfill(3),"close":i+200} for i in range(30)]
        excess,window=terminal.paired_excess(left,right)
        self.assertEqual(window["end"],"024")
        self.assertAlmostEqual(excess,124/104-224/204)
        self.assertEqual(terminal.paired_excess(left[:10],right),(None,None))

    def test_future_daily_bar_and_missing_adjusted_bar_are_skipped(self):
        now=datetime(2026,11,4,15,tzinfo=timezone.utc)
        instrument={"symbol":"TEST","market":"US","currency":"USD"}
        payload={"chart":{"result":[{"meta":{"symbol":"TEST","regularMarketTime":now.timestamp(),
            "regularMarketPrice":11},"timestamp":[now.timestamp()-172800,now.timestamp()-86400,now.timestamp()+86400],
            "indicators":{"quote":[{"close":[10,11,12],"volume":[1,2,3]}],
                          "adjclose":[{"adjclose":[9,None,11]}]}}]}}
        with patch.object(terminal,"fetch",return_value=payload),patch.object(terminal,"utc_now",return_value=now):
            row=terminal.yahoo_row(instrument,now)
        self.assertEqual(row["series"],[{"date":"2026-11-02","close":9,"volume":1}])

    def test_short_new_history_overwrites_old_external_history(self):
        now=datetime(2026,11,4,15,tzinfo=timezone.utc)
        instrument={"symbol":"TEST","name":"Test","market":"US","currency":"USD","sector":"Other"}
        fresh=dict(terminal.empty_row(instrument),price=11,price_asof=now.isoformat(),
                   received_at=now.isoformat(),analytics_asof="2026-11-04",
                   series=[{"date":"2026-11-04","close":11,"volume":10}])
        universe={"asof":now.isoformat(),"instruments":[instrument],"directory_us_available":5000,
                  "directory_errors":[]}
        with tempfile.TemporaryDirectory() as tmp,patch.object(terminal,"fetch",return_value=[]), \
             patch.object(terminal,"assemble_universe",return_value=universe), \
             patch.object(terminal,"yahoo_row",return_value=fresh),patch.object(terminal,"utc_now",return_value=now):
            root=Path(tmp)
            filename=terminal.hashlib.sha256(b"TEST").hexdigest()[:20]+".json"
            (root/"series").mkdir()
            terminal.write_json(root/"series"/filename,{"symbol":"TEST","analytics_asof":"2026-11-03",
                "series":[{"date":"2026-11-03","close":10,"volume":1}]*100})
            result=terminal.collect({},root,max_requests=1,now=now)
            external=json.loads((root/"series"/filename).read_text())
            self.assertEqual(external["series"],fresh["series"])
            self.assertEqual(external["analytics_asof"],"2026-11-04")
            self.assertIsNotNone(result["markets"][0]["series_path"])


if __name__=="__main__":
    unittest.main()

class FxWindowTests(unittest.TestCase):
    def test_holiday_and_week_boundary(self):
        for clock, expected in [('2026-12-25T15:07', False),
                                ('2026-12-26T00:31', False),
                                ('2027-01-01T12:00', False),
                                ('2026-12-18T21:59', True),
                                ('2026-12-18T22:00', False),
                                ('2026-12-27T21:59', False),
                                ('2026-12-27T22:00', True),
                                ('2026-07-05T21:00', True)]:
            now = datetime.fromisoformat(clock+'+00:00')
            self.assertEqual(terminal.active_market('FX', now), expected, clock)
            self.assertTrue(terminal.active_market('Crypto', now))

    def test_quiet_window_does_not_hide_old_or_missing_price(self):
        t=datetime.fromisoformat('2026-12-26T00:31:00+00:00')
        row=dict(market='FX', price_asof='2026-12-25T08:19:42Z')
        self.assertTrue(terminal.freshness(row,t))
        self.assertFalse(terminal.freshness(dict(row,price_asof='2026-12-21T08:19:42Z'),t))
        self.assertFalse(terminal.freshness(dict(row,price_asof=None),t))
