"""Offline synthetic sampler, receipt and immutable publication checks."""
import datetime as dt
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

import deribit_ccxt as d
import deribit_ccxt_writer as writer

HOUR = dt.datetime(2026, 1, 1, 8, tzinfo=dt.timezone.utc)
NOW = int(HOUR.timestamp() * 1000) + 10_000


def market(asset, tenor, side, strike=100):
    expiry = int(HOUR.timestamp() * 1000) + tenor * d.DAY
    day = d.utc(expiry)
    suffix = "-" + str(strike) + "-" + side[0].upper()
    name = asset + "-" + day.strftime("%d%b%y").upper().lstrip("0") + suffix
    info = dict(kind="option", is_active=True, base_currency=asset, settlement_currency=asset,
                quote_currency=asset, counter_currency="USD", instrument_name=name, expiration_timestamp=expiry,
                strike=strike, contract_size=1, option_type=side)
    return dict(base=asset, settle=asset, quote="USD", active=True, option=True, inverse=True,
                contractSize=1, expiry=expiry, strike=strike, optionType=side,
                id=name, info=info,
                symbol=asset + "/USD:" + asset + "-" + day.strftime("%y%m%d") + suffix)


def book(m):
    return dict(instrument_name=m["id"], creation_timestamp=NOW, underlying_price=100,
                bid_price=1, ask_price=2, open_interest=1)


class Exchange:
    def load_markets(self, params):
        self.markets = {}
        for asset in d.ASSETS:
            for tenor in [2, 7, 30, 60, 90]:
                for side in d.SIDES:
                    for strike in [100, 101]:
                        m = market(asset, tenor, side, strike)
                        self.markets[m["symbol"]] = m
        return self.markets

    def publicGetGetBookSummaryByCurrency(self, params):
        return {"result": [book(m) for m in self.markets.values() if m["base"] == params["currency"]]}

    def fetch_greeks(self, symbol):
        m = self.markets[symbol]
        g = dict(delta=.5 if m["optionType"] == "call" else -.5, gamma=.1, vega=.2, theta=-.3, rho=0)
        raw = dict(greeks=g, timestamp=NOW, state="open", instrument_name=m["id"],
                   best_bid_price=1, best_ask_price=2, best_bid_amount=3, best_ask_amount=4)
        return dict(symbol=symbol, info=raw, timestamp=NOW, bidPrice=1, askPrice=2, bidSize=3, askSize=4, **g)


def sample():
    with patch.object(d, "clock", return_value=NOW):
        return d.fetch(Exchange())


class Tests(unittest.TestCase):
    def test_selection_and_fields(self):
        rows, q = d.validate(sample(), NOW)
        self.assertEqual(q["status"], "COMPLETE")
        self.assertEqual(q["valid_contracts"], 12)
        for row in rows:
            self.assertEqual(row["strike"], 100)
            self.assertEqual(row["expiry_timestamp_ms"], NOW - 10_000 + row["target_days"] * d.DAY)
            self.assertEqual((row["bid_amount"], row["ask_amount"]), (3, 4))
            self.assertEqual(row["exchange_greeks"]["rho"], 0)
            self.assertNotIn("model_greeks", row)
            self.assertFalse(row["executable_quote"] or row["synchronous_chain_join"])

    def test_context_from_same_ticker_only(self):
        s = sample()
        s["attempts"][0]["ticker"]["info"].update(underlying_price=101, index_price=102, mark_iv=25.3)
        s["attempts"][1]["ticker"]["info"].update(underlying_price=False, index_price=None, mark_iv="bad")
        rows, _ = d.validate(s, NOW)
        fields = ("underlying_price", "index_price", "mark_iv_vendor_percent")
        self.assertEqual([rows[0][k] for k in fields], [101, 102, 25.3])
        for row in rows[1:]:
            self.assertEqual([row[k] for k in fields], [None] * 3)

    def test_exchange_clock_boundary_and_duplicate_slots(self):
        s = sample()
        t = s["attempts"][0]["ticker"]
        t["timestamp"] = t["info"]["timestamp"] = NOW - 11_000
        rows, q = d.validate(s, NOW)
        self.assertIn("MIXED_UTC_HOURS", rows[0]["flags"])
        self.assertEqual(q["status"], "PARTIAL")
        s = sample()
        s["attempts"][2]["target_days"] = s["attempts"][0]["target_days"]
        with self.assertRaisesRegex(ValueError, "duplicate slot"):
            d.validate(s, NOW)
        s = sample()
        s["attempts"].append(s["attempts"][0])
        with self.assertRaisesRegex(ValueError, "invalid sample"):
            d.validate(s, NOW)

    def test_selection_requires_paired_fresh_liquidity(self):
        markets = [market("BTC", 7, side) for side in d.SIDES]
        for patch_book in [dict(bid_price=0), dict(creation_timestamp=NOW - 121_000),
                           dict(open_interest=0), dict(underlying_price=200), dict(ask_price=.5)]:
            books = [book(markets[0]), dict(book(markets[1]), **patch_book)]
            self.assertEqual(list(d.choose(markets, books, "BTC", NOW)), [])

    def test_invalid_values_are_quarantined(self):
        cases = [dict(state="closed"), dict(timestamp=NOW - 121_000), dict(timestamp=NOW + 5001),
                 dict(instrument_name="OTHER"), dict(best_bid_amount=0), dict(best_ask_price=.5),
                 dict(greeks={}), dict(greeks=None), dict(best_ask_amount=None)]
        for values in cases:
            s = sample()
            t = s["attempts"][0]["ticker"]
            t["info"].update(values)
            t.update(timestamp=t["info"]["timestamp"], askPrice=t["info"]["best_ask_price"])
            rows, q = d.validate(s, NOW)
            self.assertEqual((q["status"], q["valid_contracts"]), ("PARTIAL", 11))
            self.assertIsNone(rows[0]["exchange_greeks"])
            self.assertIsNone(rows[0]["ask_amount"])
        for key, value in [("gamma", -1), ("vega", True), ("delta", -1), ("rho", float("nan"))]:
            s = sample()
            t = s["attempts"][0]["ticker"]
            t["info"]["greeks"][key] = t[key] = value
            self.assertEqual(d.validate(s, NOW)[1]["status"], "PARTIAL")

    def test_missing_mixed_duplicate_and_wrong_identity(self):
        s = sample()
        s["attempts"] = s["attempts"][:-2]
        self.assertEqual(d.validate(s, NOW)[1]["status"], "PARTIAL")
        s = sample()
        s["started_ms"] = NOW - 11_000
        self.assertEqual(d.validate(s, NOW)[1]["status"], "PARTIAL")
        s = sample()
        s["attempts"][0] = s["attempts"][1]
        with self.assertRaises(ValueError):
            d.validate(s, NOW)
        s = sample()
        s["attempts"][0]["market"]["strike"] = 123
        with self.assertRaises(ValueError):
            d.validate(s, NOW)
        with self.assertRaises(ValueError):
            d.validate(sample(), NOW + 301_000)

    def test_retry_limit_and_no_exception_payload(self):
        with patch.object(d, "clock", return_value=NOW), patch.object(d.time, "sleep"), \
                patch.object(Exchange, "fetch_greeks", side_effect=TimeoutError("PRIVATE_DATA")) as f:
            s = d.fetch(Exchange(), (TimeoutError,))
        self.assertEqual(f.call_count, 16)
        self.assertNotIn("PRIVATE_DATA", json.dumps(s))
        self.assertEqual(d.validate(s, NOW)[1]["valid_contracts"], 0)

    def test_only_verified_complete_receipt_covers_hour(self):
        _, q = d.validate(sample(), NOW)
        with patch.object(writer.pipeline, "rclone"), patch.object(writer.guard, "receipts") as read:
            for bad in [dict(q, status="PARTIAL"), dict(q, lane="crypto_options"),
                        dict(q, valid_contracts=11), dict(q, started_at="2026-01-01T07:59:00Z")]:
                read.return_value = [bad]
                self.assertFalse(writer.covered("unused/", HOUR))
            read.return_value = [q]
            self.assertTrue(writer.covered("unused/", HOUR))
            read.side_effect = ValueError("receipt mismatch")
            with self.assertRaises(ValueError):
                writer.covered("unused/", HOUR)

    def test_readback_must_match_before_commit_and_after_marker(self):
        for fault in ["payload", "marker", None]:
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                batch, _ = writer.build(root, sample(), NOW)
                remote = root / "private"
                def copy(op, src, dest, *args):
                    if op == "copy":
                        exclusions = ["COMMITTED.json"] if args else []
                        shutil.copytree(src, dest, ignore=shutil.ignore_patterns(*exclusions))
                        if not args and fault == "payload":
                            (Path(dest) / "sample.json").write_text("damaged")
                    else:
                        self.assertFalse(Path(dest).exists())
                        shutil.copyfile(src, dest)
                        if not args and fault == "marker":
                            Path(dest).write_text("damaged")
                with patch.object(writer.pipeline, "rclone", side_effect=copy):
                    if fault:
                        with self.assertRaises(ValueError):
                            writer.publish(batch, str(remote) + "/")
                    else:
                        writer.publish(batch, str(remote) + "/")
                dest = remote / "batches" / batch.name
                if fault == "payload":
                    self.assertFalse((dest / "COMMITTED.json").exists())
                else:
                    writer.core.verify(dest)

    def test_disposable_fetch_step(self):
        yml = (Path(__file__).resolve().parents[1] / ".github/workflows/broad_crypto_options.yml").read_text()
        job = yml.split("  ccxt:\n", 1)[1]
        step = job.split("      - name: Sample public")[1].split("      - name: Validate")[0]
        for token in ("secrets.", "DRIVE_", "--volume", "--mount", "--env-file"):
            self.assertNotIn(token, step)
        self.assertIn("ccxt==" + d.VERSION, step)
        self.assertIn("needs: collect", job)
        self.assertIn("continue-on-error: true", job)
        self.assertIn("steps.coverage.outputs.needed == 'true'", step)
