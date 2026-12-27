"""Credential-free public snapshot. Rebuild from the private response tape without any network calls."""
import http.client
import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

import market5_bulk
import market5_cex
import market5_extra
import market5_liq
import market5_fallback

HOSTS = {"api.bybit.com", "api.bitget.com", "api-futures.kucoin.com", "futures.kraken.com",
         "api.gateio.ws", "www.okx.com", "api-pub.bitfinex.com", "api.mexc.com", "fapi.binance.com",
         "open-api.bingx.com"}
HOUR = 3_600_000
LOOKBACK = 3 * HOUR
MAX_BYTES = 80_000_000


def now():
    return time.time_ns() // 1_000_000


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def parse(raw):
    # Never accept HTML/challenge responses as an empty set.
    data = json.loads(raw)
    if not isinstance(data, (dict, list)):
        raise ValueError("not a payload")
    return data


class Capture:
    def __init__(self, archive):
        self.archive = archive
        self.calls = []
        self.last = {}
        self.blocked = set()
        self.size = 0
        self.until = time.monotonic() + 240
        self.http = urllib.request.build_opener(NoRedirect)

    def get(self, url):
        parts = urllib.parse.urlsplit(url)
        if (parts.scheme != "https" or parts.netloc not in HOSTS
                or len(url) > 1500 or len(self.calls) >= 70):
            raise RuntimeError("unexpected public request")
        host = parts.netloc
        headers = {"User-Agent": "Market-Data-Pipeline/1.0 (public research collector)",
                   "Accept": "application/json"}
        if host == "api.gateio.ws":
            headers["X-Gate-Size-Decimal"] = "1"
        call = dict(url=url, attempts=[], outcome="SKIPPED")
        name = f"public/{len(self.calls):03d}.json"
        self.calls.append(call)
        for attempt in range(2):
            if host in self.blocked or time.monotonic() >= self.until:
                break
            # Space requests per domain even across separate adapters.
            delay = .27 if host == "api.bitget.com" else .15
            time.sleep(max(attempt * .75, self.last.get(host, 0) + delay - time.monotonic()))
            self.last[host] = time.monotonic()
            call["attempts"].append(now())
            try:
                req = urllib.request.Request(url, headers=headers)
                with self.http.open(req, timeout=8) as res:
                    raw = res.read(16_000_001)
                receipt = now()
                if len(raw) > 16_000_000 or len(raw) + self.size > MAX_BYTES:
                    call["outcome"] = "SIZE_LIMIT"
                    break
                data = parse(raw)
            except urllib.error.HTTPError as err:
                call["outcome"] = f"HTTP_{err.code}"
                if err.code in (401, 403, 429, 451):
                    self.blocked.add(host)
                if err.code < 500:
                    break
            except (ValueError, RecursionError):
                call["outcome"] = "INVALID_JSON"
                break
            except (OSError, http.client.HTTPException):
                call["outcome"] = "TRANSPORT"
                if attempt:
                    self.blocked.add(host)
            else:
                self.size += len(raw)
                self.archive.writestr(name, raw)
                call.update(outcome="JSON", file=name, received_ms=receipt)
                return data, receipt
        raise OSError("public feed unavailable")


def run(get, end):
    rows, stats = [], {}
    for adapter in (market5_cex, market5_extra, market5_bulk, market5_fallback):
        markets, sources = adapter.collect(get)
        rows.extend(markets)
        stats.update(sources)
    events, feeds = market5_liq.collect(get, end - LOOKBACK, end)
    return rows, stats, events, feeds


def capture(path):
    with zipfile.ZipFile(path, "x", compression=zipfile.ZIP_DEFLATED) as z:
        client = Capture(z)
        start = now()
        rows, _, events, _ = run(client.get, start)
        tape = dict(start=start, end=now(), calls=client.calls)
        z.writestr("requests.json", json.dumps(tape, allow_nan=False))
        print("Captured market rows and liquidation observations:", len(rows), len(events))


def replay(path):
    with zipfile.ZipFile(path) as z:
        if (len(z.namelist()) > 71 or len(z.namelist()) != len(set(z.namelist()))
                or sum(x.file_size for x in z.infolist()) > MAX_BYTES + 200_000):
            raise ValueError("archive limits")
        tape = json.loads(z.read("requests.json"))
        start, end = tape["start"], tape["end"]
        if not 0 < end - start <= 300_000:
            raise ValueError("capture duration")
        calls = iter(enumerate(tape["calls"]))

        def read(url):
            index, call = next(calls)
            if call["url"] != url:
                raise RuntimeError("request mismatch")
            if call["outcome"] != "JSON":
                raise OSError("not available")
            if call["file"] != f"public/{index:03d}.json" or not start <= call["received_ms"] <= end:
                raise RuntimeError("response mismatch")
            return parse(z.read(call["file"])), call["received_ms"]

        result = run(read, start)
        if next(calls, None) is not None:
            raise ValueError("unused responses")
        return (tape, *result)


if __name__ == "__main__":
    try:
        capture(Path(sys.argv[1]))
    except Exception as exc:
        sys.exit("Public collection error: " + type(exc).__name__)
