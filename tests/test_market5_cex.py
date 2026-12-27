"""Synthetic, offline snapshots for the public derivatives adapters."""
import json
import unittest
from urllib.parse import parse_qs, urlsplit

import market5_cex as cex

NOW = 1_790_000_000_000
EXPIRY = NOW + 1_000_000


def kucoin():
    return dict(status="Open", symbol="XBTUSDTM", baseCurrency="XBT", quoteCurrency="USDT",
                marketType="CRYPTO", expireDate=None, multiplier=0.001, openInterest=234,
                indexPrice=11, markPrice=10, fundingFeeRate=-0.0001, predictedFundingFeeRate=0.0012,
                fundingRateGranularity=28_800_000, currentFundingRateGranularity=14_400_000,
                nextFundingRateTime=123400, nextFundingRateDateTime=NOW + 123400)


def market(venue, product):
    if venue == "kucoin":
        return kucoin()
    base = dict(baseCoin="btc", quoteCoin="USD", symbol="BTC-" + product, symbolType="crypto")
    if venue == "bybit":
        return dict(base, contractType=product.title() + "Perpetual", status="Trading", fundingInterval=480)
    return dict(base, type="perpetual", status="online", fundInterval="8", category=product,
                isRwa="YES", instrumentType="stock", marketRegion="US")


def ticker(symbol):
    return dict(symbol=symbol, markPrice="10", indexPrice="11", bid1Price="9", ask1Price="11",
                bid1Size="1", ask1Size="2", openInterest="0", fundingRate="0", ts=str(NOW - 1000),
                nextFundingTime=NOW + 100)


class PublicBatches:
    def __init__(self):
        self.calls = []
        self.modify = lambda *args: None

    def __call__(self, url):
        self.calls.append(url)
        parts = urlsplit(url)
        venue = parts.hostname.split(".")[1]
        product = parse_qs(parts.query).get("category", ["futures"])[0]
        is_book = parts.path.endswith(("tickers", "allTickers"))
        m = market(venue, product)
        t = ticker(m["symbol"])
        if venue == "kucoin":
            t = dict(symbol=m["symbol"], bestBidPrice=9, bestAskPrice=11,
                     bestBidSize=300, bestAskSize=450, ts=(NOW - 30) * 10**6 + 333333)
        items = [t if is_book else m]
        cursor = self.modify(venue, product, is_book, items, url)
        if venue == "bybit":
            obj = dict(retCode=0, time=NOW - 2, result=dict(category=product, list=items,
                                                           nextPageCursor=cursor or ""))
        else:
            obj = dict(code="00000" if venue == "bitget" else "200000", data=items)
        return obj, NOW + 10 if is_book else NOW


class TestMarket5Cex(unittest.TestCase):
    def setUp(self):
        self.get = PublicBatches()

    def test_instruments_and_source_clocks(self):
        rows, stats = cex.collect(self.get)
        self.assertEqual(len(rows), 6)
        self.assertEqual(len(self.get.calls), 12)
        self.assertTrue(all(s["status"] == "OK" for s in stats.values()))
        self.assertTrue(all(r["observed_ms"] == NOW + 10 for r in rows))
        by_product = {r["product"]: r for r in rows}
        k = by_product["futures"]
        self.assertEqual((k["base"], k["multiplier"], k["size_unit"]), ("XBT", .001, "contracts"))
        self.assertEqual((k["exchange_ms"], k["book_exchange_ms"]), (None, NOW - 30))
        self.assertEqual((k["funding_rate"], k["funding_interval_hours"], k["next_funding_ms"]),
                         (-.0001, 4, NOW + 123400))
        self.assertEqual((k["open_interest"], k["bid_size"], k["ask_size"]), (234, 300, 450))
        b = by_product["inverse"]
        self.assertEqual((b["oi_unit"], b["exchange_ms"], b["funding_interval_hours"]), ("quote", NOW - 2, 8))
        self.assertEqual((b["next_funding_ms"], b["funding_rate"], b["open_interest"]), (NOW + 100, 0, 0))
        self.assertEqual(by_product["linear"]["oi_unit"], "base")
        g = by_product["COIN-FUTURES"]
        self.assertEqual((g["base"], g["exchange_ms"], g["next_funding_ms"]), ("BTC", NOW - 1000, None))
        self.assertEqual((g["isRwa"], g["instrumentType"], g["marketRegion"]), ("YES", "stock", "US"))
        self.assertEqual((g["size_unit"], g["oi_unit"]), ("native", "base"))

    def test_delivery_ignores_funding_and_inactive(self):
        def change(venue, p, book, entries, url):
            if book:
                entries[0]["deliveryTime"] = str(EXPIRY)
            elif venue == "kucoin":
                entries[0]["expireDate"] = EXPIRY
            elif venue == "bitget":
                entries[0].update(deliveryTime=EXPIRY, type="delivery")
                entries.append(dict(entries[0], symbol="offline", status="offline"))
            else:
                entries[0].update(contractType=p.title() + "Futures", deliveryTime=str(EXPIRY))
                entries.append(dict(entries[0], symbol="old", deliveryTime=NOW - 1))
                entries.append(dict(entries[0], symbol="new", status="PreLaunch"))
        self.get.modify = change
        rows, stats = cex.collect(self.get)
        self.assertEqual(len(rows), 6)
        self.assertEqual(stats["bybit_inverse"]["inactive"], 2)
        for row in rows:
            self.assertEqual((row["kind"], row["expiry_ms"]), ("dated", EXPIRY))
            for key in ("funding_rate", "funding_interval_hours", "next_funding_ms", "funding_type"):
                self.assertIsNone(row[key])

    def test_bad_rows_and_endpoint_failures_are_isolated(self):
        def change(venue, p, book, entries, url):
            if p == "inverse":
                raise OSError("not for public logs")
            if p == "linear" and not book:
                entries.extend([None, {"symbol": []}, dict(entries[0], symbol="bad", contractType="LinearFutures")])
                entries.append(dict(entries[0], symbol="noquote"))
            if p == "USDT-FUTURES" and book:
                entries.append(dict(entries[0]))
            if p == "USDC-FUTURES" and book:
                entries[0].update(markPrice="NaN", bid1Price="0", ask1Size=False, openInterest="-2",
                                  fundingRate="-Inf", ts="1700000000")
            if venue == "kucoin" and book:
                raise OSError()
        self.get.modify = change
        rows, stats = cex.collect(self.get)
        self.assertEqual(len(rows), 4)
        self.assertEqual(stats["bybit_inverse"]["status"], "UNAVAILABLE")
        self.assertEqual(stats["bybit_linear"]["invalid"], 3)
        self.assertEqual(stats["bybit_linear"]["missing_tickers"], 1)
        self.assertEqual(stats["bitget_usdt-futures"]["rows"], 0)
        self.assertEqual(stats["bitget_usdc-futures"]["status"], "PARTIAL")
        self.assertEqual(stats["kucoin_futures"]["status"], "PARTIAL")
        k = next(r for r in rows if r["venue"] == "kucoin")
        self.assertEqual((k["mark"], k["bid"], k["observed_ms"]), (10, None, NOW))
        g = next(r for r in rows if r["product"] == "USDC-FUTURES")
        for key in ("mark", "bid", "ask_size", "open_interest", "funding_rate", "exchange_ms"):
            self.assertIsNone(g[key])
        self.assertNotIn("not for public", json.dumps(stats, allow_nan=False))
        json.dumps(rows, allow_nan=False)

    def test_cursor_reports_truncation_and_uses_unused_budget_only(self):
        def change(venue, p, book, entries, url):
            if p == "linear":
                if book:
                    entries.append(ticker("BTC2"))
                elif "cursor=" in url:
                    self.assertIn("cursor=a%3Db%26c", url)
                    entries[0]["symbol"] = "BTC2"
                else:
                    return "a%3Db%26c"
        self.get.modify = change
        _, stats = cex.collect(self.get)
        self.assertEqual(len(self.get.calls), 12)
        self.assertTrue(stats["bybit_linear"]["truncated"])
        self.assertEqual(stats["bybit_linear"]["status"], "PARTIAL")
        self.get.calls.clear()

        def spare(url):
            if "kucoin" in url:
                self.get.calls.append(url)
                return {"code": "400302", "data": [kucoin()]}, NOW
            return self.get(url)
        rows, stats = cex.collect(spare)
        self.assertEqual(len(self.get.calls), 12)
        self.assertEqual(stats["kucoin_futures"]["status"], "UNAVAILABLE")
        self.assertEqual(stats["kucoin_futures"]["provider_code"], "400302")
        self.assertEqual(stats["bybit_linear"]["status"], "OK")
        self.assertIn("BTC2", [r["instrument"] for r in rows])

    def test_conflicting_expiry_missing_clocks_and_invalid_payload(self):
        def malformed(url):
            body, received = self.get(url)
            if "kucoin" in url:
                return {"code": "untrusted message"}, received
            if "inverse" in url:
                body["result"]["category"] = "linear"
            elif "linear" in url:
                body["time"] = None
            elif "COIN-FUTURES" in url:
                body["data"][0].update(type="delivery", deliveryTime=EXPIRY + int("tickers" in url))
            elif "USDC" in url:
                body["data"][0]["category"] = "SPOT"
            return body, received

        rows, stats = cex.collect(malformed)
        self.assertEqual({r["product"] for r in rows}, {"linear", "USDT-FUTURES"})
        self.assertIsNone(next(r for r in rows if r["product"] == "linear")["exchange_ms"])
        self.assertEqual(stats["bybit_linear"]["status"], "PARTIAL")
        self.assertEqual(stats["bitget_coin-futures"]["invalid"], 1)
        self.assertNotIn("untrusted", json.dumps(stats))


if __name__ == "__main__":
    unittest.main()
