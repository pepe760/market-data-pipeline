"""Public bulk derivatives feeds. The caller owns HTTP, raw storage and asset screening.

https://docs.kraken.com/api-reference/market-data/get-tickers
https://www.gate.com/docs/developers/apiv4/en/futures/
https://www.gate.com/docs/developers/apiv4/en/delivery/
https://www.okx.com/docs-v5/en/ (public data, market data)
"""
import math
from collections import Counter
from datetime import datetime


_KRAKEN = "https://futures.kraken.com/derivatives/api/v3/"
_GATE = "https://api.gateio.ws/api/v4/"
_OKX = "https://www.okx.com/api/v5/"


def _num(x, *, signed=False, positive=False):
    if type(x) not in (int, float, str):
        return None
    try:
        x = float(x)
    except (ValueError, OverflowError):
        return None
    if math.isfinite(x) and (signed or x >= 0) and (not positive or x > 0):
        return x


def _ms(x, seconds=False):
    x = _num(x)
    if x is not None:
        x = x * 1000 if seconds else x
        if 10**12 <= x < 10**13 and x.is_integer():
            return int(x)


def _iso(x):
    try:
        dt = datetime.fromisoformat(x)
        if dt.tzinfo:
            return _ms(round(dt.timestamp() * 1000))
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def _page(get, url, key, problems, product=None):
    """Reject ambiguous joins. Leave optional sources empty on a transport/API failure."""
    try:
        data, received = get(url)
        stamp = None
        if url.startswith(_KRAKEN):
            if not isinstance(data, dict) or data.get("result") != "success":
                raise ValueError("Kraken response")
            stamp = _iso(data.get("serverTime"))
            data = data.get(url.rsplit("/", 1)[-1])
        elif url.startswith(_OKX):
            if not isinstance(data, dict) or str(data.get("code")) != "0":
                raise ValueError("OKX response")
            data = data.get("data")
        if not isinstance(data, list) or not _ms(received):
            raise ValueError("batch")
    except (OSError, ValueError) as exc:
        problems.append(url.rsplit("/", 1)[-1] + ":" + type(exc).__name__)
        return {}, None, None
    indexed, duplicates = {}, set()
    for item in data:
        symbol = item.get(key) if isinstance(item, dict) else None
        if (not isinstance(symbol, str) or not symbol.strip()
                or (product and item.get("instType", product) != product)):
            problems.append("invalid identity")
            continue
        if symbol in indexed:
            duplicates.add(symbol)
        indexed[symbol] = item
    for symbol in duplicates:
        del indexed[symbol]
        problems.append("duplicate identity")
    return indexed, int(received), stamp


def _row(venue, symbol, pair, perp, received, stamp, mark, index, bid, ask, bid_size, ask_size, oi,
         expiry=None, rate=None, hours=None, next_ms=None, funding_type="current", **extra):
    base, quote = pair
    if not base or not quote:
        raise ValueError("empty pair")
    rate = _num(rate, signed=True)
    return dict(venue=venue, instrument=symbol, base=base.upper(), quote=quote.upper(),
                kind="perpetual" if perp else "dated", expiry_ms=None if perp else expiry,
                observed_ms=received, exchange_ms=stamp, mark=_num(mark, positive=True),
                index=_num(index, positive=True), bid=_num(bid, positive=True), ask=_num(ask, positive=True),
                bid_size=_num(bid_size, positive=True), ask_size=_num(ask_size, positive=True),
                size_unit="contracts",
                open_interest=_num(oi), oi_unit="contracts", funding_rate=rate,
                funding_interval_hours=hours, next_funding_ms=next_ms,
                funding_type=funding_type if rate is not None else None, **extra)


def _stats(rows, problems, inactive=0, empty=False):
    needed = ("mark", "index", "bid", "ask", "bid_size", "ask_size", "open_interest")
    incomplete = sum(any(r[k] is None for k in needed) or
                     (r["expiry_ms"] is None if r["kind"] == "dated" else
                      r["funding_rate"] is None or r["funding_interval_hours"] is None)
                     for r in rows)
    status = "PARTIAL" if problems or incomplete else "OK"
    if not rows and not empty:
        status = "UNAVAILABLE"
    return dict(status=status, rows=len(rows), incomplete=incomplete, inactive=inactive,
                issues=dict(Counter(problems)))


def _kraken(get):
    rows, problems, inactive = [], [], 0
    ticks, received, stamp = _page(get, _KRAKEN + "tickers", "symbol", problems)
    if ticks:
        meta, mt, _ = _page(get, _KRAKEN + "instruments", "symbol", problems)
    for symbol, t in ticks.items():
        m = meta.get(symbol, {})
        if t.get("suspended") or m.get("isExpired") or m.get("tradeable") is False:
            inactive += 1
            continue
        if not m:
            problems.append("missing metadata")
        perp = t.get("tag") == "perpetual"
        expiry = _iso(m.get("lastTradingTime"))
        if not perp and not (expiry or symbol.startswith(("FF_", "FI_"))):
            problems.append("unknown contract type")
            continue
        if expiry and expiry <= max(mt or 0, received):
            inactive += 1
            continue
        # fundingRate is an absolute hourly amount. Never divide by a later spot price.
        try:
            rows.append(_row(
                "kraken", symbol, t["pair"].split(":"), perp, max(mt or 0, received), stamp,
                t.get("markPrice"), t.get("indexPrice"), t.get("bid"), t.get("ask"),
                t.get("bidSize"), t.get("askSize"), t.get("openInterest"), expiry,
                t.get("relativeFundingRate") if perp else None, 1.0 if perp else None,
                funding_rate_prediction=_num(t.get("relativeFundingRatePrediction"), signed=True),
                contract_size=_num(m.get("contractSize")), tradfi=m.get("tradfi"),
                noncrypto=m.get("tradfi") is True, category=m.get("category"),
                metadata_observed_ms=mt, book_observed_ms=received, book_exchange_ms=stamp))
        except (ValueError, KeyError, AttributeError):
            problems.append("invalid pair")
    return rows, _stats(rows, problems, inactive)


def _gate(get, product, settle):
    rows, problems, inactive = [], [], 0
    root = _GATE + product + "/" + settle + "/"
    perp = product == "futures"
    ticks, received, _ = _page(get, root + "tickers", "contract", problems)
    if not ticks:
        # BTC delivery can have no listed contracts. An HTTP or schema error is different.
        empty = not perp and received is not None and not problems
        return [], _stats([], problems, empty=empty)
    meta, mt, _ = _page(get, root + "contracts", "name", problems)
    for symbol, t in ticks.items():
        m = meta.get(symbol, {})
        if not m:
            problems.append("missing metadata")
        expiry = _ms(m.get("expire_time"), seconds=True)
        if (expiry and expiry <= max(mt or 0, received)) or m.get("status") in ("delisted", "prelaunch"):
            inactive += 1
            continue
        pair = symbol if perp else symbol.rsplit("_", 1)[0]
        if m.get("underlying", pair) != pair:
            problems.append("invalid underlying")
            continue
        period = _num(m.get("funding_interval"), positive=True) if perp else None
        stamp = _ms(t.get("cur_time"))
        asset = m.get("contract_type")
        # position_size is long-side OI. Perpetual total_size can count BOTH sides.
        try:
            rows.append(_row(
                "gate", symbol, pair.rsplit("_", 1), perp, max(mt or 0, received), stamp,
                t.get("mark_price"), t.get("index_price"), t.get("highest_bid"), t.get("lowest_ask"),
                t.get("highest_size"), t.get("lowest_size"), m.get("position_size"), expiry,
                t.get("funding_rate") if perp else None, period / 3600 if period else None,
                _ms(m.get("funding_next_apply"), seconds=True) if perp else None,
                metadata_observed_ms=mt, book_observed_ms=received, book_exchange_ms=stamp,
                oi_observed_ms=mt, settle=settle.upper(), multiplier=_num(m.get("quanto_multiplier")),
                contract_type=asset, noncrypto=asset in ("stocks", "indices", "commodities", "metals", "forex"),
                is_pre_market=m.get("is_pre_market"), in_delisting=m.get("in_delisting")))
        except ValueError:
            problems.append("invalid pair")
    return rows, _stats(rows, problems, inactive)


def _okx(get, remaining):
    books, issues, received = {}, {}, {}
    counts = Counter()
    for product in ("SWAP", "FUTURES"):
        issues[product] = []
        books[product], received[product], _ = _page(
            get, _OKX + "market/tickers?instType=" + product, "instId", issues[product], product)
        for symbol in books[product]:
            parts = symbol.rsplit("-", 2)
            if len(parts) == 3 and parts[1] in ("USD", "USD_UM", "USD_UM_XPERP", "USDT", "USDC", "BTC"):
                counts[parts[1].split("_", 1)[0]] += 1
    common, indices = [], {}
    if any(books.values()):
        rates, rt, _ = _page(get, _OKX + "public/funding-rate?instId=ANY", "instId", common)
        # Two ticker calls, one funding call and three more calls per live type.
        index_limit = remaining - 3 - 3 * sum(bool(b) for b in books.values())
        for quote, _ in counts.most_common(index_limit):
            indices[quote] = _page(get, _OKX + "market/index-tickers?quoteCcy=" + quote,
                                   "instId", common)
    for product, ticks in books.items():
        rows, problems, inactive = [], issues[product], 0
        if not ticks:
            yield product, rows, _stats(rows, problems)
            continue
        problems.extend(common)
        def feed(name):
            return _page(get, _OKX + "public/" + name + "?instType=" + product,
                         "instId", problems, product)[:2]
        meta, mt = feed("instruments")
        marks, pt = feed("mark-price")
        oi, ot = feed("open-interest")
        perp = product == "SWAP"
        for symbol, t in ticks.items():
            m = meta.get(symbol, {})
            if not m:
                # The public ticker stream includes TEST instruments absent from
                # the listed universe. No category or expiry may be inferred.
                problems.append("missing metadata")
                continue
            if m.get("state") in ("preopen", "suspend", "expired", "settling"):
                inactive += 1
                continue
            parts = symbol.rsplit("-", 2)
            if len(parts) != 3 or (parts[-1] == "SWAP") != perp:
                problems.append("invalid instrument")
                continue
            base, family, _ = parts
            # USD_UM and USD_UM_XPERP have different settlements and maturity
            # profiles. Both use a USD-quoted index, keyed by the native uly.
            quote = family.split("_", 1)[0]
            idx, it, _ = indices.get(quote, ({}, None, None))
            underlying = m.get("uly") or base + "-" + quote
            if underlying != base + "-" + quote:
                problems.append("invalid underlying")
                continue
            index = idx.get(underlying, {})
            mark, interest, funding = marks.get(symbol, {}), oi.get(symbol, {}), rates.get(symbol, {})
            # Funding applies also to X-Perps in FUTURES. fundingTime is the upcoming
            # settlement. nextFundingTime is used only to determine the interval.
            ft = _ms(funding.get("fundingTime"))
            nf = _ms(funding.get("nextFundingTime"))
            period = (nf - ft) / 3600000 if ft and nf and nf > ft else None
            observed = max(received[product], mt or 0, pt or 0, ot or 0, (it or 0) if index else 0,
                           (rt or 0) if funding else 0)
            expiry = _ms(m.get("expTime"))
            if expiry and expiry <= observed:
                inactive += 1
                continue
            category = m.get("instCategory")
            if not base or not quote:
                problems.append("invalid pair")
                continue
            rows.append(_row(
                "okx", symbol, (base, quote), perp, observed, _ms(t.get("ts")),
                mark.get("markPx"), index.get("idxPx"), t.get("bidPx"), t.get("askPx"),
                t.get("bidSz"), t.get("askSz"), interest.get("oi"), expiry,
                funding.get("fundingRate"), period, ft, "predicted",
                metadata_observed_ms=mt, book_observed_ms=received[product], book_exchange_ms=_ms(t.get("ts")),
                mark_observed_ms=pt, mark_exchange_ms=_ms(mark.get("ts")),
                oi_observed_ms=ot, oi_exchange_ms=_ms(interest.get("ts")),
                index_observed_ms=it if index else None, index_exchange_ms=_ms(index.get("ts")),
                funding_observed_ms=rt if funding else None, funding_exchange_ms=_ms(funding.get("ts")),
                instCategory=category, noncrypto=category in ("3", "4", "5", "6"),
                x_perp=family.endswith("_XPERP"), settle=m.get("settleCcy"),
                contract_value=_num(m.get("ctVal")), contract_value_ccy=m.get("ctValCcy")))
        yield product, rows, _stats(rows, problems, inactive)


def collect(get):
    """Collect at most 22 bulk requests. Never substitute a different instrument or exchange."""
    remaining = 22

    def fetch(url):
        nonlocal remaining
        if remaining <= 0:
            raise OSError("request limit")
        remaining -= 1
        return get(url)

    rows, info = _kraken(fetch)
    stats = {"kraken": info}
    for product, settlements in (("futures", ("usdt", "btc", "usd1")), ("delivery", ("usdt", "btc"))):
        for settle in settlements:
            part, info = _gate(fetch, product, settle)
            stats[f"gate_{product}_{settle}"] = info
            rows.extend(part)
    for product, part, info in _okx(fetch, remaining):
        rows.extend(part)
        stats["okx_" + product.lower()] = info
    return rows, stats
