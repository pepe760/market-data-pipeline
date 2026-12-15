"""Private append-only landing lane. No raw/vendor exceptions in public logs."""
import argparse
import contextlib
import datetime as dt
import fcntl
import hashlib
import importlib.metadata
import json
import logging
import math
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import tempfile
import time
import uuid
import urllib.request
import urllib.parse
import xml.etree.ElementTree as ET

FILES = {'prices.jsonl', 'events.jsonl', 'quality.json'}
OPTION_FILES = FILES | {'options.jsonl'}
RUN = re.compile(r'^\d{8}T\d{6}Z-[a-f0-9]{12}$')
STAGE = 'preflight'


def now():
    return dt.datetime.now(dt.timezone.utc)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False,
                               default=str) + '\n')


def universe(value):
    dt.date.fromisoformat(value['as_of'])
    for field in ('prices', 'events'):
        items = value[field]
        if not isinstance(items, list) or len(items) > 1000 or len(set(items)) != len(items):
            raise ValueError('Invalid universe')
        if any(not isinstance(t, str) or not re.fullmatch(r'[A-Z0-9.^=-]{1,20}', t)
               for t in items):
            raise ValueError('Invalid ticker')
    if not value['prices']:
        raise ValueError('Empty price universe')
    return value


def closed_sessions(asof, calendar_name='XNYS'):
    import exchange_calendars as xc
    cal = xc.get_calendar(calendar_name)
    start = (asof - dt.timedelta(days=21)).date()
    sessions = cal.sessions_in_range(str(start), str(asof.date()))
    # XHKG's calendar ends at the continuous close. Its auction can run ten
    # more minutes, including half-days, before the publication allowance.
    publication_delay = dt.timedelta(minutes=100 if calendar_name == 'XHKG' else 90)
    return [str(s.date()) for s in sessions
            if cal.session_close(s).to_pydatetime() + publication_delay <= asof]


def yahoo_symbol(ticker, session=None):
    """Canonical input identity is retained; Yahoo share classes use dashes."""
    # Issuer June 22 announcement: same security / CUSIP, effective June 24.
    if ticker == 'SATS' and session and session >= '2026-06-24':
        return 'ECHO'
    if ticker == 'PSKY':
        return 'SKYD'  # SEC Oct 6: same Class B common stock, new trading symbol.
    return {'BF.B': 'BF-B', 'BRK.B': 'BRK-B'}.get(ticker, ticker)


# Verified final trading sessions. Never splice successor prices into the
# old security. Prior-window history remains in existing immutable batches.
RETIRED_AFTER = {
    'AVB': '2026-08-17', 'EQR': '2026-08-17', 'EA': '2026-08-04', 'WBD': '2026-10-05',
    # Kimberly-Clark confirmed KVUE ceased trading at the Nov 2, 2026 open.
    'KVUE': '2026-10-30',
    # Cash mergers completed Dec 2; trading ceased before that day's open.
    # AES SEC 8-K Item 3.01; TECH Nasdaq ECA2026-890 / issuer 8-K.
    # These are final expected regular sessions, not formal delisting dates.
    # https://www.sec.gov/Archives/edgar/data/874761/000114036126046489/ef20086798_8k.htm
    # https://www.nasdaqtrader.com/TraderNews.aspx?id=ECA2026-890
    'AES': '2026-12-01', 'TECH': '2026-12-01',
}
# A bar that is non-finite on both Yahoo reads is a vendor defect, not a dropped
# download. Isolate a few such tickers so one bad print does not fail the daily
# run; a broader NaN outage still leaves the batch PARTIAL.
NONFINITE_PRICE = 'Non-finite price'
# Yahoo often prints Open/High/Low/Volume for a new session before Close and
# Adj Close. That null close was still present about five hours after the
# 2026-10-13..16 closes and was finite by the next morning catch-up (~12h).
# It is not a vendor defect and it is not stored. Fail only if it is still
# missing after this deadline. Do not synthesize Close from another field.
UNFINALIZED_CLOSE = 'Unfinalized close'
OFFICIAL_CLOSE_DEADLINE = dt.timedelta(hours=16)
MAX_VENDOR_DEFECT_SESSIONS_PER_TICKER = 1
MAX_ISOLATED_VENDOR_DEFECT_TICKERS = 5


def is_rate_limit(exc):
    return ('RateLimit' in type(exc).__name__ or getattr(exc, 'code', None) == 429
            or getattr(exc, 'status_code', None) == 429)


def news_payload(yf, ticker, circuit=None):
    """Headlines/links only; retain distinct provider provenance."""
    circuit = circuit if circuit is not None else {}
    for source, fetch in [('Yahoo/yfinance', lambda: yf.Ticker(ticker).get_news(count=10)),
                          ('Yahoo/search', lambda: yf.Search(ticker, max_results=1, news_count=10).news)]:
        if circuit.get('yahoo_rate_limited'):
            break
        try:
            items = fetch()
            out = []
            for item in items:
                content = item.get('content', item)
                link = content.get('canonicalUrl') or {}
                provider = content.get('provider') or {}
                title = content.get('title')
                url = link.get('url') or content.get('link')
                if title and url:
                    out.append(dict(title=title,url=url,publisher=provider.get('displayName') or content.get('publisher'),
                                    published_at=content.get('pubDate') or content.get('providerPublishTime')))
            if out: return out, source
        except Exception as exc:
            if is_rate_limit(exc):
                circuit['yahoo_rate_limited'] = True
                break
    names={'AAPL':'Apple','MSFT':'Microsoft','GOOGL':'Alphabet Google','AMZN':'Amazon',
           'NVDA':'Nvidia','META':'Meta Platforms','TSLA':'Tesla'}
    query=urllib.parse.urlencode({'q':names.get(ticker,ticker)+' stock when:7d', 'hl':'en-US','gl':'US','ceid':'US:en'})
    request=urllib.request.Request('https://news.google.com/rss/search?'+query,headers={'User-Agent':'MarketResearchCollector/1.0'})
    with urllib.request.urlopen(request,timeout=20) as response:
        root=ET.fromstring(response.read(2_000_000))
    out=[dict(title=i.findtext('title'),url=i.findtext('link'),publisher=i.findtext('source'),
              published_at=i.findtext('pubDate')) for i in root.findall('./channel/item')[:10]
         if i.findtext('title') and i.findtext('link')]
    return out,'GoogleNews/RSS'


def fetch_history(yf, symbol, expected):
    return yf.Ticker(symbol).history(start=expected[0],
        end=str(dt.date.fromisoformat(expected[-1]) + dt.timedelta(days=1)),
        auto_adjust=False, back_adjust=False, repair=False, actions=True,
        keepna=True, timeout=20, raise_errors=True)


def consume_history(frame, ticker, expected, observed, symbol, skip=()):
    """Keep only finite in-window rows. Duplicate or out-of-window rows are counted, not stored."""
    saved, seen, rejected, details = [], set(), 0, []
    skip = set(skip)
    if frame is None:
        return saved, seen, rejected, details
    for stamp, row in frame.iterrows():
        day = str(stamp.date())
        if day in skip:
            continue
        if day not in expected or day in seen:
            rejected += 1
            continue
        try:
            item = price_row(ticker, day, row, observed)
            item['provider_symbol'] = symbol
            saved.append(item)
            seen.add(day)
        except ValueError as exc:
            rejected += 1
            details.append(dict(session=day, reason=str(exc)))
    return saved, seen, rejected, details


def price_row(ticker, date, row, observed):
    vals = {key: float(row[key]) for key in ('Open', 'High', 'Low', 'Close', 'Adj Close', 'Volume')}
    # Official close not published yet. Open/High/Low/Volume are not a substitute.
    traded = all(math.isfinite(vals[k]) for k in ('Open', 'High', 'Low', 'Volume'))
    if traded and not math.isfinite(vals['Close']) and not math.isfinite(vals['Adj Close']):
        raise ValueError(UNFINALIZED_CLOSE)
    if not all(math.isfinite(v) for v in vals.values()):
        raise ValueError(NONFINITE_PRICE)
    if min(vals[k] for k in ('Open', 'High', 'Low', 'Close', 'Adj Close')) <= 0:
        raise ValueError('Non-positive price')
    if (vals['Volume'] < 0 or vals['High'] < max(vals['Open'], vals['Low'], vals['Close'])
            or vals['Low'] > min(vals['Open'], vals['Close'])):
        raise ValueError('Invalid OHLCV')
    actions = {key: float(row.get(key, 0)) for key in ('Dividends', 'Stock Splits')}
    if not all(math.isfinite(v) and v >= 0 for v in actions.values()):
        raise ValueError('Invalid action')
    return dict(ticker=ticker, session=date, available_at=observed, source='Yahoo/yfinance',
                price_basis='VENDOR_SPLIT_ADJUSTED_NOT_RAW', pit_status='NOT_CERTIFIED',
                values=vals, actions=actions)


def reconstruct_range(ticker,symbol,session,daily,payload,start,end,observed):
    """Use a complete RTH 15m grid only. Never alter close, actions or daily volume."""
    result,=payload['chart']['result']
    if result['meta']['symbol']!=symbol or result['meta']['dataGranularity']!='15m':
        raise ValueError('instrument')
    times=result['timestamp']
    grid=list(range(start,end,900))
    if times not in (grid,grid+[end]) or not grid:raise ValueError('grid')
    bars=result['indicators']['quote'][0]
    if any(len(bars[k])!=len(times) for k in ('open','high','low','close','volume')):raise ValueError('length')
    for i in range(len(times)):
        o,h,l,c,v=(bars[k][i] for k in ('open','high','low','close','volume'))
        if not all(type(x) in (float,int) and math.isfinite(x) for x in (o,h,l,c,v)) or not (0<l<=min(o,c)<=max(o,c)<=h and v>=0):
            raise ValueError('bar')
    if daily.get('Stock Splits',0) or daily['Volume']<=0:raise ValueError('action or volume')
    if abs(bars['open'][0]-daily['Open'])>0.0001:raise ValueError('open mismatch')
    if times[-1]==end and (bars['volume'][-1]!=0 or abs(bars['close'][-1]-daily['Close'])>0.0001):
        raise ValueError('closing marker')
    h=max(bars['high'][:len(grid)]);l=min(bars['low'][:len(grid)])
    fixed=price_row(ticker,session,dict(daily,High=h,Low=l),observed)
    fixed.update(provider_symbol=symbol,range_source='YAHOO_15M_RTH_DERIVED_NOT_OFFICIAL',
                 range_bar_count=len(grid),original_daily_range=[float(daily['Low']),float(daily['High'])],
                 range_payload_sha256=hashlib.sha256(json.dumps(payload,sort_keys=True).encode()).hexdigest())
    return fixed


def recover_invalid_range(ticker,symbol,session,frame):
    import exchange_calendars as xc
    cal=xc.get_calendar('XNYS')
    start,end=[int(f(session).timestamp()) for f in (cal.session_open,cal.session_close)]
    row,=[r for idx,r in frame.iterrows() if str(idx.date())==session]
    url='https://query1.finance.yahoo.com/v8/finance/chart/'+urllib.parse.quote(symbol,safe='')+f'?interval=15m&period1={start}&period2={end}'
    with urllib.request.urlopen(urllib.request.Request(url,headers={'User-Agent':'Mozilla/5.0'}),timeout=12) as response:
        payload=json.load(response)
    return reconstruct_range(ticker,symbol,session,row,payload,start,end,now().isoformat())


def rejection_reasons(details):
    reasons = {}
    for item in details:
        reasons.setdefault(item['session'], item['reason'])
    return reasons


def confirmed_nonfinite(missing, first_reasons, second_reasons):
    """Sessions both reads rejected as non-finite. Absence is not confirmation."""
    return confirmed_reason(missing, first_reasons, second_reasons, NONFINITE_PRICE)


def confirmed_unfinalized_closes(missing, first_reasons, second_reasons):
    """Both reads had a traded bar whose Close and Adj Close were not finite."""
    return confirmed_reason(missing, first_reasons, second_reasons, UNFINALIZED_CLOSE)


def confirmed_reason(missing, first_reasons, second_reasons, reason):
    return [day for day in missing
            if first_reasons.get(day) == reason and second_reasons.get(day) == reason]


def official_close_pending(session_close, asof, deadline=OFFICIAL_CLOSE_DEADLINE):
    """True until the official-close publication deadline for this session."""
    return asof <= session_close + deadline


def latest_official_close_pending(sessions, asof):
    """True while the latest expected session may still be waiting on Yahoo's close."""
    if not sessions:
        return False
    import exchange_calendars as xc
    cal = xc.get_calendar('XNYS')
    close = cal.session_close(sessions[-1]).to_pydatetime()
    if close.tzinfo is None:
        close = close.replace(tzinfo=dt.timezone.utc)
    else:
        close = close.astimezone(dt.timezone.utc)
    return official_close_pending(close, asof)


def price_check_status(missing, stored, confirmed, pending=(), overdue=()):
    if not missing:
        return 'OK'
    missing_set = set(missing)
    # Pending closes need no stored session: the traded bar shows the symbol was read.
    if pending and set(pending) == missing_set:
        return 'CLOSE_UNFINALIZED'
    if overdue and set(overdue) == missing_set and not pending:
        return 'CLOSE_OVERDUE'
    # Require a stored session so a symbol that never returns a finite bar stays PARTIAL.
    isolated = (len(confirmed) == len(missing)
                and 0 < len(confirmed) <= MAX_VENDOR_DEFECT_SESSIONS_PER_TICKER
                and stored)
    return 'VENDOR_DEFECT' if isolated else 'PARTIAL'


def batch_status(checks):
    statuses = {c['status'] for c in checks}
    if statuses <= {'OK', 'NOT_EXPECTED_RETIRED'}:
        return 'COMPLETE'
    if 'CLOSE_UNFINALIZED' in statuses and statuses <= {'OK', 'NOT_EXPECTED_RETIRED', 'CLOSE_UNFINALIZED'}:
        return 'AWAITING_OFFICIAL_CLOSE'
    if 'CLOSE_OVERDUE' in statuses and statuses <= {'OK', 'NOT_EXPECTED_RETIRED', 'CLOSE_OVERDUE'}:
        return 'CLOSE_OVERDUE'
    defects = [c for c in checks if c['status'] == 'VENDOR_DEFECT']
    allowed = {'OK', 'NOT_EXPECTED_RETIRED', 'VENDOR_DEFECT'}
    if (defects and len(defects) <= MAX_ISOLATED_VENDOR_DEFECT_TICKERS
            and statuses <= allowed):
        return 'COMPLETE_WITH_VENDOR_DEFECTS'
    return 'PARTIAL'


def vendor_price_defects(checks):
    return [dict(ticker=c['ticker'], sessions=list(c['vendor_defective_sessions']),
                 reason=NONFINITE_PRICE, check_status=c['status'])
            for c in checks if c.get('vendor_defective_sessions')]


def official_close_gaps(checks, status_name):
    field = ('pending_close_sessions' if status_name == 'CLOSE_UNFINALIZED'
             else 'overdue_close_sessions')
    return [dict(ticker=c['ticker'], sessions=list(c[field]),
                 reason=UNFINALIZED_CLOSE, check_status=c['status'])
            for c in checks if c.get(field)]


def _ticker_count(count):
    return '1 price ticker' if count == 1 else '%d price tickers' % count


def run_result(status, options=False, pending_closes=None, overdue_closes=None):
    """Options coverage rules are unchanged. Price vendor defects exit 0 only when isolated."""
    if status == 'COMPLETE':
        return 0, 'Private pipeline finished.'
    if status == 'COMPLETE_WITH_VENDOR_DEFECTS' and not options:
        return 0, 'Private batch saved with isolated vendor price defects; inspect private quality report.'
    if status == 'AWAITING_OFFICIAL_CLOSE' and not options:
        if pending_closes:
            return 0, ('Private batch saved; official close not published yet for %s '
                       'on the latest session. Inspect private quality report.' % _ticker_count(pending_closes))
        return 0, ('Private batch saved; official close not published yet for the latest session. '
                   'Inspect private quality report.')
    if status == 'CLOSE_OVERDUE':
        if overdue_closes:
            return 2, ('Private batch saved; official close still unpublished after the deadline '
                       'for %s. Inspect private quality report.' % _ticker_count(overdue_closes))
        return 2, ('Private batch saved; official close still unpublished after the deadline. '
                   'Inspect private quality report.')
    return 2, 'Private batch saved with incomplete coverage; inspect private quality report.'


def archive_basis_matches(ticker, current_rows, archived):
    """Active names need an actual shared price anchor; never mix split scales."""
    if ticker in RETIRED_AFTER:
        return True  # bounded final-session observations, never a successor
    common = [(row, archived[(ticker, row['session'])]) for row in current_rows
              if row['ticker'] == ticker and (ticker, row['session']) in archived]
    return bool(common) and all(
        row.get('source') == prior.get('source')
        and row.get('price_basis') == prior.get('price_basis')
        and row.get('provider_symbol', yahoo_symbol(ticker, row['session']))
            == prior.get('provider_symbol', yahoo_symbol(ticker, prior['session']))
        and all(math.isclose(row['values'][key], prior['values'][key], rel_tol=1e-6, abs_tol=1e-6)
                for key in ('Close', 'Adj Close'))
        for row, prior in common)


def collect(config, dest, archived=None):
    import yfinance as yf
    asof = now()
    sessions = closed_sessions(asof)
    if not sessions:
        raise ValueError('No completed session')
    prices, events, checks = [], [], []
    tripped = False
    archived = archived if archived is not None else {}
    allow_pending = None

    def close_still_pending():
        nonlocal allow_pending
        if allow_pending is None:
            allow_pending = latest_official_close_pending(sessions, asof)
        return allow_pending

    for ticker in config['prices']:
        if ticker in RETIRED_AFTER and sessions[0] > RETIRED_AFTER[ticker]:
            checks.append(dict(ticker=ticker, kind='prices', status='NOT_EXPECTED_RETIRED',
                               retired_after=RETIRED_AFTER[ticker], missing_sessions=[]))
            continue
        if tripped:
            checks.append(dict(ticker=ticker, kind='prices', status='NOT_ATTEMPTED_RATE_LIMIT'))
            continue
        try:
            symbol = yahoo_symbol(ticker, sessions[0])
            expected = [s for s in sessions if s <= RETIRED_AFTER.get(ticker,'9999-12-31')]
            try:
                frame = fetch_history(yf, symbol, expected)
            except Exception as exc:
                if ('RateLimit' in type(exc).__name__
                        or (not hasattr(archived, 'recover')
                            and not all((ticker,s) in archived for s in expected))):
                    raise
                frame=None  # all required observations have verified archive coverage
            observed = now().isoformat()
            saved, seen, rejected, rejected_details = consume_history(frame, ticker, expected, observed, symbol)
            prices.extend(saved)
            missing_now = set(expected) - seen
            refetched_missing = []
            first_reasons = rejection_reasons(rejected_details)
            second_reasons = {}
            # A non-finite or absent session is one vendor read, not proof the session is missing.
            if missing_now and frame is not None:
                refetched_missing = sorted(missing_now)
                time.sleep(1)
                try:
                    refetch = fetch_history(yf, symbol, expected)
                except Exception as exc:
                    if 'RateLimit' in type(exc).__name__:
                        raise
                    refetch = None
                if refetch is not None:
                    saved, seen2, _ignored, details2 = consume_history(
                        refetch, ticker, expected, now().isoformat(), symbol, skip=seen)
                    second_reasons = rejection_reasons(details2)
                    prices.extend(saved)
                    rejected -= sum(1 for item in rejected_details if item['session'] in seen2)
                    rejected_details = [item for item in rejected_details if item['session'] not in seen2]
                    known = {item['session'] for item in rejected_details}
                    for item in details2:
                        if item['session'] not in seen and item['session'] not in seen2 and item['session'] not in known:
                            rejected_details.append(item)
                            rejected += 1
                    seen |= seen2
            recovered=[]
            gaps = sorted(set(expected) - seen)
            recovery_details = None
            if gaps and hasattr(archived, 'recover'):
                prior_rows, recovery_details = archived.recover(ticker, gaps, prices, expected)
            else:
                prior_rows = {} if hasattr(archived, 'recover') else archived
            basis_matches = archive_basis_matches(ticker, prices, prior_rows)
            for day in sorted(set(expected)-seen):
                saved=prior_rows.get((ticker,day))
                if saved and basis_matches:
                    prices.append(dict(saved, recovery='VERIFIED_PRIOR_BATCH'))
                    seen.add(day); recovered.append(day)
            derived=[]; range_errors=[]
            for day in sorted(set(expected)-seen):
                if first_reasons.get(day)==second_reasons.get(day)=='Invalid OHLCV':
                    try:
                        fixed=recover_invalid_range(ticker,symbol,day,refetch)
                    except Exception as exc:
                        range_errors.append(dict(session=day,error=type(exc).__name__,http=getattr(exc,'code',None)))
                        continue  # retain the failed daily observation in rejected_details
                    prices.append(fixed)
                    seen.add(day)
                    derived.append(day)
            missing = sorted(set(expected) - seen)
            # Confirmed only when both reads agree. Do not store or forward-fill either gap.
            confirmed = confirmed_nonfinite(missing, first_reasons, second_reasons)
            unfinalized = confirmed_unfinalized_closes(missing, first_reasons, second_reasons)
            pending, overdue = [], []
            if unfinalized:
                latest = sessions[-1]
                still_pending = close_still_pending() and latest in unfinalized
                for day in unfinalized:
                    if still_pending and day == latest:
                        pending.append(day)
                    else:
                        overdue.append(day)
            check = dict(ticker=ticker, kind='prices', missing_sessions=missing,
                         rejected_rows=rejected, rejected_details=rejected_details,
                         provider_symbol=symbol,
                         recovered_sessions=recovered, derived_range_sessions=derived,
                         archive_basis_matched=basis_matches,
                         status=price_check_status(missing, bool(seen), confirmed, pending, overdue))
            if ticker in RETIRED_AFTER:
                check['retired_after'] = RETIRED_AFTER[ticker]
            if range_errors:check['range_recovery_errors']=range_errors
            if recovery_details is not None:
                check['archive_recovery'] = recovery_details
            if refetched_missing:
                check['refetched_missing_sessions'] = refetched_missing
            if confirmed:
                check['vendor_defective_sessions'] = confirmed
            if unfinalized:
                check['unfinalized_close_sessions'] = unfinalized
                check['pending_close_sessions'] = pending
                check['overdue_close_sessions'] = overdue
            checks.append(check)
        except Exception as exc:
            tripped = 'RateLimit' in type(exc).__name__
            checks.append(dict(ticker=ticker, kind='prices', provider_symbol=yahoo_symbol(ticker, sessions[0]),
                               error_type=type(exc).__name__, status='RATE_LIMIT' if tripped else 'ERROR'))
        time.sleep(0.5)
    calendar_tripped = False
    news_circuit = {}
    for ticker in config['events']:
        for kind in ('calendar', 'news'):
            if ((kind == 'calendar' and calendar_tripped)
                    or (kind == 'news' and news_circuit.get('rss_rate_limited'))):
                checks.append(dict(ticker=ticker, kind=kind, status='NOT_ATTEMPTED_RATE_LIMIT'))
                continue
            try:
                event_source='Yahoo/yfinance'
                if kind == 'news':
                    payload,event_source=news_payload(yf,ticker,news_circuit)
                else:
                    payload=yf.Ticker(ticker).calendar
                if kind == 'news' and not payload:
                    # Empty is not proof that no news exists; one bounded retry.
                    time.sleep(1)
                    payload,event_source=news_payload(yf,ticker,news_circuit)
                # Keep no copyrighted full article text or vendor debug response.
                # news_payload already returns only the four allowed metadata fields.
                events.append(dict(ticker=ticker, kind=kind, available_at=now().isoformat(),
                                   source=event_source, payload=payload, pit_status='OBSERVATION_ONLY'))
                checks.append(dict(ticker=ticker, kind=kind, source=event_source,status='OK' if payload else 'EMPTY_UNVERIFIED'))
            except Exception as exc:
                limited = is_rate_limit(exc)
                if limited:
                    if kind == 'calendar':
                        calendar_tripped = True
                    else:
                        news_circuit['rss_rate_limited'] = True
                checks.append(dict(ticker=ticker, kind=kind, status='RATE_LIMIT' if limited else 'ERROR'))
            time.sleep(0.5)
    for name, rows in [('prices.jsonl', prices), ('events.jsonl', events)]:
        with (dest / name).open('w') as handle:
            for row in rows:
                handle.write(json.dumps(row, default=str, allow_nan=False) + '\n')
    status = batch_status(checks)
    write_json(dest / 'quality.json', dict(status=status, checks=checks,
        universe_as_of=config['as_of'], expected_sessions=sessions,
        expected_price_tickers=len(config['prices']), event_tickers=len(config['events']),
        derived_ranges=[dict(ticker=p['ticker'],session=p['session'],source=p['range_source']) for p in prices if p.get('range_source')],
        vendor_price_defects=vendor_price_defects(checks),
        pending_official_closes=official_close_gaps(checks, 'CLOSE_UNFINALIZED'),
        overdue_official_closes=official_close_gaps(checks, 'CLOSE_OVERDUE'),
        official_close_deadline_hours=int(OFFICIAL_CLOSE_DEADLINE.total_seconds() // 3600),
        research_gate='RESEARCH_ONLY_UNVERIFIED', cross_vendor_random_check='PENDING',
        gap_policy=('All missing sessions retained; no forward fill; older outages need explicit backfill. '
                    'A session that is non-finite on both Yahoo reads is a vendor defect and is not stored. '
                    'COMPLETE_WITH_VENDOR_DEFECTS means every other check is OK or NOT_EXPECTED_RETIRED, '
                    'each affected ticker still has a stored session and at most %d defective session, '
                    'and at most %d tickers are affected. '
                    'A latest-session bar with finite Open, High, Low, and Volume but non-finite Close and '
                    'Adj Close on both reads is an unpublished official close: it is not stored and it is not '
                    'a vendor defect. AWAITING_OFFICIAL_CLOSE means every other check is OK or '
                    'NOT_EXPECTED_RETIRED and that close is still inside %d hours after the session close. '
                    'After that deadline the same gap is CLOSE_OVERDUE.'
                    % (MAX_VENDOR_DEFECT_SESSIONS_PER_TICKER, MAX_ISOLATED_VENDOR_DEFECT_TICKERS,
                       int(OFFICIAL_CLOSE_DEADLINE.total_seconds() // 3600)))))
    return status


def seal(dest):
    files = OPTION_FILES if (dest / 'options.jsonl').exists() else FILES
    manifest = dict(schema=2 if files == OPTION_FILES else 1, run_id=dest.name, created_at=now().isoformat(),
        code_revision=os.getenv('GITHUB_SHA', 'local-unversioned'),
        dependencies={n: importlib.metadata.version(n) for n in ('yfinance', 'exchange-calendars')},
        files={name: digest(dest / name) for name in sorted(files)})
    write_json(dest / 'manifest.json', manifest)
    write_json(dest / 'COMMITTED.json', dict(manifest_sha256=digest(dest / 'manifest.json')))


def verify(dest):
    if not RUN.fullmatch(dest.name):
        raise ValueError('Invalid batch name')
    required = FILES | {'manifest.json', 'COMMITTED.json'}
    if any(not (dest / n).is_file() or (dest / n).is_symlink() for n in required):
        raise ValueError('Incomplete batch')
    marker = json.loads((dest / 'COMMITTED.json').read_text())
    if marker['manifest_sha256'] != digest(dest / 'manifest.json'):
        raise ValueError('Manifest mismatch')
    manifest = json.loads((dest / 'manifest.json').read_text())
    expected = {1: FILES, 2: OPTION_FILES}.get(manifest.get('schema'))
    if expected is None or manifest['run_id'] != dest.name or set(manifest['files']) != expected:
        raise ValueError('Invalid manifest')
    for name, sha in manifest['files'].items():
        if not (dest / name).is_file() or (dest / name).is_symlink():
            raise ValueError('Missing or unsafe payload')
        if digest(dest / name) != sha:
            raise ValueError('Content mismatch')
    return manifest


def import_batch(dest, db):
    manifest = verify(dest)
    signature = digest(dest / 'manifest.json')
    with sqlite3.connect(db) as conn:
        conn.execute('CREATE TABLE IF NOT EXISTS batches (id TEXT PRIMARY KEY, sha TEXT, quality TEXT)')
        conn.execute('CREATE TABLE IF NOT EXISTS observations (batch TEXT, kind TEXT, row_no INTEGER, payload TEXT, PRIMARY KEY(batch,kind,row_no))')
        prior = conn.execute('SELECT sha FROM batches WHERE id=?', (dest.name,)).fetchone()
        if prior:
            if prior[0] != signature:
                raise ValueError('Immutable batch conflict')
            return False
        kinds = ('prices', 'events', 'options') if manifest['schema'] == 2 else ('prices', 'events')
        for kind in kinds:
            with (dest / (kind + '.jsonl')).open() as handle:
                for index, line in enumerate(handle):
                    row = json.loads(line)
                    if not row.get('ticker') or not row.get('available_at') or not row.get('source'):
                        raise ValueError('Invalid observation')
                    conn.execute('INSERT INTO observations VALUES (?,?,?,?)', (dest.name, kind, index, line))
        conn.execute('INSERT INTO batches VALUES (?,?,?)',
                     (dest.name, signature, (dest / 'quality.json').read_text()))
    return True


def remote(local=False):
    if local and os.getenv('LOCAL_RCLONE_REMOTE'):
        name = os.environ['LOCAL_RCLONE_REMOTE']
        folder = os.environ['LOCAL_DRIVE_FOLDER_ID']
        if not re.fullmatch(r'[A-Za-z0-9_-]+', name):
            raise ValueError('Invalid remote')
        os.environ['RCLONE_CONFIG_' + name.upper() + '_ROOT_FOLDER_ID'] = folder
        return name + ':'
    if not os.getenv('DRIVE_TOKEN') or not os.getenv('DRIVE_FOLDER_ID'):
        raise ValueError('Private Drive credentials missing')
    os.environ['RCLONE_CONFIG_PRIVATE_TYPE'] = 'drive'
    os.environ['RCLONE_CONFIG_PRIVATE_TOKEN'] = os.environ['DRIVE_TOKEN']
    os.environ['RCLONE_CONFIG_PRIVATE_ROOT_FOLDER_ID'] = os.environ['DRIVE_FOLDER_ID']
    for key in ('CLIENT_ID', 'CLIENT_SECRET'):
        if os.getenv('DRIVE_' + key):
            os.environ['RCLONE_CONFIG_PRIVATE_' + key] = os.environ['DRIVE_' + key]
    return 'private:'


def rclone(*args):
    result = subprocess.run(['rclone', *map(str, args), '--retries', '3', '--low-level-retries', '2',
                             '--retries-sleep', '30s', '--tpslimit', '2'],
                            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=1200)
    if result.returncode:
        # Allowlisted diagnostics only; never print vendor messages, URLs or credentials.
        raw = result.stderr.lower()
        reason = 'quota' if b'quota' in raw or b'ratelimit' in raw else 'transfer'
        if b'invalid_grant' in raw:
            reason = 'credential_expired'
        raise RuntimeError(reason)


class VerifiedPriceArchive:
    """Lazy, bounded recovery after live missing keys and price anchors are known.

    Select one coherent batch per ticker, preferring more missing-key coverage.
    Unrelated sessions already present live are not a coverage requirement.
    All available overlap anchors must match; another candidate may match when
    a newer one does not. Neither a bounded search nor a match certifies PIT.
    """
    def __init__(self, target, base, max_price_batches=32, max_manifests=64):
        self.target, self.base = target, base
        self.max_price_batches, self.max_manifests = max_price_batches, max_manifests
        self.names = None
        self.manifests = {}
        self.verified = {}

    def _names(self):
        if self.names is None:
            result = subprocess.run(['rclone', 'lsf', self.target+'batches', '--dirs-only'],
                                    capture_output=True, timeout=120)
            if result.returncode:
                raise RuntimeError('transfer')
            self.names = sorted((n.rstrip('/') for n in result.stdout.decode().splitlines()
                                 if RUN.fullmatch(n.rstrip('/'))), reverse=True)
        return self.names

    def _read(self, name, ticker, sessions):
        folder = self.base / 'history' / name
        folder.mkdir(parents=True, exist_ok=True)
        if name not in self.manifests:
            rclone('copyto', self.target+'batches/'+name+'/manifest.json', folder/'manifest.json')
            self.manifests[name] = json.loads((folder/'manifest.json').read_text())
        if 'options.jsonl' in self.manifests[name].get('files', {}):
            return None
        if name not in self.verified:
            rclone('copy', self.target+'batches/'+name, folder)
            self.verified[name] = verify(folder)
        manifest = self.verified[name]
        valid, duplicate, seen = {}, set(), set()
        with (folder/'prices.jsonl').open() as handle:
            for line in handle:
                saved = json.loads(line)
                if saved.get('ticker') != ticker or saved.get('session') not in sessions:
                    continue
                day = saved['session']
                key = (ticker, day)
                if key in seen:
                    duplicate.add(key)
                seen.add(key)
                try:
                    price_row(ticker, day, {**saved['values'], **saved['actions']}, saved['available_at'])
                    observed = dt.datetime.fromisoformat(saved['available_at'].replace('Z', '+00:00'))
                    created = dt.datetime.fromisoformat(manifest['created_at'].replace('Z', '+00:00'))
                    if (observed.tzinfo is None or observed > created
                            or saved.get('source') != 'Yahoo/yfinance'
                            or saved.get('price_basis') != 'VENDOR_SPLIT_ADJUSTED_NOT_RAW'
                            or saved.get('provider_symbol', yahoo_symbol(ticker, day)) != yahoo_symbol(ticker, day)):
                        continue
                except (ValueError, KeyError, TypeError):
                    continue
                valid[key] = dict(saved, recovery_batch=name,
                                  recovery_manifest_sha256=digest(folder/'manifest.json'),
                                  recovery_prices_sha256=manifest['files']['prices.jsonl'],
                                  recovery_code_revision=manifest['code_revision'])
        return {key: row for key, row in valid.items() if key not in duplicate}

    def recover(self, ticker, missing, current_rows, sessions):
        needed = {(ticker, day) for day in missing}
        details = dict(reason='no_candidate', checked_price_batches=0, checked_manifests=0,
                       price_batch_limit=self.max_price_batches, manifest_limit=self.max_manifests,
                       candidate_rejections=[], search_bound_reached=False)
        if not needed:
            return {}, details
        # A batch captured before the earliest gap cannot contain that or later sessions.
        names = [name for name in self._names() if name[:8] >= min(missing).replace('-', '')]
        selected = {}
        for index, name in enumerate(names):
            if (details['checked_manifests'] >= self.max_manifests
                    or details['checked_price_batches'] >= self.max_price_batches):
                details['search_bound_reached'] = True
                break
            details['checked_manifests'] += 1
            valid = self._read(name, ticker, set(sessions))
            if valid is None:
                continue
            details['checked_price_batches'] += 1
            coverage = needed & valid.keys()
            if not coverage:
                continue
            if current_rows is not None and ticker not in RETIRED_AFTER:
                overlap = [(ticker, row['session']) for row in current_rows
                           if row['ticker'] == ticker and (ticker, row['session']) in valid]
                reason = ('no_overlap' if not overlap else
                          'basis_mismatch' if not archive_basis_matches(ticker, current_rows, valid) else None)
                if reason:
                    details['candidate_rejections'].append(dict(batch_id=name, reason=reason))
                    continue
            if len(coverage) > len(needed & selected.keys()):
                selected = valid
                details.update(reason='matched', selected_batch=name,
                               recoverable_sessions=sorted(day for _, day in coverage))
            if needed <= selected.keys():
                break
        if details['search_bound_reached']:
            details['reason'] = 'search_bound'
        elif not selected and details['candidate_rejections']:
            reasons = {item['reason'] for item in details['candidate_rejections']}
            details['reason'] = 'basis_mismatch' if 'basis_mismatch' in reasons else 'no_overlap'
        details['unresolved_sessions'] = sorted(day for _, day in needed - selected.keys())
        return selected, details


def archived_price_rows(target, base, tickers=None):
    """Compatibility reader; cloud recovery uses live-aware lazy selection."""
    archive = VerifiedPriceArchive(target, base)
    sessions = closed_sessions(now())
    rows = {}
    for ticker in set(tickers) if tickers is not None else {'WBD', 'KVUE', 'PSKY'}:
        expected = [s for s in sessions if s <= RETIRED_AFTER.get(ticker, '9999-12-31')]
        recovered, _ = archive.recover(ticker, expected, None, expected)
        rows.update(recovered)
    return rows


def cloud(options=False, collector=None):
    global STAGE
    target = remote()
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        STAGE = 'download_config'
        name = 'options.json' if options else 'universe.json'
        rclone('copyto', target + 'config/' + name, base / name)
        STAGE = 'validate_config'
        if options:
            import options_collector
            config = options_collector.validate_config(json.loads((base / name).read_text()))
            if os.getenv('RSR_OPTIONS_ENABLED') == 'true':
                import rsr_option_universe
                config=rsr_option_universe.extend_config(config,os.getenv('RSR_READ_TOKEN'),now())
                options_collector.validate_config(config)
        else:
            config = universe(json.loads((base / name).read_text()))
        dest = base / (now().strftime('%Y%m%dT%H%M%SZ-') + uuid.uuid4().hex[:12])
        dest.mkdir()
        STAGE = 'read_verified_history'
        archived = {} if options or collector is not None else VerifiedPriceArchive(target, base)
        STAGE = 'collect_and_serialize'
        if collector is not None:
            status = collector(config, dest, target, base)
        else:
            status = options_collector.collect(config, dest) if options else collect(config, dest,archived)
        STAGE = 'seal'
        seal(dest)
        verify(dest)
        out = target + 'batches/' + dest.name
        STAGE = 'upload_batch'
        rclone('copy', dest, out, '--exclude', 'COMMITTED.json', '--immutable')
        # Download readback before publishing the final marker.
        check = base / 'readback' / dest.name
        STAGE = 'readback_batch'
        rclone('copy', out, check)
        (check / 'COMMITTED.json').write_bytes((dest / 'COMMITTED.json').read_bytes())
        verify(check)
        STAGE = 'commit_marker'
        rclone('copyto', dest / 'COMMITTED.json', out + '/COMMITTED.json', '--immutable')
        rclone('copyto', out + '/COMMITTED.json', check / 'COMMITTED.json')
        verify(check)
        quality = json.loads((dest / 'quality.json').read_text())
        return run_result(status, options=options,
                          pending_closes=len(quality.get('pending_official_closes') or []),
                          overdue_closes=len(quality.get('overdue_official_closes') or []))


def sync(root):
    root.mkdir(parents=True, exist_ok=True)
    with (root / '.sync.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        target = remote(local=True)
        incoming = root / 'batches'
        # No delete or --ignore-existing: a mutated batch must fail, not pass silently.
        rclone('copy', target + 'batches', incoming, '--immutable')
        count = 0
        pending = 0
        for batch in sorted(incoming.iterdir()):
            if not batch.is_dir() or batch.is_symlink() or not RUN.fullmatch(batch.name):
                raise ValueError('Unexpected batch entry')
            if not (batch / 'COMMITTED.json').exists():
                pending += 1
                continue
            count += import_batch(batch, root / 'observations.sqlite')
        write_json(root / 'SYNC_STATUS.json', dict(checked_at=now().isoformat(),
            imported_new_batches=count, incomplete_batches=pending,
            destination='observations.sqlite', research_gate='RESEARCH_ONLY_UNVERIFIED'))


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('mode', choices=['cloud', 'cloud-options', 'sync'])
    parser.add_argument('--root', type=Path)
    args = parser.parse_args()
    logging.disable(logging.CRITICAL)
    try:
        # Vendor libraries can print response details: never expose them in public logs.
        message = 'Private pipeline finished.'
        with open(os.devnull, 'w') as null, contextlib.redirect_stdout(null), contextlib.redirect_stderr(null):
            if args.mode in ('cloud', 'cloud-options'):
                code, message = cloud(options=args.mode == 'cloud-options')
            else:
                if args.root is None or not args.root.is_absolute():
                    raise ValueError('Absolute private landing root required')
                sync(args.root)
                code = 0
        print(message)
        sys.exit(code)
    except Exception as exc:
        reason = str(exc) if type(exc) is RuntimeError and str(exc) in {'quota', 'transfer', 'credential_expired'} else type(exc).__name__
        print('Pipeline failed at ' + STAGE + ' (' + reason + '). No data printed.')
        sys.exit(1)
