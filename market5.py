"""Hourly derivative observations, not a consolidated tape or a trading signal."""
from collections import Counter
from datetime import datetime, timezone
import gzip
import json
import math
from pathlib import Path
import sys

from market5_capture import HOUR, LOOKBACK, replay

LANE = "crypto_market5"
METRICS = ("funding_rate", "open_interest", "perp_premium", "dated_basis", "l1_imbalance", "x_perp_premium")
MIN_BASES = 300
YEAR = 365 * 24 * HOUR


def utc(ms):
    return datetime.fromtimestamp(ms / 1000, timezone.utc).isoformat(timespec="milliseconds")


def ticker(base):
    # A label is not a coin identifier. Keep multiplier contracts distinct.
    return {"XBT": "BTC"}.get(base, base)


def scope(row):
    if row.get("noncrypto") or row.get("isRwa") == "YES":
        return "other"
    if row.get("category") in ("Commodities", "Equities", "xStocks", "Indices", "Pre-IPO", "Forex"):
        return "other"
    if row["venue"] == "bitget" and str(row.get("instrumentType")).lower() != "crypto":
        return "other"
    if row["venue"] == "kucoin" and (row.get("marketType") != "CRYPTO"
                                      or row.get("assetClass") != "CRYPTO"):
        return "other"
    if row["venue"] == "bybit" and str(row.get("symbolType") or "").lower() not in ("", "crypto"):
        return "other"
    return "crypto_candidate"


def fresh(r, part, limit=300_000):
    # Missing source clocks are receipt-only. They are not price timestamps.
    obs = r.get(part + "_observed_ms") or r["observed_ms"]
    ts = r.get(part + "_exchange_ms", r["exchange_ms"])
    return ts is None or -5000 <= obs - ts <= limit


def positive(n):
    return type(n) in (float, int) and math.isfinite(n) and n > 0


def derive(r):
    r = dict(r)
    flags = []
    r.update(scope=scope(r), base_label=ticker(r["base"]), l1_imbalance=None,
             perp_premium=None, dated_basis=None, x_perp_premium=None, simple_annual_basis=None)
    if r["exchange_ms"] is None:
        flags.append("receipt_only")
    for part, key in (("oi", "open_interest"), ("funding", "funding_rate")):
        val = r[key]
        if val is not None and (not fresh(r, part) or not math.isfinite(val) or
                                (part == "oi" and val < 0)):
            flags.append(key + "_stale_or_invalid")
            r[key] = None
    mark, index = r["mark"], r["index"]
    if positive(mark) and positive(index) and fresh(r, "mark") and fresh(r, "index"):
        clocks = [r.get(k + "_exchange_ms", r["exchange_ms"]) for k in ("mark", "index")]
        if all(clocks) and abs(clocks[0] - clocks[1]) > 60_000:
            flags.append("mark_index_asynchronous")
        elif r["kind"] == "perpetual":
            r["perp_premium"] = mark / index - 1
        elif r.get("x_perp"):
            # Fixed-term products with periodic funding are a distinct payoff.
            r["x_perp_premium"] = mark / index - 1
        elif r["kind"] == "dated" and (r["expiry_ms"] or 0) > r["observed_ms"]:
            r["dated_basis"] = mark / index - 1
            r["simple_annual_basis"] = r["dated_basis"] * YEAR / (r["expiry_ms"] - r["observed_ms"])
        else:
            flags.append("unconfirmed_maturity")
    else:
        flags.append("missing_or_stale_mark_index")
    bid, ask, b, a = (r[k] for k in ("bid", "ask", "bid_size", "ask_size"))
    if all(map(positive, (bid, ask, b, a))) and ask > bid and fresh(r, "book", 120_000):
        r["l1_imbalance"] = (b - a) / (b + a)
    else:
        flags.append("missing_stale_or_locked_book")
    r["flags"] = flags
    return r


def counts(rows):
    labels = {k: set() for k in (*METRICS, "any")}
    for r in rows:
        if r["scope"] != "crypto_candidate":
            continue
        for k in METRICS:
            if r[k] is not None:
                labels[k].add(r["base_label"])
                labels["any"].add(r["base_label"])
    return {k: len(v) for k, v in labels.items()}


def summarize(tape, rows, stats, events, feeds):
    start, end = tape["start"], tape["end"]
    keys = {(r["venue"], r["instrument"], r.get("product"), r.get("settle")) for r in rows}
    if (len(keys) != len(rows) or not all(start <= r["observed_ms"] <= end for r in rows)
            or len({r["event_id"] for r in events}) != len(events)
            or not all(start - LOOKBACK <= e["event_ms"] < start <= e["received_ms"] <= end for e in events)):
        raise ValueError("identity or timestamp")
    c = counts(rows)
    # A broad order feed may legitimately return zero. An error or truncated response is different.
    ok = [v for v, s in feeds.items() if s["status"] == "OK" and s["pages"] and not s["truncated"]]
    floor = (start // HOUR == end // HOUR and bool({"bitget", "gate"}.intersection(ok))
             and c["dated_basis"] > 0
             and all(c[k] >= MIN_BASES for k in METRICS if k not in ("dated_basis", "x_perp_premium")))
    joint = {r["base_label"] for r in rows if r["scope"] == "crypto_candidate"
             and all(r[k] is not None for k in ("perp_premium", "open_interest", "funding_rate", "l1_imbalance"))}
    return dict(schema_version=1, scope_version=2, lane=LANE, joint_perp_labels=len(joint),
                started_at=utc(start), created_at=utc(end),
                status="USABLE" if floor else "BELOW_FLOOR", coverage="PARTIAL",
                coverage_unit="candidate base labels, not distinct crypto assets",
                rows=len(rows), excluded_other=sum(r["scope"] == "other" for r in rows),
                base_counts=c, per_venue={v: counts([r for r in rows if r["venue"] == v])
                                        for v in sorted({r["venue"] for r in rows})},
                events=len(events), event_classes=dict(Counter(e.get("scope", "unclassified") for e in events)),
                event_scope="observations only, not executed volume",
                event_base_labels=len({ticker(e["base"]) for e in events}),
                liquidation_start=utc(start - LOOKBACK), liquidation_end_exclusive=utc(start),
                healthy_order_feeds=ok, market_sources=stats, liquidation_sources=feeds,
                transport=dict(Counter(x["outcome"] for x in tape["calls"])))


def materialize(path):
    tape, rows, stats, events, feeds = replay(path)
    rows = [derive(r) for r in rows]
    scopes = {(r["venue"], r["instrument"]): r["scope"] for r in rows}
    for event in events:
        event["scope"] = scopes.get((event["venue"], event["instrument"]), "unclassified")
    return rows, events, summarize(tape, rows, stats, events, feeds)


def event_stream(paths):
    """Earliest receipt per fingerprint. Input batches must have passed verify()."""
    seen = {}
    for batch in paths:
        with gzip.open(Path(batch) / "liquidations.jsonl.gz", "rt") as f:
            for line in f:
                r = json.loads(line)
                key = r["event_id"]
                if key not in seen or seen[key]["received_ms"] > r["received_ms"]:
                    seen[key] = r
    return sorted(seen.values(), key=lambda x: (x["event_ms"], x["event_id"]))


if __name__ == "__main__":
    # Local use for deduplicating a bounded set of downloaded, overlapping event windows.
    import intraday15m
    for path in sys.argv[1:]:
        intraday15m.verify(Path(path))
    for event in event_stream(sys.argv[1:]):
        print(json.dumps(event, allow_nan=False))
