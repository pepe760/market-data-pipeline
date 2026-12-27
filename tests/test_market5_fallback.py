"""Offline BingX response fixtures."""
import json
import unittest

import market5_fallback as fallback

NOW = 1_798_376_260_000
UPDATE = 1_798_358_400_000
NEXT = 1_798_387_200_000


class TestBingX(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.pages = dict(contracts=[], premiumIndex=[], ticker=[])
        for asset, label in (("BTC", "BTC"), ("NCSKAAPL2USD", "AAPL")):
            symbol = asset + "-USDT"
            self.pages["contracts"].append(dict(symbol=symbol, status=1, currency="USDT",
                                                asset=asset, displayName=label + "-USDT"))
            self.pages["premiumIndex"].append(dict(symbol=symbol, markPrice="10.01", indexPrice="10",
                                                    lastFundingRate="-0.0002", fundingIntervalHours=8,
                                                    nextFundingTime=NEXT, updateTime=UPDATE))
            self.pages["ticker"].append(dict(symbol=symbol, bidPrice="10", askPrice="10.02",
                                              bidQty="1.12", askQty="2.23", closeTime=NOW - 2000))
        self.pages["contracts"].append(dict(symbol="STOP-USDT", status=25))
        self.pages["ticker"].reverse()

    def get(self, url):
        name = url.removeprefix("https://open-api.bingx.com/openApi/swap/v2/quote/")
        self.calls.append(name)
        data = self.pages[name]
        if data is None:
            raise OSError("private error text")
        return dict(code=0, data=data), NOW + len(self.calls)

    def test_clocks_identity_and_coverage(self):
        rows, stats = fallback.collect(self.get)
        self.assertEqual(self.calls, ["contracts", "premiumIndex", "ticker"])
        self.assertEqual(stats["bingx"]["status"], "OK")
        self.assertEqual(stats["bingx"]["inactive"], 1)
        crypto, stock = rows
        self.assertFalse(crypto["noncrypto"])
        self.assertTrue(stock["noncrypto"])
        self.assertEqual(stock["base"], "NCSKAAPL2USD")
        self.assertEqual((crypto["funding_type"], crypto["funding_rate"]), ("lastFundingRate", -.0002))
        self.assertEqual((crypto["funding_update_ms"], crypto["next_funding_ms"]), (UPDATE, NEXT))
        self.assertEqual((crypto["exchange_ms"], crypto["book_exchange_ms"]), (None, NOW - 2000))
        self.assertEqual((crypto["observed_ms"], crypto["funding_observed_ms"]), (NOW + 3, NOW + 2))
        self.assertEqual((crypto["bid_size"], crypto["ask_size"], crypto["open_interest"]), (1.12, 2.23, None))

    def test_ambiguous_prices_and_old_funding(self):
        self.pages["ticker"].append(self.pages["ticker"][-1])
        self.pages["premiumIndex"][1].update(lastFundingRate="0", markPrice="NaN", indexPrice="-2")
        self.pages["premiumIndex"][0].update(nextFundingTime=NOW)
        rows, stats = fallback.collect(self.get)
        self.assertEqual(stats["bingx"]["status"], "PARTIAL")
        self.assertIsNone(rows[0]["bid"])
        self.assertIsNone(rows[0]["funding_rate"])
        self.assertEqual(rows[1]["funding_rate"], 0)
        self.assertIsNone(rows[1]["mark"])
        self.assertIsNone(rows[1]["index"])
        json.dumps(rows, allow_nan=False)

    def test_independent_market_feeds(self):
        self.pages["ticker"] = None
        rows, stats = fallback.collect(self.get)
        self.assertEqual(stats["bingx"]["status"], "PARTIAL")
        self.assertIsNone(rows[0]["book_observed_ms"])
        self.assertEqual(rows[0]["index"], 10)
        self.assertNotIn("private", json.dumps(stats))
        self.pages["premiumIndex"] = []
        rows, stats = fallback.collect(self.get)
        self.assertEqual((rows, stats["bingx"]["status"]), ([], "UNAVAILABLE"))

    def test_invalid_or_conflicting_identity(self):
        self.pages["contracts"][0]["asset"] = "BCH"
        self.pages["contracts"].append(self.pages["contracts"][1])
        self.assertEqual(fallback.collect(self.get)[0], [])
        self.calls.clear()
        rows, stats = fallback.collect(lambda url: (dict(code=7, data=self.pages["contracts"]), NOW))
        self.assertEqual((rows, stats["bingx"]["status"]), ([], "UNAVAILABLE"))


if __name__ == "__main__":
    unittest.main()
