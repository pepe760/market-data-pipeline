"""Deterministic tests only. No secrets, requests or production Drive paths."""
from datetime import timedelta
import gzip
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

import collection_watchdog as guard
import market5 as m
import market5_bulk as bulk
import market5_capture as cap
import market5_writer as writer

T = 1_800_000_000_000


def row(**extra):
    d = dict(venue="example", instrument="X", base="XBT", kind="perpetual", expiry_ms=None,
             exchange_ms=T, observed_ms=T+50, mark=102, index=100, bid=98, ask=101,
             bid_size=3, ask_size=1, funding_rate=-0.001, open_interest=0)
    return m.derive(dict(d, **extra))


def receipt():
    return dict(lane=m.LANE, scope_version=2, schema_version=1, started_at=m.utc(T), created_at=m.utc(T+2000),
                healthy_order_feeds=["gate"], status="USABLE", base_counts={k: 310 for k in m.METRICS})


class Derivatives(unittest.TestCase):
    def test_premium_and_basis(self):
        r = row()
        self.assertAlmostEqual(r["perp_premium"], .02)
        self.assertEqual((r["l1_imbalance"], r["open_interest"], r["base_label"]), (.5, 0, "BTC"))
        self.assertIsNone(r["dated_basis"])
        r = row(kind="dated", expiry_ms=T+50+m.YEAR//2)
        self.assertAlmostEqual(r["simple_annual_basis"], .04)
        self.assertIsNone(r["perp_premium"])
        self.assertIsNone(row(kind="dated", expiry_ms=T)["dated_basis"])
        x = row(kind="dated", expiry_ms=T+m.YEAR, x_perp=True)
        self.assertIsNone(x["dated_basis"])
        self.assertAlmostEqual(x["x_perp_premium"], .02)

    def test_quality(self):
        for fields in (dict(ask=98), dict(bid=110), dict(ask_size=0), dict(ask_size=None),
                       dict(book_exchange_ms=T-140000)):
            self.assertIsNone(row(**fields)["l1_imbalance"])
        for fields in (dict(index=0), dict(mark=None), dict(mark_exchange_ms=T-99000),
                       dict(index_exchange_ms=T+5100)):
            self.assertIsNone(row(**fields)["perp_premium"])
        self.assertIsNone(row(oi_exchange_ms=T-310000)["open_interest"])
        self.assertIsNone(row(funding_exchange_ms=T+9000)["funding_rate"])
        self.assertIn("receipt_only", row(exchange_ms=None)["flags"])
        self.assertEqual(row(funding_rate=0)["funding_rate"], 0)
        self.assertEqual(m.counts([row(), row(base="BTC"), row(base="A", isRwa="YES"),
                                   row(base="XAU", category="Commodities")])["any"], 1)

    def test_kucoin_market_can_include_commodities(self):
        for asset in ("METAL", "COMMODITY", "STOCK", None):
            self.assertEqual(row(venue="kucoin", marketType="CRYPTO", assetClass=asset)["scope"], "other")
        self.assertEqual(row(venue="kucoin", marketType="CRYPTO", assetClass="CRYPTO")["scope"],
                         "crypto_candidate")
        self.assertIsNone(guard.market5_hour(dict(receipt(), scope_version=1)))

    def test_broad_gate_without_fabricating_events(self):
        tape = dict(start=T, end=T+1000, calls=[])
        rows = [row(base=str(i), instrument=str(i)) for i in range(300)]
        rows.append(row(kind="dated", expiry_ms=T+m.YEAR, instrument="dated"))
        ok = dict(status="OK", pages=1, truncated=False)
        q = m.summarize(tape, rows, {}, [], {"bitget": ok})
        self.assertEqual(q["status"], "USABLE")
        self.assertEqual(q["coverage"], "PARTIAL")
        for feeds in ({}, {"bitfinex": ok}, {"gate": dict(ok, truncated=True)}):
            self.assertEqual(m.summarize(tape, rows, {}, [], feeds)["status"], "BELOW_FLOOR")
        self.assertEqual(m.summarize(tape, rows[:-1], {}, [], {"gate": ok})["status"], "BELOW_FLOOR")
        with self.assertRaises(ValueError):
            m.summarize(tape, rows + rows[:1], {}, [], {})

    def test_guard_isolation_and_retry_cap(self):
        q = receipt()
        hour = guard.stamp(q["started_at"])
        self.assertEqual(guard.market5_hour(q), hour)
        for x in (dict(q, created_at=m.utc(T+m.HOUR)),dict(q, lane="crypto_options_ccxt"),
                  dict(q, base_counts=dict(q["base_counts"], l1_imbalance=299)), dict(q, healthy_order_feeds=[])):
            self.assertIsNone(guard.market5_hour(x))
        state = {}
        self.assertTrue(guard.reconcile_feed(state,[q],hour,"market5",guard.market5_hour))
        self.assertFalse(guard.reconcile_feed(state,[],hour+timedelta(hours=2,minutes=10),
                                              "market5",guard.market5_hour))
        self.assertEqual(state["market5_missing_hours"],[(hour+timedelta(hours=1)).isoformat()])
        self.assertNotIn("ccxt_verified_hours", state)
        with patch.object(writer.pipeline,"rclone"), patch.object(guard,"receipts") as read:
            partial = dict(q, status="BELOW_FLOOR")
            for rows, expected in (([q],"VERIFIED"),([partial],"NEEDED"),([partial]*2,"RETRY_CAP")):
                read.return_value = rows
                self.assertEqual(writer.check("mock:",hour), expected)

    def test_disallow_unrelated_requests(self):
        for url in ("https://example.com", "http://api.gateio.ws", "https://abc@api.gateio.ws"):
            with self.assertRaises(RuntimeError):
                cap.Capture(None).get(url)

    def test_tape_replay_build_and_corruption(self):
        def fixture(get, end):
            value, ts = get("https://api.gateio.ws/test")
            return [row(mark=value["mark"], observed_ms=ts)], {}, [], {}
        with tempfile.TemporaryDirectory() as tmp, patch.object(cap, "run", fixture):
            root = Path(tmp)
            raw = root / "snapshot.zip"
            with zipfile.ZipFile(raw,"x") as f:
                call = dict(url="https://api.gateio.ws/test", outcome="JSON",
                            file="public/000.json", received_ms=T+100)
                f.writestr(call["file"], '{"mark": 98}')
                f.writestr("requests.json",json.dumps(dict(start=T,end=T+900,calls=[call])))
            with self.assertRaises(ValueError):
                writer.build(root,raw,T+500000)
            batch,q = writer.build(root,raw,T+2000)
            self.assertEqual(guard.verified(batch), q)
            with gzip.open(batch/"markets.jsonl.gz","rt") as f:
                self.assertAlmostEqual(json.loads(f.readline())["perp_premium"], -.02)
            (batch/"coverage.csv").write_text("changed")
            with self.assertRaises(ValueError):
                writer.core.verify(batch)

    def test_dedup_earliest_observation(self):
        with tempfile.TemporaryDirectory() as tmp:
            paths = [Path(tmp)/str(n) for n in (9, 3)]
            for p in paths:
                p.mkdir()
                with gzip.open(p/"liquidations.jsonl.gz", "wt") as f:
                    f.write(json.dumps(dict(received_ms=int(p.name), event_id="gate:1", event_ms=1)))
            self.assertEqual([r["received_ms"] for r in m.event_stream(paths)], [3])

    def test_mexc_and_binance(self):
        meta = dict(symbol="XYZ_USDT",baseCoin="XYZ",quoteCoin="USDT", futureType=1,state=0,
                    conceptPlate=["mc-trade-zone-tradfi"])
        price = dict(symbol="XYZ_USDT",timestamp=T,fairPrice=5,indexPrice=4,holdVol=3,fundingRate=0)
        def get(url):
            return dict(success=True,code=0,data=[meta if url.endswith("detail") else price]), T+100
        r = m.derive(bulk.mexc(get)[0][0])
        self.assertEqual((r["last_trade_ms"],r["exchange_ms"],r["scope"]),(T,None,"other"))
        self.assertEqual(r["open_interest"],3)
        self.assertIsNone(r["l1_imbalance"])
        def bget(url):
            symbol="XYZUSDT"
            data=dict(exchangeInfo=dict(symbols=[dict(status="TRADING",contractType="PERPETUAL",
                                                      symbol=symbol,baseAsset="XYZ",quoteAsset="USDT")]),
                      premiumIndex=[dict(symbol=symbol,markPrice="10",indexPrice="11",lastFundingRate="0",time=T)],
                      bookTicker=[dict(symbol=symbol,askPrice=6,bidPrice=5,askQty=5,bidQty=1,time=T)])
            return data[url.split("/")[-1]], T+500
        r=m.derive(bulk.binance(bget)[0][0])
        self.assertAlmostEqual(r["l1_imbalance"], -2/3)
        self.assertIsNone(r["open_interest"])
        self.assertEqual(r["funding_rate"],0)
