"""Public derivatives snapshots. The caller owns GET, raw archival and asset screening.

Sources: bybit-exchange.github.io/docs/v5/market/{instrument,tickers,open-interest}
www.bitget.com/docs/catalog/market/{market-data,derivatives}
www.kucoin.com/docs-new/rest/futures-trading/market-data/{get-all-symbols,get-all-tickers}
"""
import math
from urllib.parse import quote, unquote

_BYBIT = "https://api.bybit.com/v5/market/"
_BITGET = "https://api.bitget.com/api/v3/market/"
_KUCOIN = "https://api-futures.kucoin.com/api/v1/"
_METADATA = ("symbolType", "instrumentType", "marketRegion", "isRwa", "marketType", "assetClass",
             "subMarketType", "displayName", "fullName", "status", "contractType",
             "type", "isInverse", "settleCurrency", "settleCoin")
_REQUIRED = ("mark", "index", "bid", "ask", "bid_size", "ask_size", "open_interest")


class _Rejected(ValueError):
    """A provider error code, never arbitrary response text."""

    def __init__(self, code):
        self.code = code if isinstance(code, str) and code.isascii() and code.isdigit() and len(code) <= 8 else None


def _num(value, *, signed=False, positive=False):
    if type(value) not in (int, float, str):
        return None
    try:
        x = float(value)
    except (ValueError, OverflowError):
        return None
    if math.isfinite(x) and (signed or x >= 0) and (not positive or x > 0):
        return x


def _timestamp(value, *, ns=False):
    if type(value) not in (str, int):
        return None
    s = str(value)
    if len(s) == (19 if ns else 13) and s.isascii() and s.isdigit() and s[0] != "0":
        return int(s[:13])


def _ticker(value):
    if not isinstance(value, str) or not value or value.strip() != value or not value.isprintable():
        raise ValueError("missing identity")
    return value


def _indexed(items, product):
    """Do not let order of a response resolve conflicting duplicate identities."""
    result, duplicates, rejected = {}, set(), 0
    for item in items:
        try:
            symbol = _ticker(item["symbol"])
            if item.get("category", product) != product:
                raise ValueError("wrong category")
        except (KeyError, ValueError, TypeError):
            rejected += 1
            continue
        if symbol in result:
            duplicates.add(symbol)
        result[symbol] = item
    for symbol in duplicates:
        del result[symbol]
    return result, rejected + len(duplicates)


def _page(get, venue, product, url):
    body, receipt = get(url)
    if not isinstance(body, dict) or not _timestamp(receipt):
        raise ValueError("invalid response")
    cursor, stamp = None, None
    if venue == "bybit":
        result = body.get("result")
        if str(body.get("retCode")) != "0":
            raise _Rejected(str(body.get("retCode")))
        if not isinstance(result, dict) or result.get("category") != product:
            raise ValueError("invalid Bybit result")
        items = result.get("list")
        cursor = result.get("nextPageCursor")
        stamp = _timestamp(body.get("time"))
    else:
        if body.get("code") != ("00000" if venue == "bitget" else "200000"):
            raise _Rejected(body.get("code"))
        items = body.get("data")
    if not isinstance(items, list) or not items or (cursor is not None and not isinstance(cursor, str)):
        raise ValueError("invalid batch")
    return items, int(receipt), stamp, cursor


def _row(venue, product, m, t, meta_ms, ticker_ms, stamp):
    symbol = _ticker(m["symbol"])
    status = m.get("status")
    if venue == "bybit":
        if status in ("PreLaunch", "PendingOpen", "Delivering", "Closed"):
            return None
        if status != "Trading":
            raise ValueError("unknown status")
        kind = {product.title() + "Perpetual": "perpetual",
                product.title() + "Futures": "dated"}[m["contractType"]]
        base, quote_ccy = m["baseCoin"], m["quoteCoin"]
        expiry = _timestamp(m.get("deliveryTime"))
        unit = oi_unit = "quote" if product == "inverse" else "base"
        interval = _num(t.get("fundingIntervalHour"), positive=True)
        if not interval:
            minutes = _num(m.get("fundingInterval"), positive=True)
            interval = minutes / 60 if minutes else None
        next_time = _timestamp(t.get("nextFundingTime"))
    elif venue == "bitget":
        if status in ("listed", "offline"):
            return None
        if status not in ("online", "limit_open", "limit_close", "restrictedAPI"):
            raise ValueError("unknown status")
        kind = {"perpetual": "perpetual", "delivery": "dated"}[m["type"]]
        base, quote_ccy = m["baseCoin"], m["quoteCoin"]
        expiry = _timestamp(m.get("deliveryTime"))
        # The ticker docs don't declare the COIN-M book quantity multiplier.
        unit, oi_unit = ("native" if product == "COIN-FUTURES" else "base"), "base"
        interval = _num(m.get("fundInterval"), positive=True)
        stamp, next_time = _timestamp(t.get("ts")), None
    else:
        if status in ("OpenSoon", "Closed", "Settled", "BeingSettled"):
            return None
        if status != "Open":
            raise ValueError("unknown status")
        base, quote_ccy = m["baseCurrency"], m["quoteCurrency"]
        expiry = _timestamp(m["expireDate"])
        kind = "perpetual" if m["expireDate"] is None else "dated"
        unit = oi_unit = "contracts"
        period = _num(m.get("currentFundingRateGranularity"), positive=True)
        period = period or _num(m.get("fundingRateGranularity"), positive=True)
        interval = period / 3_600_000 if period else None
        next_time = _timestamp(m.get("nextFundingRateDateTime"))
        # allTickers.ts is the event clock for the book only. Contracts
        # supplies mark, index, OI and funding without a source timestamp.
        stamp = _timestamp(t.get("ts"), ns=True)
    ku = venue == "kucoin"
    if kind == "dated":
        quote_expiry = _timestamp(t.get("deliveryTime"))
        if not expiry or (quote_expiry and quote_expiry != expiry):
            raise ValueError("missing or conflicting expiry")
        if expiry <= max(meta_ms, ticker_ms):
            return None
        rate = interval = next_time = None
    else:
        expiry = None
        rate = _num(m.get("fundingFeeRate") if ku else t.get("fundingRate"), signed=True)
    src = m if ku else t
    row = dict(venue=venue, instrument=symbol, base=_ticker(base).upper(),
               quote=_ticker(quote_ccy).upper(), kind=kind, product=product, expiry_ms=expiry,
               observed_ms=max(meta_ms, ticker_ms), exchange_ms=None if ku else stamp,
               metadata_observed_ms=meta_ms, book_observed_ms=ticker_ms or None,
               book_exchange_ms=stamp, mark=_num(src.get("markPrice"), positive=True),
               index=_num(src.get("indexPrice"), positive=True),
               bid=_num(t.get("bestBidPrice" if ku else "bid1Price"), positive=True),
               ask=_num(t.get("bestAskPrice" if ku else "ask1Price"), positive=True),
               bid_size=_num(t.get("bestBidSize" if ku else "bid1Size"), positive=True),
               ask_size=_num(t.get("bestAskSize" if ku else "ask1Size"), positive=True),
               size_unit=unit, open_interest=_num(src.get("openInterest")), oi_unit=oi_unit,
               funding_rate=rate, funding_interval_hours=interval, next_funding_ms=next_time,
               funding_type="current" if rate is not None else None)
    if ku:
        row["multiplier"] = _num(m.get("multiplier"), signed=True)
    row["exchange_clock"] = {"bybit": "tickers_response_time", "bitget": "ticker_ts",
                             "kucoin": None}[venue]
    row.update({k: m[k] for k in _METADATA if isinstance(m.get(k), (str, bool))})
    return row


def _collect_pair(get, venue, product, metadata_url, ticker_url, extra_pages):
    """Join only on native symbol within a single category and snapshot."""
    data, meta_ms, _, cursor = _page(get, venue, product, metadata_url)
    data = list(data)
    seen = set()
    while cursor and cursor not in seen and extra_pages > 0:
        extra_pages -= 1
        seen.add(cursor)
        try:
            page, received, _, cursor = _page(
                get, venue, product, metadata_url + "&cursor=" + quote(unquote(cursor), safe=""))
        except (OSError, ValueError):
            break
        data.extend(page)
        meta_ms = max(received, meta_ms)
    markets, bad = _indexed(data, product)
    if not markets:
        raise ValueError("no valid instruments")
    try:
        ticks, ticker_ms, stamp, _ = _page(get, venue, product, ticker_url)
    except (OSError, ValueError):
        if venue != "kucoin":
            raise
        # KuCoin's contracts feed is itself a market snapshot.
        ticks, ticker_ms, stamp = [], 0, None
    books, bad_books = _indexed(ticks, product)
    rows, missing, incomplete, inactive = [], 0, 0, 0
    for symbol, m in markets.items():
        t = books.get(symbol)
        try:
            row = _row(venue, product, m, t or {}, meta_ms, ticker_ms if t else 0, stamp)
        except (KeyError, TypeError, ValueError):
            bad += 1
            continue
        if row is None:
            inactive += 1
            continue
        if not t:
            missing += 1
            if venue != "kucoin":
                continue
        if row["book_exchange_ms"] is None or any(row[k] is None for k in _REQUIRED) or (
            row["kind"] == "perpetual" and
            (row["funding_rate"] is None or row["funding_interval_hours"] is None)
        ):
            incomplete += 1
        rows.append(row)
    orphan = len(books.keys() - markets.keys())
    partial = cursor or bad or bad_books or orphan or missing or incomplete
    return rows, dict(status=("PARTIAL" if partial else "OK") if rows else "UNAVAILABLE",
                      rows=len(rows), truncated=bool(cursor), invalid=bad + bad_books,
                      missing_tickers=missing, unmatched_tickers=orphan,
                      incomplete=incomplete, inactive=inactive)


def collect(get):
    """Use at most 12 bulk requests before transport retries. No per-symbol calls."""
    pairs = [("kucoin", "futures", _KUCOIN + "contracts/active", _KUCOIN + "allTickers")]
    for p in ("USDT-FUTURES", "COIN-FUTURES", "USDC-FUTURES"):
        pairs.append(("bitget", p, _BITGET + "instruments?category=" + p,
                      _BITGET + "tickers?category=" + p))
    for p in ("linear", "inverse"):
        pairs.append(("bybit", p, _BYBIT + "instruments-info?category=" + p + "&limit=1000",
                      _BYBIT + "tickers?category=" + p))
    remaining = 12

    def fetch(url):
        nonlocal remaining
        if remaining <= 0:
            raise OSError("request budget exhausted")
        remaining -= 1
        return get(url)

    rows, stats = [], {}
    for i, pair in enumerate(pairs):
        key = pair[0] + "_" + pair[1].lower()
        try:
            part, stats[key] = _collect_pair(fetch, *pair, remaining - 2 * (len(pairs) - i))
            rows.extend(part)
        except (OSError, ValueError) as exc:
            stats[key] = dict(status="UNAVAILABLE", rows=0, error=type(exc).__name__)
            if isinstance(exc, _Rejected):
                stats[key].update(error="provider_rejected", provider_code=exc.code)
    return rows, stats
