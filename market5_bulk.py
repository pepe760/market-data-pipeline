"""Two additional public bulk markets. Never infer a missing size or borrow an index."""
from market5_cex import _num, _timestamp, _indexed


def mexc(get):
    root = "https://api.mexc.com/api/v1/contract/"
    def load(action):
        data, receipt = get(root + action)
        if data.get("success") is not True or data.get("code") != 0 or not data.get("data"):
            raise ValueError("MEXC response")
        markets, rejected = _indexed(data["data"], "")
        return markets, receipt, rejected

    meta, m, bad = load("detail")
    ticks, t, invalid = load("ticker")
    rows = []
    for key, item in meta.items():
        if item.get("state") != 0 or item.get("futureType") != 1:
            continue
        tick = ticks.get(key)
        if not tick or not item.get("baseCoin") or not item.get("quoteCoin"):
            bad += 1
            continue
        labels = [str(x).removeprefix("mc-trade-zone-").lower() for x in item.get("conceptPlate") or ()]
        rate = _num(tick.get("fundingRate"), signed=True)
        rows.append(dict(venue="mexc", instrument=key, base=item["baseCoin"].upper(),
                         quote=item["quoteCoin"].upper(), kind="perpetual", expiry_ms=None,
                         observed_ms=max(m, t), metadata_observed_ms=m,
                         exchange_ms=None, last_trade_ms=_timestamp(tick.get("timestamp")),
                         mark=_num(tick.get("fairPrice"), positive=True),
                         index=_num(tick.get("indexPrice"), positive=True),
                         bid=_num(tick.get("bid1"), positive=True), ask=_num(tick.get("ask1"), positive=True),
                         bid_size=None, ask_size=None, size_unit=None,
                         open_interest=_num(tick.get("holdVol")), oi_unit="contracts",
                         contract_size=_num(item.get("contractSize"), positive=True),
                         funding_rate=rate, funding_interval_hours=None, next_funding_ms=None,
                         funding_type="current" if rate is not None else None, zones=labels,
                         noncrypto=bool(set(labels) & {"tradfi", "stock", "forex", "commodities",
                                                      "etf", "preipo", "stockindex", "prediction"})))
    return rows, bad + invalid, ["No BBO sizes. Timestamp is trade time, not a quote clock."]


def binance(get):
    root = "https://fapi.binance.com/fapi/v1/"
    info, m = get(root + "exchangeInfo")
    meta, bad = _indexed(info["symbols"], "")
    data, t = get(root + "premiumIndex")
    ticks, invalid = _indexed(data, "")
    limits = ["USD-M bulk feed has no OI. Book times are last updates."]
    try:
        data, b = get(root + "ticker/bookTicker")
        books, rejected = _indexed(data, "")
        bad += rejected
    except (ValueError, OSError, TypeError):
        books, b = {}, 0
        bad += 1
        limits.append("Book feed unavailable.")
    rows = []
    for key, item in meta.items():
        if item.get("status") != "TRADING":
            continue
        tick, book = ticks.get(key), books.get(key, {})
        perp = item.get("contractType") in ("PERPETUAL", "PERPETUAL_DELIVERING")
        expiry = None if perp else _timestamp(item.get("deliveryDate"))
        if not tick or not perp and (not expiry or expiry <= max(t, b)):
            bad += 1
            continue
        rate = _num(tick.get("lastFundingRate"), signed=True) if perp else None
        rows.append(dict(venue="binance", instrument=key, base=item["baseAsset"].upper(),
                         quote=item["quoteAsset"].upper(), kind="perpetual" if perp else "dated",
                         expiry_ms=expiry, observed_ms=max(m, t, b), metadata_observed_ms=m,
                         exchange_ms=_timestamp(tick.get("time")), book_exchange_ms=_timestamp(book.get("time")),
                         book_observed_ms=b or None, mark=_num(tick.get("markPrice"), positive=True),
                         index=_num(tick.get("indexPrice"), positive=True),
                         bid=_num(book.get("bidPrice"), positive=True), ask=_num(book.get("askPrice"), positive=True),
                         bid_size=_num(book.get("bidQty"), positive=True), ask_size=_num(book.get("askQty"), positive=True),
                         size_unit="base", open_interest=None, oi_unit=None, funding_rate=rate,
                         funding_interval_hours=None, next_funding_ms=_timestamp(tick.get("nextFundingTime")),
                         funding_type="lastFundingRate" if rate is not None else None,
                         underlying_type=item.get("underlyingType"),
                         noncrypto=item.get("underlyingType") not in (None, "COIN")))
    return rows, bad + invalid, limits


def collect(get):
    rows, stats = [], {}
    for name, loader in (("mexc", mexc), ("binance", binance)):
        try:
            group, bad, limits = loader(get)
            if not group:
                raise ValueError("no instruments")
            rows.extend(group)
            stats[name] = dict(status="PARTIAL" if bad else "OK", rows=len(group),
                               rejected=bad, limitations=limits)
        except (OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError):
            stats[name] = dict(status="UNAVAILABLE", rows=0)
    return rows, stats
