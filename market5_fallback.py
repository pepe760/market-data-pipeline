"""BingX public USD-margined perpetuals. Three bulk GETs, no private API.

https://developers.bingx.com/api-docs/?id=changelog&view=docs
https://developers.bingx.com/api-docs/zh-TW?id=swap-v2-quote-contracts&view=docs
"""
from market5_cex import _indexed, _num, _ticker, _timestamp

_ROOT = "https://open-api.bingx.com/openApi/swap/v2/quote/"
# Conservative native identifier screen, not an exchange-certified asset map.
_TRADFI = ("NCSK", "NCSI", "NCCO", "NCFX")


def _batch(get, name):
    body, received = get(_ROOT + name)
    if not isinstance(body, dict) or str(body.get("code")) != "0" or not _timestamp(received):
        raise ValueError("response")
    data = body.get("data")
    if not isinstance(data, list) or not data:
        raise ValueError("no instruments")
    indexed, bad = _indexed(data, "")
    if not indexed:
        raise ValueError("no identifiable instruments")
    return indexed, int(received), bad


def _row(m, p, book, meta_ms, premium_ms, book_ms):
    key = m["symbol"]
    base, quote = _ticker(m.get("asset")), _ticker(m.get("currency"))
    if key != base + "-" + quote:
        raise ValueError("contract identifier")
    name = m.get("displayName") if isinstance(m.get("displayName"), str) else None
    base, quote = base.upper(), quote.upper()
    other = base.startswith(_TRADFI) or (base.startswith("NC") and bool(name and name != key))
    # updateTime can remain at the last funding boundary for hours. It is
    # neither a quote timestamp nor evidence of a new rate every hour.
    fee_time = _timestamp(p.get("updateTime"))
    next_time = _timestamp(p.get("nextFundingTime"))
    rate = _num(p.get("lastFundingRate"), signed=True)
    hours = _num(p.get("fundingIntervalHours"), positive=True)
    if (not next_time or next_time <= premium_ms or
            (fee_time and (fee_time > premium_ms + 5000 or fee_time >= next_time))):
        rate = None
    return dict(venue="bingx", instrument=key, base=base, quote=quote, product="swap",
                kind="perpetual", expiry_ms=None, status=m["status"], displayName=name,
                noncrypto=other, observed_ms=max(meta_ms, premium_ms, book_ms),
                metadata_observed_ms=meta_ms, exchange_ms=None,
                mark_observed_ms=premium_ms or None, index_observed_ms=premium_ms or None,
                mark=_num(p.get("markPrice"), positive=True), index=_num(p.get("indexPrice"), positive=True),
                book_observed_ms=book_ms or None, book_exchange_ms=_timestamp(book.get("closeTime")),
                bid=_num(book.get("bidPrice"), positive=True), ask=_num(book.get("askPrice"), positive=True),
                bid_size=_num(book.get("bidQty"), positive=True),
                ask_size=_num(book.get("askQty"), positive=True), size_unit="base",
                open_interest=None, oi_unit=None, funding_rate=rate,
                funding_type="lastFundingRate" if rate is not None else None,
                funding_interval_hours=hours, next_funding_ms=next_time,
                funding_observed_ms=premium_ms or None, funding_update_ms=fee_time)


def collect(get):
    """Use listed contracts as authority. Preserve partial observations on feed failure."""
    unavailable = {"bingx": dict(status="UNAVAILABLE", rows=0)}
    try:
        contracts, m, bad = _batch(get, "contracts")
    except (OSError, ValueError):
        return [], unavailable
    try:
        premiums, p, rejected = _batch(get, "premiumIndex")
        bad += rejected
    except (OSError, ValueError):
        premiums, p = {}, 0
    try:
        books, b, rejected = _batch(get, "ticker")
        bad += rejected
    except (OSError, ValueError):
        books, b = {}, 0

    rows = []
    inactive = incomplete = 0
    for symbol, market in contracts.items():
        status = str(market.get("status"))
        if status in ("0", "5", "25", "pause"):
            # Offline, pre-launch, opening prohibited or paused.
            inactive += 1
            continue
        if status != "1" or (symbol not in premiums and symbol not in books):
            bad += 1
            continue
        try:
            row = _row(market, premiums.get(symbol, {}), books.get(symbol, {}), m,
                       p if symbol in premiums else 0, b if symbol in books else 0)
        except ValueError:
            bad += 1
            continue
        if any(row[k] is None for k in ("mark", "index", "bid", "ask", "bid_size", "ask_size",
                                        "book_exchange_ms", "funding_rate", "funding_interval_hours")):
            incomplete += 1
        rows.append(row)
    if not rows:
        return [], unavailable
    orphan = len((premiums.keys() | books.keys()) - contracts.keys())
    return rows, {"bingx": dict(status="PARTIAL" if bad or incomplete or orphan else "OK",
                                rows=len(rows), rejected=bad, inactive=inactive,
                                incomplete=incomplete, unmatched=orphan,
                                limitations=["No bulk OI or mark/index timestamp.",
                                             "Last funding rate is not an hourly forecast.",
                                             "Ticker closeTime is a window clock. TradFi filter uses native IDs."])}
