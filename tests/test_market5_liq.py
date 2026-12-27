"""Synthetic public wire formats. The test suite never contacts an exchange."""
import json
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import market5_liq as liq

START = 1798000000000
END = START + 7200000


def gate(ts=START):
    return dict(contract="ABC_USDT", time=ts // 1000, order_size="1.50",
                size="-1.5", order_price="4.12", fill_price="4.11987654321098765")


def bitget(ts=START, symbol="ABCUSDT"):
    return dict(symbol=symbol, ts=str(ts), side="buy", amount="0.125", price="12.500")


def response(items, cursor=None):
    return dict(code="00000", data=dict(list=items, cursor=cursor))


def pos(match=0, symbol="tBTCF0:USTF0"):
    return ["pos", 123, START, None, symbol, -2, 1200, None,
            match, 1, None, 1250 if match else None]


def params(url):
    return {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}


class Liquidations(unittest.TestCase):
    def test_venue_units_clock_window_and_snapshot_ids(self):
        def run(received, start):
            def get(url):
                p = params(url)
                if url.startswith(liq._GATE):
                    self.assertLessEqual(int(p["to"]) - int(p["from"]), 3599)
                    return ([gate(), gate()] if int(p["from"]) <= START // 1000 else []), received
                if url.startswith(liq._BITGET):
                    items = {"USDT-FUTURES": [bitget(END), bitget(), bitget(START - 5000)],
                             "USDC-FUTURES": [bitget(symbol="ABCPERP")],
                             "COIN-FUTURES": [bitget(symbol="ABCUSD_CM")]}
                    return response(items[p["category"]]), received
                self.assertEqual(int(p["end"]), END - 1)
                return [[pos()], [pos(1)], [pos(0, "tETHUSD")]], received
            return liq.collect(get, start, END)

        rows, stats = run(END + 1, START)
        json.dumps((rows, stats), allow_nan=False)
        self.assertEqual({s["status"] for s in stats.values()}, {"OK"})
        self.assertEqual(len({r["event_id"] for r in rows}), 8)
        self.assertEqual([r["event_id"] for r in rows],
                         [r["event_id"] for r in run(END + 10000, START - 2000)[0]])
        self.assertTrue(all(r["received_ms"] == END + 1 and r["event_ms"] == START for r in rows))
        g = next(r for r in rows if r["venue"] == "gate")
        self.assertEqual((g["order_size"], g["size"], g["avg_taker_price"]),
                         ("1.5", "-1.5", "4.11987654321098765"))
        self.assertEqual({(r["position_side"], r["base"]) for r in rows if r["venue"] == "bitget"},
                         {("long", "ABC")})
        self.assertEqual({(r["market"], r["base"], r["event_type"]) for r in rows if r["venue"] == "bitfinex"},
                         {("DERIVATIVE", "BTC", "liquidation_trigger"),
                          ("DERIVATIVE", "BTC", "liquidation_market_execution"),
                          ("MARGIN", "ETH", "liquidation_trigger")})

    @patch.object(liq, "_GATE_LIMIT", 3)
    def test_gate_rollover_includes_boundary_second_once(self):
        def get(url):
            if url.startswith(liq._GATE):
                t = int(params(url)["to"]) * 1000
                if t >= START + 3600000:
                    return [], END
                return ([gate(START + 3599000), gate(START + 1000), gate(START + 1000)]
                        if t == START + 3599000 else [gate(START + 1000), gate(START + 1000)]), END
            raise OSError("restricted")
        rows, stats = liq.collect(get, START, END)
        self.assertEqual(len(rows), 3)
        self.assertEqual(stats["gate"]["status"], "OK")
        self.assertEqual(stats["bitfinex"]["status"], "UNAVAILABLE")

    def test_partial_cursor_unavailable_empty_and_malformed(self):
        def get(url):
            if url.startswith(liq._GATE):
                return {"label": "error"}, END
            if url.startswith(liq._BITGET):
                if params(url)["category"] != "USDT-FUTURES":
                    return response([]), END
                return response([bitget(), dict(bitget(), amount="NaN")], "repeat"), END
            return [], END
        rows, stats = liq.collect(get, START, END)
        self.assertEqual(len(rows), 1)
        self.assertEqual(stats["bitget"]["status"], "PARTIAL")
        self.assertTrue(stats["bitget"]["truncated"])
        self.assertEqual(stats["gate"]["status"], "UNAVAILABLE")
        self.assertEqual(stats["bitfinex"]["status"], "OK")
        self.assertIsNone(stats["bitfinex"]["last_event_ms"])

    def test_no_network_no_events_or_fabricated_clock(self):
        def get(url):
            raise OSError("do not log this")
        rows, stats = liq.collect(get, START, END)
        self.assertFalse(rows)
        self.assertTrue(all(s["status"] == "UNAVAILABLE" and s["last_received_ms"] is None
                            for s in stats.values()))
        self.assertNotIn("do not log", json.dumps(stats))

    def test_late_page_failure_retains_only_retrieved_observations(self):
        def get(url):
            if url.startswith(liq._GATE) and int(params(url)["to"]) == END // 1000 - 1:
                return [gate(END - 2000)], END
            raise OSError()
        rows, stats = liq.collect(get, START, END)
        self.assertEqual([r["event_ms"] for r in rows], [END - 2000])
        self.assertEqual(stats["gate"]["status"], "PARTIAL")
        self.assertTrue(stats["gate"]["truncated"])

    def test_seconds_in_millisecond_field_rejected(self):
        def get(url):
            if url.startswith(liq._BITGET):
                return response([bitget(START // 1000)]), END
            raise OSError()
        rows, stats = liq.collect(get, START, END)
        self.assertFalse(rows)
        self.assertEqual(stats["bitget"]["status"], "UNAVAILABLE")
        self.assertEqual(stats["bitget"]["invalid_records"], 3)

    @patch.object(liq, "_BFX_LIMIT", 1)
    @patch.object(liq, "_GATE_LIMIT", 1)
    def test_bounded_and_marked_truncated(self):
        calls = []
        def get(url):
            calls.append(url)
            if url.startswith(liq._GATE):
                return [gate(int(params(url)["to"]) * 1000 - 1000)], END
            if url.startswith(liq._BITGET):
                return response([bitget()], str(len(calls))), END
            return [[pos()]], END
        _, stats = liq.collect(get, START, END)
        self.assertEqual(len(calls), 20)
        self.assertTrue(all(s["status"] == "PARTIAL" and s["truncated"] for s in stats.values()))

    def test_malformed_rows_and_invalid_range(self):
        def get(url):
            if url.startswith(liq._GATE):
                return [dict(gate(), time=END + 1500)], END
            if url.startswith(liq._BITGET):
                return response([None, dict(bitget(), price=True)]), END
            return [["pos"], [None], {}, 1], END
        rows, stats = liq.collect(get, START, END)
        self.assertFalse(rows)
        self.assertTrue(all(s["status"] == "UNAVAILABLE" for s in stats.values()))
        with self.assertRaises(ValueError):
            liq.collect(get, END, START)
