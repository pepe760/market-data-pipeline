"""Public, credential-free Deribit sampler. Only the fetch process imports CCXT."""
import datetime as dt
import json
import math
import sys
import time

VERSION = "4.5.99"
ASSETS = ("BTC", "ETH")
TENORS = (7, 30, 90)
SIDES = ("call", "put")
GREEKS = ("delta", "gamma", "vega", "theta", "rho")
DAY = 86_400_000
HOUR = 3_600_000
TARGET = len(ASSETS) * len(TENORS) * len(SIDES)
LANE = "crypto_options_ccxt"


def clock():
    return time.time_ns() // 1_000_000


def utc(ms):
    return dt.datetime.fromtimestamp(ms / 1000, dt.timezone.utc)


def finite(x):
    return type(x) in (int, float) and math.isfinite(x)


def positive(x):
    return finite(x) and x > 0


def fresh(ts, observed):
    return type(ts) is int and -5000 <= observed - ts <= 120_000


def market_ok(m, asset):
    if not (m.get("option") and m.get("active") and m.get("inverse")
            and m.get("base") == m.get("settle") == asset and m.get("quote") == "USD"
            and m.get("optionType") in SIDES and positive(m.get("strike"))
            and positive(m.get("contractSize")) and type(m.get("expiry")) is int):
        return False
    info = m.get("info") or {}
    if not (info.get("kind") == "option" and info.get("is_active") is True
            and info.get("base_currency") == info.get("settlement_currency") == info.get("quote_currency") == asset
            and info.get("counter_currency") == "USD" and info.get("instrument_name") == m.get("id")
            and info.get("expiration_timestamp") == m["expiry"] and info.get("strike") == m["strike"]
            and info.get("contract_size") == m["contractSize"] and info.get("option_type") == m["optionType"]):
        return False
    expiry = utc(m["expiry"])
    strike = str(m["strike"]).removesuffix(".0").replace(".", "d")
    suffix = strike + "-" + m["optionType"][0].upper()
    return (m.get("id") == asset + "-" + expiry.strftime("%d%b%y").upper().lstrip("0") + "-" + suffix
            and m.get("symbol") == asset + "/USD:" + asset + "-" + expiry.strftime("%y%m%d") + "-" + suffix.replace("d", "."))


def liquid(book, m, observed):
    bid, ask, forward = (book.get(k) for k in ("bid_price", "ask_price", "underlying_price"))
    return (book.get("instrument_name") == m["id"] and fresh(book.get("creation_timestamp"), observed)
            and positive(bid) and positive(ask) and bid <= ask and positive(forward)
            and abs(m["strike"] / forward - 1) <= .10 and positive(book.get("open_interest")))


def choose(markets, books, asset, observed):
    """Use the nearest paired two-sided strike per expiry, then choose unique expiries."""
    eligible = {m["id"]: m for m in markets if market_ok(m, asset) and m["expiry"] > observed}
    pairs = {}
    for book in books:
        m = eligible.get(book.get("instrument_name"))
        if m and liquid(book, m, observed):
            pair = pairs.setdefault((m["expiry"], m["strike"]), {})
            if m["optionType"] in pair:
                raise ValueError("duplicate summary")
            pair[m["optionType"]] = (m, book)
    available = {k for k, pair in pairs.items() if len(pair) == 2}
    for tenor in TENORS:
        if not available:
            break

        def distance(key):
            expiry, strike = key
            books = [b for _, b in pairs[key].values()]
            return (abs(expiry - observed - tenor * DAY), expiry,
                    max(abs(strike / b["underlying_price"] - 1) for b in books),
                    -min(b["open_interest"] for b in books), strike)

        key = min(available, key=distance)
        available = {k for k in available if k[0] != key[0]}
        for side in SIDES:
            m, book = pairs[key][side]
            yield dict(asset=asset, target_days=tenor, market=m, summary=book, summary_received_ms=observed)


def fetch(exchange, retryable=()):
    sample = dict(ccxt_version=VERSION, started_ms=clock(), attempts=[], failed_assets=[], retries=0)
    markets = exchange.load_markets(params={"currency": "any", "kind": "option", "expired": False})
    for asset in ASSETS:
        try:
            books = exchange.publicGetGetBookSummaryByCurrency({"currency": asset, "kind": "option"})["result"]
            chosen = list(choose(markets.values(), books, asset, clock()))
        except Exception:
            sample["failed_assets"].append(asset)
            continue
        for item in chosen:
            item["requested_ms"] = clock()
            item["ticker"] = None
            for attempt in range(2):
                try:
                    item["ticker"] = exchange.fetch_greeks(item["market"]["symbol"])
                    break
                except retryable:
                    if attempt or sample["retries"] >= 4:
                        break
                    sample["retries"] += 1
                    time.sleep(1.5)
                except Exception:
                    break
            item["observed_ms"] = clock()
            sample["attempts"].append(item)
    return sample


def normalize(item, started):
    m, asset, tenor = item["market"], item["asset"], item["target_days"]
    summary_at, requested, observed = (item[k] for k in ("summary_received_ms", "requested_ms", "observed_ms"))
    if not (asset in ASSETS and tenor in TENORS and market_ok(m, asset)
            and started <= summary_at <= requested <= observed < m["expiry"]
            and liquid(item["summary"], m, summary_at)):
        raise ValueError("invalid selection")
    ticker = item.get("ticker") if isinstance(item.get("ticker"), dict) else {}
    info = ticker.get("info") if isinstance(ticker.get("info"), dict) else {}
    flags = []
    if not ticker:
        flags.append("FETCH_FAILED")
    if ticker.get("symbol") != m["symbol"] or info.get("instrument_name") != m["id"]:
        flags.append("INSTRUMENT_MISMATCH")
    stamp = info.get("timestamp")
    if not fresh(stamp, observed) or stamp != ticker.get("timestamp"):
        flags.append("INVALID_TICKER_CLOCK")
    if (started // HOUR != observed // HOUR
            or (type(stamp) is int and stamp // HOUR != observed // HOUR)):
        flags.append("MIXED_UTC_HOURS")
    greeks = info.get("greeks") if isinstance(info.get("greeks"), dict) else {}
    if (not all(finite(greeks.get(k)) and greeks[k] == ticker.get(k) for k in GREEKS)
            or not (-1 <= greeks["delta"] <= 1) or greeks["gamma"] < 0 or greeks["vega"] < 0
            or (greeks["delta"] < 0 if m["optionType"] == "call" else greeks["delta"] > 0)):
        flags.append("INVALID_GREEKS")
    fields = {"bidPrice": "best_bid_price", "askPrice": "best_ask_price",
              "bidSize": "best_bid_amount", "askSize": "best_ask_amount"}
    if (info.get("state") != "open"
            or not all(positive(info.get(k)) and info[k] == ticker.get(u) for u, k in fields.items())
            or info["best_bid_price"] > info["best_ask_price"]):
        flags.append("INVALID_BBO")
    # Rejected values remain in the private source payload only.
    def context(key):
        value = info.get(key)
        return value if not flags and finite(value) else None

    return dict(source="Deribit/public/ticker via CCXT.fetch_greeks", instrument=m["id"], symbol=m["symbol"],
                underlying_asset=asset, option_type=m["optionType"], target_days=tenor,
                expiry_timestamp_ms=m["expiry"], strike=m["strike"], strike_currency="USD",
                premium_currency=asset, settlement_currency=asset, contract_size=m["contractSize"],
                selection_summary_timestamp_ms=item["summary"]["creation_timestamp"],
                selection_summary_observed_at=utc(summary_at).isoformat(),
                requested_at=utc(requested).isoformat(), observed_at=utc(observed).isoformat(),
                exchange_timestamp_ms=stamp, exchange_greeks={k: greeks[k] for k in GREEKS} if not flags else None,
                underlying_price=context("underlying_price"), index_price=context("index_price"),
                mark_iv_vendor_percent=context("mark_iv"),
                bid=info.get("best_bid_price") if not flags else None, ask=info.get("best_ask_price") if not flags else None,
                bid_amount=info.get("best_bid_amount") if not flags else None,
                ask_amount=info.get("best_ask_amount") if not flags else None,
                amount_unit="DERIBIT_NATIVE_AMOUNT", executable_quote=False, synchronous_chain_join=False, flags=flags)


def validate(sample, now):
    attempts = sample["attempts"]
    start = sample["started_ms"]
    if (sample["ccxt_version"] != VERSION or not 0 < len(attempts) <= TARGET <= 12
            or type(start) is not int or not 0 <= now - start <= 5 * 60_000):
        raise ValueError("invalid sample")
    rows = [normalize(item, start) for item in attempts]
    if (len({r["instrument"] for r in rows}) != len(rows)
            or max(item["observed_ms"] for item in attempts) > now):
        raise ValueError("duplicate or future")
    pairs = {}
    for r in rows:
        slot = (r["underlying_asset"], r["target_days"])
        pair = pairs.setdefault(slot, {})
        if r["option_type"] in pair:
            raise ValueError("duplicate slot")
        pair[r["option_type"]] = (r["expiry_timestamp_ms"], r["strike"])
    for asset in ASSETS:
        expiries = []
        for tenor in TENORS:
            pair = pairs.get((asset, tenor))
            if pair:
                if set(pair) != set(SIDES) or pair["call"] != pair["put"]:
                    raise ValueError("unpaired")
                expiries.append(pair["call"][0])
        if len(set(expiries)) != len(expiries):
            raise ValueError("repeated maturity")
    good = sum(not r["flags"] for r in rows)
    quality = dict(schema_version=1, lane=LANE, ccxt_version=VERSION, created_at=rows[-1]["observed_at"],
                   started_at=utc(start).isoformat(), contracts=len(rows), valid_contracts=good, target=TARGET,
                   status="COMPLETE" if good == TARGET and not sample["failed_assets"] else "PARTIAL",
                   ticker_retries=sample["retries"], scope="BTC_ETH_PAIRED_NEAR_ATM_SAMPLE",
                   independent_crosscheck="PENDING")
    return rows, quality


if __name__ == "__main__":
    import ccxt
    if ccxt.__version__ != VERSION:
        raise SystemExit(1)
    exchange = ccxt.deribit({"enableRateLimit": True, "rateLimit": 250, "timeout": 7000})
    json.dump(fetch(exchange, (ccxt.NetworkError,)), sys.stdout, allow_nan=False)
