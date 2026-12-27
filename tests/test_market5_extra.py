"""Offline examples for the three public bulk adapter families."""
import json
import unittest

import market5_extra as extra

NOW = 1798376000000
EXPIRY = 1798790400000
K = "https://futures.kraken.com/derivatives/api/v3/"
G = "https://api.gateio.ws/api/v4/"
O = "https://www.okx.com/api/v5/"


def collect(pages):
    calls = []

    def get(url):
        calls.append(url)
        if url not in pages:
            raise OSError("fixture missing")
        return pages[url], NOW + len(calls)

    rows, stats = extra.collect(get)
    assert len(set(calls)) == len(calls) <= 22
    assert len(rows) == sum(s["rows"] for s in stats.values())
    json.dumps((rows, stats), allow_nan=False)
    return {r["instrument"]: r for r in rows}, stats


def kraken():
    tick = dict(symbol="PF_XBTUSD", pair="XBT:USD", tag="perpetual", markPrice=50001, indexPrice=50000,
                bid=50000, ask=50002, bidSize=.4, askSize=.35, openInterest=55, fundingRate=-.2,
                relativeFundingRate=-.000004, relativeFundingRatePrediction=0, lastTime="2025-01-01T00:00:00Z")
    dated = dict(tick, symbol="FF_XBTUSD_270101", tag="week")
    return {K+"tickers": dict(result="success", serverTime="2026-12-27T12:53:20Z", tickers=[tick, dated]),
            K+"instruments": dict(result="success", instruments=[
                dict(symbol=tick["symbol"], tradfi=False, base="BTC"),
                dict(symbol=dated["symbol"], lastTradingTime="2027-01-01T08:00:00Z")])}


def gate():
    pages = {}
    for product, settle, symbol in (("futures", "usdt", "BTC_USDT"), ("futures", "btc", "BTC_USD"),
                                    ("futures", "usd1", "MU_USD1"), ("delivery", "usdt", "BTC_USDT_20270101"),
                                    ("delivery", "btc", "BTC_USD_20270101")):
        root = G + product + "/" + settle + "/"
        tick = dict(contract=symbol, mark_price="10.5", index_price="10.3",
                    lowest_ask="10.6", highest_bid="10.4", total_size="100")
        contract = dict(name=symbol, position_size="50.5", status="trading")
        if product == "futures":
            tick.update(highest_size="4.1", lowest_size="8.3", funding_rate="0",
                        funding_rate_indicative="0.9", cur_time=NOW)
            contract.update(funding_interval=14400, funding_next_apply=1798387200,
                            contract_type="stocks" if settle == "usd1" else "")
        else:
            contract.update(expire_time=EXPIRY // 1000)
        pages[root+"tickers"] = [tick]
        pages[root+"contracts"] = [contract]
    return pages


def okx():
    pages = {}
    def page(*rows):
        return dict(data=list(rows), code="0")
    for product, symbol in (("SWAP", "BTC-USDT-SWAP"), ("FUTURES", "ETH-USD-270101")):
        suffix = "?instType=" + product
        key = dict(instId=symbol, instType=product)
        pages[O+"market/tickers"+suffix] = page(dict(**key, bidPx="11.2", askPx="11.5", bidSz="3",
                                                      askSz="7", ts=str(NOW-300)))
        pages[O+"public/instruments"+suffix] = page(dict(**key, instCategory="1", state="live",
                                                         uly=symbol.rsplit("-", 1)[0],
                                                         expTime="" if product == "SWAP" else str(EXPIRY)))
        pages[O+"public/mark-price"+suffix] = page(dict(**key, markPx="11.45", ts=str(NOW-500)))
        pages[O+"public/open-interest"+suffix] = page(dict(**key, oi="32", oiCcy="84", ts=str(NOW-1200)))
    pages[O+"public/funding-rate?instId=ANY"] = page(dict(
        instId="BTC-USDT-SWAP", fundingTime=str(NOW+800000), nextFundingTime=str(NOW+4400000),
        fundingRate="-0.000067", settFundingRate="0.0001", ts=str(NOW-4400)))
    for quote, code in (("USD", "ETH-USD"), ("USDT", "BTC-USDT")):
        pages[O+"market/index-tickers?quoteCcy="+quote] = page(dict(instId=code, idxPx="11", ts=str(NOW-340)))
    return pages


class TestExtra(unittest.TestCase):
    def test_kraken_relative_rates_and_server_clock(self):
        rows, stats = collect(kraken())
        self.assertEqual(stats["kraken"]["status"], "OK")
        row = rows["PF_XBTUSD"]
        self.assertEqual(row["funding_rate"], -.000004)
        self.assertEqual(row["funding_rate_prediction"], 0)
        self.assertEqual(row["funding_interval_hours"], 1)
        self.assertEqual(row["base"], "XBT")
        self.assertEqual(row["exchange_ms"], NOW)
        self.assertEqual(row["observed_ms"], NOW+2)
        self.assertIsNone(row["next_funding_ms"])
        dated = rows["FF_XBTUSD_270101"]
        self.assertIsNone(dated["funding_rate"])
        self.assertEqual(dated["expiry_ms"], EXPIRY)

    def test_no_kraken_absolute_fallback(self):
        pages = kraken()
        del pages[K+"tickers"]["tickers"][0]["relativeFundingRate"]
        rows, stats = collect(pages)
        self.assertIsNone(rows["PF_XBTUSD"]["funding_rate"])
        self.assertEqual(stats["kraken"]["status"], "PARTIAL")

    def test_gate_uses_single_sided_oi_and_dated_has_no_book_sizes(self):
        rows, stats = collect(gate())
        row = rows["BTC_USDT"]
        self.assertEqual((row["bid_size"], row["ask_size"], row["open_interest"]), (4.1, 8.3, 50.5))
        self.assertEqual((row["funding_rate"], row["funding_interval_hours"]), (0, 4))
        self.assertEqual(row["next_funding_ms"], 1798387200000)
        self.assertTrue(rows["MU_USD1"]["noncrypto"])
        self.assertEqual(rows["BTC_USD"]["quote"], "USD")
        dated = rows["BTC_USDT_20270101"]
        self.assertEqual(dated["expiry_ms"], EXPIRY)
        self.assertIsNone(dated["bid_size"])
        self.assertIsNone(dated["exchange_ms"])
        self.assertEqual(stats["gate_delivery_usdt"]["status"], "PARTIAL")

    def test_gate_empty_delivery_not_failed_or_inferred(self):
        pages = {G+"delivery/btc/tickers": []}
        rows, stats = collect(pages)
        self.assertFalse(rows)
        self.assertEqual(stats["gate_delivery_btc"]["status"], "OK")
        self.assertEqual(stats["gate_delivery_usdt"]["status"], "UNAVAILABLE")

    def test_okx_separate_clocks_prediction_and_expiry(self):
        rows, stats = collect(okx())
        self.assertEqual(stats["okx_swap"]["status"], "OK")
        row = rows["BTC-USDT-SWAP"]
        self.assertEqual((row["mark"], row["index"], row["open_interest"]), (11.45, 11, 32))
        self.assertEqual(row["funding_type"], "predicted")
        self.assertEqual(row["funding_rate"], -.000067)
        self.assertEqual(row["funding_interval_hours"], 1)
        self.assertEqual(row["next_funding_ms"], NOW+800000)
        self.assertEqual(row["funding_exchange_ms"], NOW-4400)
        self.assertEqual(row["mark_exchange_ms"], NOW-500)
        self.assertEqual(row["oi_exchange_ms"], NOW-1200)
        self.assertEqual(row["exchange_ms"], NOW-300)
        self.assertEqual(rows["ETH-USD-270101"]["expiry_ms"], EXPIRY)

    def test_unmatched_or_failed_okx_component_is_null(self):
        pages = okx()
        pages[O+"public/open-interest?instType=SWAP"]["code"] = "50011"
        pages[O+"market/index-tickers?quoteCcy=USDT"]["data"][0]["instId"] = "BTC-USD"
        rows, stats = collect(pages)
        self.assertIsNone(rows["BTC-USDT-SWAP"]["index"])
        self.assertIsNone(rows["BTC-USDT-SWAP"]["open_interest"])
        self.assertEqual(stats["okx_swap"]["status"], "PARTIAL")
        self.assertEqual(stats["okx_futures"]["status"], "OK")

    def test_okx_xperp_has_usd_index_expiry_and_predicted_fee(self):
        pages = okx()
        symbol = "ETH-USD_UM_XPERP-270101"
        for url, page in pages.items():
            if url.endswith("instType=FUTURES"):
                page["data"][0]["instId"] = symbol
        pages[O+"public/instruments?instType=FUTURES"]["data"][0]["instCategory"] = "3"
        pages[O+"public/funding-rate?instId=ANY"]["data"].append(dict(
            instId=symbol, instType="FUTURES", fundingRate="0.0002",
            fundingTime=str(NOW+800000), nextFundingTime=str(NOW+4400000)))
        pages[O+"market/tickers?instType=FUTURES"]["data"].append(
            dict(instId="TESTA-USD_UM_XPERP-270101", instType="FUTURES"))
        rows, stats = collect(pages)
        self.assertEqual(stats["okx_futures"]["rows"], 1)
        self.assertEqual(stats["okx_futures"]["issues"], {"missing metadata": 1})
        dated = rows[symbol]
        self.assertTrue(dated["noncrypto"] and dated["x_perp"])
        self.assertEqual((dated["kind"], dated["expiry_ms"]), ("dated", EXPIRY))
        self.assertEqual((dated["quote"], dated["index"]), ("USD", 11))
        self.assertEqual((dated["funding_type"], dated["funding_rate"]), ("predicted", .0002))

    def test_failed_pages_duplicates_and_bad_values_are_isolated(self):
        pages = kraken() | gate() | okx()
        dup = pages[K+"tickers"]["tickers"][0]
        pages[K+"tickers"]["tickers"].extend([dup, None])
        pages[G+"futures/usdt/tickers"][0]["highest_size"] = "NaN"
        pages[G+"futures/btc/contracts"] = {"error": "bad batch"}
        rows, stats = collect(pages)
        self.assertNotIn("PF_XBTUSD", rows)
        self.assertIsNone(rows["BTC_USDT"]["bid_size"])
        self.assertIsNone(rows["BTC_USD"]["open_interest"])
        self.assertEqual(len(rows), 8)
        self.assertEqual(stats["okx_swap"]["status"], "OK")
        self.assertEqual(stats["kraken"]["status"], "PARTIAL")


if __name__ == "__main__":
    unittest.main()
