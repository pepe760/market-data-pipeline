"""Bounded public liquidation history for the hourly research collector.

Gate   https://www.gate.com/docs/developers/apiv4/en/futures/ (liq_orders)
Bitget https://www.bitget.com/docs/catalog/market/derivatives (liquidations)
BFX    https://docs.bitfinex.com/reference/rest-public-liquidations

Status describes retrieval, never venue completeness. Count observations by
event_id across overlapping files, keeping the earliest receipt. Do not sum
triggers with matches or convert position/order sizes to executed volume.
"""
from collections import Counter
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import json
from urllib.parse import urlencode

_GATE = "https://api.gateio.ws/api/v4/futures/usdt/liq_orders"
_BITGET = "https://api.bitget.com/api/v3/market/liquidations"
_BFX = "https://api-pub.bitfinex.com/v2/liquidations/hist"
_GATE_LIMIT = 1000
_BITGET_LIMIT = 100
_BFX_LIMIT = 500
_BAD_ROW = (KeyError, TypeError, ValueError, IndexError, InvalidOperation, OverflowError)


def _number(value):
    # Keep source decimals as strings. A binary float conversion loses price
    # precision and can incorrectly merge two distinct orders.
    n = Decimal(str(value))
    if not n.is_finite() or abs(n.adjusted()) > 100:
        raise ValueError("number")
    s = format(n, "f")
    return s.rstrip("0").rstrip(".") if "." in s else s


def _positive_int(value):
    number = int(_number(value))
    if number <= 0:
        raise ValueError("positive integer")
    return number


def _instrument(symbol, suffix):
    if not isinstance(symbol, str) or not symbol.endswith(suffix) or len(symbol) <= len(suffix):
        raise ValueError("symbol")
    return symbol[:-len(suffix)].upper()


def _gate_row(item):
    symbol = item["contract"]
    return dict(instrument=symbol, base=_instrument(symbol, "_USDT"),
                event_ms=1000 * _positive_int(item["time"]), time_resolution_ms=1000,
                market="USDT_PERPETUAL", event_type="liquidation_order",
                size=_number(item["size"]), size_unit="signed_position_contracts",
                order_size=_number(item["order_size"]), order_size_unit="signed_contracts",
                price=_number(item["order_price"]), price_type="order_price",
                avg_taker_price=_number(item["fill_price"]) if item.get("fill_price") is not None else None)


def _bitget_row(item, category):
    symbol = item["symbol"]
    suffix = {"USDT": "USDT", "USDC": "PERP", "COIN": "USD_CM"}[category]
    if category == "USDC" and symbol.endswith("USDC"):
        suffix = "USDC"
    return dict(instrument=symbol, base=_instrument(symbol, suffix),
                event_ms=_positive_int(item["ts"]), time_resolution_ms=1,
                market=category + "-FUTURES", event_type="liquidation_order",
                position_side={"buy": "long", "sell": "short"}[item["side"]],
                size=_number(item["amount"]),
                size_unit="base" if category != "COIN" else "reported_amount_unit_unverified",
                price=_number(item["price"]), price_type="liquidation_price")


def _bfx_row(item):
    symbol = item[4]
    if item[0] != "pos" or not isinstance(symbol, str) or not symbol.startswith("t"):
        raise ValueError("position")
    pair = symbol[1:]
    if ":" in pair:
        asset, quote = pair.split(":", 1)
    else:
        asset, quote = pair[:3], pair[3:]
    derivative = asset.endswith("F0") and quote.endswith("F0")
    base = asset[:-2] if derivative else asset
    if not base or not quote or (":" not in pair and len(pair) != 6):
        raise ValueError("pair")
    acquired = item[11] if len(item) > 11 else None
    return dict(instrument=symbol, base=base.upper(), event_ms=_positive_int(item[2]),
                time_resolution_ms=1, position_id=str(_positive_int(item[1])),
                market="DERIVATIVE" if derivative else "MARGIN",
                event_type={0: "liquidation_trigger", 1: "liquidation_market_execution"}[item[8]],
                size=_number(item[5]), size_unit="signed_position_amount",
                entry_price=_number(item[6]) if item[6] is not None else None,
                is_market_sold={0: 0, 1: 1}[item[9]],
                price=_number(acquired) if acquired is not None else None,
                price_type="price_acquired")


class _Feed:
    def __init__(self, get, venue, start, end, limits):
        self.get = get
        self.venue = venue
        self.start, self.end = start, end
        self.rows = {}
        self.stats = dict(requests=0, pages=0, invalid_records=0,
                          start_ms=start, end_ms_exclusive=end,
                          first_received_ms=None, last_received_ms=None,
                          truncated=False, issues=[], limitations=limits + [
                              "Published observations only. No event does not establish zero liquidations.",
                              "Synthetic IDs preserve multiplicity per page. Corrections and identical records across page boundaries may affect deduplication."])

    def issue(self, reason, truncated=False):
        if reason not in self.stats["issues"]:
            self.stats["issues"].append(reason)
        if truncated:
            self.stats["truncated"] = True

    def fetch(self, base, params, unpack):
        self.stats["requests"] += 1
        try:
            body, received = self.get(base + "?" + urlencode(params))
            received = _positive_int(received)
            if received < self.end:
                self.issue("request_window_after_receipt")
            if self.stats["first_received_ms"] is None:
                self.stats["first_received_ms"] = received
            self.stats["last_received_ms"] = received
            data, cursor = unpack(body)
            if not isinstance(data, list):
                raise ValueError("page")
        except OSError:
            self.issue("request_failed", self.stats["pages"] > 0)
            return None
        except _BAD_ROW:
            self.issue("invalid_response", self.stats["pages"] > 0)
            return None
        self.stats["pages"] += 1
        return data, cursor, received

    def add(self, items, received, parse):
        occurrence = Counter()
        times = []
        for item in items:
            try:
                row = parse(item)
                ts = row["event_ms"]
                if ts > received or (self.start >= 10**12 and ts < 10**12):
                    raise ValueError("invalid event clock")
            except _BAD_ROW:
                self.stats["invalid_records"] += 1
                self.issue("invalid_record")
                continue
            times.append(ts)
            if not self.start <= ts < self.end:
                continue
            # Public order feeds omit order IDs. Include position ID on BFX,
            # and distinguish multiple identical observations within one page.
            digest = sha256(json.dumps(row, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
            occurrence[digest] += 1
            uid = f"{self.venue}:{digest}:{occurrence[digest]}"
            self.rows.setdefault(uid, dict(row, event_id=uid, venue=self.venue, received_ms=received))
        return times

    def finish(self):
        times = [x["event_ms"] for x in self.rows.values()]
        s = self.stats
        available = s["pages"] and (times or not s["invalid_records"])
        s.update(status=("PARTIAL" if s["issues"] else "OK") if available else "UNAVAILABLE",
                 events=len(times), first_event_ms=min(times, default=None),
                 last_event_ms=max(times, default=None))


def _gate(feed):
    # Seconds, both boundaries inclusive. Work backwards, refetching the entire
    # boundary second of a capped page to avoid losing simultaneous records.
    first = (feed.start + 999) // 1000
    last = (feed.end - 1) // 1000
    while last >= first:
        if feed.stats["requests"] >= 10:
            feed.issue("gate_page_cap", True)
            break
        lo = max(first, last - 3599)
        page = feed.fetch(_GATE, {"from": lo, "to": last, "limit": _GATE_LIMIT}, lambda x: (x, None))
        if page is None:
            break
        items, _, received = page
        times = feed.add(items, received, _gate_row)
        if any(not lo <= t // 1000 <= last for t in times):
            feed.issue("unexpected_gate_window", True)
            break
        if len(items) < _GATE_LIMIT:
            last = lo - 1
        elif not times or min(times) // 1000 >= last:
            feed.issue("gate_boundary_saturated", True)
            break
        else:
            last = min(times) // 1000


def _bitget_page(body):
    if body["code"] != "00000" or not isinstance(body["data"], dict):
        raise ValueError("response")
    return body["data"]["list"], body["data"].get("cursor")


def _bitget(feed, budget):
    for index, kind in enumerate(("USDT", "USDC", "COIN")):
        params = {"category": kind + "-FUTURES", "limit": _BITGET_LIMIT}
        seen = set()
        # Reserve one call per remaining settlement group.
        while True:
            if feed.stats["requests"] >= budget - (2 - index):
                feed.issue(kind + "_page_cap", True)
                break
            page = feed.fetch(_BITGET, params, _bitget_page)
            if page is None:
                feed.issue(kind + "_unavailable")
                if not feed.stats["pages"]:
                    return
                break
            items, cursor, received = page
            if feed.start < received - 72 * 3600_000:
                feed.issue("outside_three_day_history", True)
            times = feed.add(items, received, lambda item: _bitget_row(item, kind))
            if any(a < b for a, b in zip(times, times[1:])):
                feed.issue(kind + "_unexpected_order", True)
            if not items or (times and min(times) < feed.start):
                break
            if not cursor:
                if len(items) >= _BITGET_LIMIT:
                    feed.issue(kind + "_missing_cursor", True)
                break
            if not isinstance(cursor, str) or len(cursor) > 256 or cursor in seen:
                feed.issue(kind + "_invalid_cursor", True)
                break
            seen.add(cursor)
            params["cursor"] = cursor


def _bitfinex(feed):
    # One page keeps caller retries within the exchange's 3 requests/minute.
    page = feed.fetch(_BFX, dict(start=feed.start, end=feed.end - 1, limit=_BFX_LIMIT, sort=-1),
                      lambda x: (x, None))
    if page is None:
        return
    items, _, received = page
    # REST batches wrap records in a list, including singleton "pos" updates.
    records = [row for group in items for row in
               (group if isinstance(group, list) and group and isinstance(group[0], list) else [group])]
    if len(records) >= _BFX_LIMIT:
        feed.issue("bitfinex_page_cap", True)
    feed.add(records, received, _bfx_row)


def collect(get, start_ms, end_ms):
    """Return observations and per-venue retrieval stats for [start_ms,end_ms).

    At most 20 calls to the injected get(url) -> (payload, received_ms).
    The caller owns retries, receipt timestamps, rate limiting and raw storage.
    """
    if type(start_ms) is not int or type(end_ms) is not int or not 0 < start_ms < end_ms:
        raise ValueError("expected positive UTC millisecond interval")
    gate = _Feed(get, "gate", start_ms, end_ms, [
        "USDT perpetual orders, one-second resolution. Contracts and average taker price do not establish executed size."])
    bitget = _Feed(get, "bitget", start_ms, end_ms, [
        "USDT, USDC and coin futures liquidation orders. Publication may lag. History limited to three days.",
        "COIN amounts kept in source units pending validation. Side denotes liquidated position."])
    bfx = _Feed(get, "bitfinex", start_ms, end_ms, [
        "Margin and derivative positions. Trigger and execution may refer to the same position. Acquisition price is not a trade quote."])
    _gate(gate)
    _bitget(bitget, 19 - gate.stats["requests"])
    _bitfinex(bfx)
    rows, stats = [], {}
    for feed in (gate, bitget, bfx):
        feed.finish()
        rows.extend(feed.rows.values())
        stats[feed.venue] = feed.stats
    return sorted(rows, key=lambda row: (row["event_ms"], row["event_id"])), stats
