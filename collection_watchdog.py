"""Private receipt audit. Only aggregate diagnostics reach Actions logs."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
import hashlib, json, os, re, subprocess, tempfile, time, urllib.request
import pipeline

REPO='pepe760/market-data-pipeline'
UTC=timezone.utc
def stamp(s):
    return datetime.fromisoformat(s.replace('Z','+00:00'))

def verified(p):
    def load(name): return (p/name).read_bytes()
    digest=lambda b:hashlib.sha256(b).hexdigest()
    m=load('manifest.json')
    q=load('quality.json')
    if (digest(m)!=json.loads(load('COMMITTED.json'))['manifest_sha256']
        or json.loads(m)['run_id']!=p.name or digest(q)!=json.loads(m)['files']['quality.json']):
        raise ValueError('receipt mismatch')
    data=json.loads(q)
    if data.get('lane')=='stocks15m' and not data.get('grid_last_session'):
        # Old collectors predate the explicit grid field. A sealed observed bar
        # proves a session was reached but never certifies every ticker or slot.
        raw=load('crosscheck_sample.json')
        if digest(raw)!=json.loads(m)['files']['crosscheck_sample.json']:
            raise ValueError('sample mismatch')
        data['last_sample_session']=max((r['bar_start'][:10] for r in json.loads(raw)['rows']),default='')
    return data

def receipts(root,n,*,option_hours=None):
    base=root+'batches'
    names=subprocess.check_output(['rclone','lsf',base,'--dirs-only','--retries','2'],stderr=subprocess.DEVNULL,timeout=60,text=True)
    names=sorted(s[:-1] for s in names.splitlines() if re.fullmatch(r'\d{8}T\d{6}Z-[0-9a-f]{12}/',s))
    if option_hours is not None:
        start,end=option_hours
        # Folder names record batch start, not observation. Allow a writer
        # that began in the preceding hour (job timeout is 15 minutes).
        first=(start-timedelta(hours=1)).strftime('%Y%m%dT%H')
        last=(end+timedelta(hours=1)).strftime('%Y%m%dT%H')
        names=[s for s in names if first<=s<last]
        if len(names)>n:
            # A truncated current-hour scan cannot establish absence.
            raise ValueError('option receipt scan limit')
    else:
        names=names[-n:]
    out=[]
    for name in reversed(names):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/name
            extra=['--include','/crosscheck_sample.json'] if 'stocks15m/' in root else []
            pipeline.rclone('copy',base+'/'+name,p,'--max-depth','1','--include','/COMMITTED.json','--include','/manifest.json','--include','/quality.json',*extra)
            if (p/'COMMITTED.json').exists():
                out.append(verified(p))
    return out

def gh(*args):
    return subprocess.check_output(['gh',*args],timeout=45,stderr=subprocess.DEVNULL,text=True)
def decision(runs,since):
    if any(r['status']!='completed' for r in runs):return 'RUNNING'
    if sum(r['event']=='workflow_dispatch' and stamp(r['created_at'])>=since for r in runs)>=2:return 'LIMIT'
    return 'REQUEST'
def recover(job,since,inputs=None):
    name=job+'.yml'
    runs=json.loads(gh('api',f'repos/{REPO}/actions/workflows/{name}/runs?branch=main&per_page=50'))['workflow_runs']
    state=decision(runs,since)
    enable={'daily':'PIPELINE_ENABLED','options':'OPTIONS_ENABLED','intraday15m':'INTRADAY15M_ENABLED',
            'broad_stocks':'BROAD_COLLECTION_ENABLED','broad_crypto_hourly':'BROAD_COLLECTION_ENABLED',
            'broad_crypto_options':'BROAD_CRYPTO_OPTIONS_ENABLED',
            'crypto_market5':'BROAD_CRYPTO_MARKET5_ENABLED'}.get(job)
    if enable and os.getenv(enable,'true')!='true':
        print(''+job+' disabled; recovery suppressed')
        return False
    if state=='REQUEST' and os.environ.get('AUTO_RECOVER')=='true':
        args=['workflow','run',name,'--repo',REPO,'--ref','main']
        for k,v in (inputs or {}).items():args.extend(['-f',k+'='+v])
        gh(*args)
        state='DISPATCHED_PENDING'
    print(job+' '+state,flush=True)
    return state=='LIMIT'

def option_hour(q):
    # Error evidence may have no observation time. It must never mask
    # another receipt or prevent recovery of a still-open hour.
    if q.get('lane')!='crypto_options' or q.get('status')!='COMPLETE':
        return None
    assets=q.get('underlying_assets')
    if (not isinstance(assets,list) or type(q.get('contracts')) is not int
            or q['contracts']<300 or q.get('unknown_metadata')):
        return None
    try:
        if len(set(assets))<7:return None
        observed=stamp(q['created_at'])
        if observed.tzinfo is None:return None
        return observed.astimezone(UTC).replace(minute=0,second=0,microsecond=0)
    except (KeyError,AttributeError,TypeError,ValueError,OverflowError):
        return None

def options_ok(q,hour):
    return option_hour(q)==hour
def ccxt_hour(receipt):
    """Only the exchange sample counts here. A complete model chain cannot clear it."""
    if (receipt.get('lane') != 'crypto_options_ccxt' or receipt.get('schema_version') != 1
        or receipt.get('scope') != 'BTC_ETH_PAIRED_NEAR_ATM_SAMPLE'
        or receipt.get('status') != 'COMPLETE'
        or any(receipt.get(k) != 12 for k in ('contracts','target','valid_contracts'))):
        return None
    try:
        start,end = (stamp(receipt[k]) for k in ('started_at','created_at'))
        if not start.tzinfo or not end.tzinfo or end < start:
            return None
        h = start.astimezone(UTC).replace(minute=0,second=0,microsecond=0)
        return h if end < h + timedelta(hours=1) else None
    except (KeyError,AttributeError,TypeError,ValueError,OverflowError):
        return None


def market5_hour(receipt):
    """Validate the minimum useful breadth separately from total listed rows."""
    try:
        counts = receipt["base_counts"]
        if (receipt.get("lane") != "crypto_market5" or receipt.get("schema_version") != 1
                or receipt.get("scope_version") != 2 or receipt.get("status") != "USABLE"
                or not {"gate", "bitget"}.intersection(receipt["healthy_order_feeds"])
                or counts["dated_basis"] < 1 or any(counts[k] < 300 for k in
                    ("funding_rate", "open_interest", "perp_premium", "l1_imbalance"))):
            return None
        start, end = (stamp(receipt[k]) for k in ("started_at", "created_at"))
        if not start.tzinfo or not end.tzinfo or not start < end <= start + timedelta(minutes=5):
            return None
        h = start.astimezone(UTC).replace(minute=0, second=0, microsecond=0)
        return h if end < h + timedelta(hours=1) else None
    except (KeyError, AttributeError, TypeError, ValueError, OverflowError):
        return None


def market5_retry_due(checked_at, live):
    """Allow the hourly reserve check at :07 to cover an empty UTC slot."""
    slot = checked_at.replace(minute=0, second=0, microsecond=0)
    return checked_at.minute >= 4 and slot <= live < slot + timedelta(hours=1)


def reconcile_ccxt(state, data, now):
    return reconcile_feed(state, data, now, "ccxt", ccxt_hour)


def reconcile_feed(state, data, now, prefix, extract):
    """Start tracking at the first enabled check, with the same upload grace as the primary."""
    hour = now.replace(minute=0,second=0,microsecond=0)
    start = stamp(state.setdefault(prefix+'_monitor_start', hour.isoformat()))
    first = max(start, hour-timedelta(hours=24))
    seen = {stamp(x) for x in state.get(prefix+'_verified_hours', [])}
    seen.update(extract(q) for q in data)
    seen = {h for h in seen if h is not None and first <= h <= hour}
    state[prefix+'_verified_hours'] = sorted(h.isoformat() for h in seen)
    state[prefix+'_missing_hours'] = [
        h.isoformat() for i in range(1 if now.minute >= 10 else 2,25)
        if (h := hour-timedelta(hours=i)) >= first and h not in seen]
    return hour in seen



def spot_ok(q,day):
    return (q.get('date')==day and q['status']=='COMPLETE'
            and q['qualified_symbols']+q['already_complete']>=300)
def stock_ok(q,session):
    return (q.get('grid_last_session',q.get('last_sample_session',''))>=session and q['attempted']+q['already_complete']>=q['configured_symbols']
            and q['capture'].get('capture_status') in ('CAPTURED_WITH_DATA_GAPS','CAPTURED_COMPLETE')
            and q['capture']['unattempted']==0 and (q['bars']>0 or q['already_complete']==q['configured_symbols']))
def transition(previous, checked, failed, pending):
    # A dispatch or a skipped deep check is not evidence of recovery.
    active = dict(previous)
    for key in checked - pending - failed.keys():
        active.pop(key, None)
    new = sorted(k for k,v in failed.items() if previous.get(k) != v)
    # A changing count or subset of the same stale markets is one incident.
    if 'quote_coverage' in failed and 'quote_coverage' in previous:
        old=set(previous['quote_coverage'].split(','))
        current=set(failed['quote_coverage'].split(','))
        if current<=old and 'quote_coverage' in new:
            new.remove('quote_coverage')
        failed=dict(failed, quote_coverage=','.join(sorted(old|current)))
    active.update(failed)
    return active, new

def check_option_session(rows, state, session, elapsed):
    # The latest receipt can be a later holiday or a retry. Preserve the
    # verified session when its receipt ages out of the bounded read window.
    if any(q.get('kind') == 'options' and q.get('collection_date') == session
           and q.get('status') == 'COMPLETE' and q.get('option_rows', 0) > 0
           for q in rows):
        state['verified_options_session'] = session
    if state.get('verified_options_session') == session:
        return 'clear'
    return 'open' if elapsed >= timedelta(hours=7) else 'pending'

def confirm_hourly(root, state, checked, pending, started):
    """One bounded, read-only follow-up when the timer only runs early in the hour."""
    feeds = {
        'crypto_options': ('crypto_options', 'hours', option_hour),
        'ccxt_history': ('crypto_options_ccxt', 'ccxt_verified_hours', ccxt_hour),
        'market5': ('crypto_market5', 'market5_verified_hours', market5_hour),
    }
    if not pending or not pending <= (feeds.keys() & checked):
        return
    hour = started.replace(minute=0,second=0,microsecond=0)
    now = datetime.now(UTC)
    if not (hour + timedelta(minutes=4) <= started <= now < hour + timedelta(minutes=52)
            and now - started < timedelta(minutes=7)):
        return
    print('Waiting once for hourly receipts before reporting recovery', flush=True)
    time.sleep(150)
    if not hour <= datetime.now(UTC) < hour + timedelta(hours=1):
        return
    # The previous-hour upload grace may have expired while we waited.
    # Require both hours across every enabled feed before clearing any flag.
    previous = hour - timedelta(hours=1)
    updates = {}
    for label in sorted(checked & feeds.keys()):
        folder, key, extract = feeds[label]
        seen = {stamp(t) for t in state.get(key, [])}
        required = {previous, hour}
        if not required <= seen:
            rows = receipts(root+'broad/'+folder+'/', 16, option_hours=(previous,hour))
            seen.update(required.intersection(extract(q) for q in rows))
        if not required <= seen:
            return
        updates[key] = sorted(t.isoformat() for t in seen)
    if hour <= datetime.now(UTC) < hour + timedelta(hours=1):
        state.update(updates)
        pending.difference_update(feeds)
        print('Hourly receipts verified after recovery', flush=True)


def report_incidents(active, pending, output):
    # Called only after the private state has been re-read and compared.
    # A pending retry never clears an existing incident. Send no labels externally.
    if output:
        status = 'open' if active else 'pending' if pending else 'clear'
        with open(output, 'a', encoding='utf-8') as f:
            print('incidents=' + status, file=f)

def save_state(path, state):
    with tempfile.TemporaryDirectory() as d:
        f=Path(d)/'state.json'
        f.write_text(json.dumps(state,sort_keys=True))
        pipeline.rclone('copyto',f,path)
        if gh_read(path)!=state:
            raise ValueError('incident ledger readback mismatch')

def gh_read(path):
    return json.loads(subprocess.check_output(['rclone','cat',path,'--retries','3'],
                        stderr=subprocess.DEVNULL,timeout=90))

def coverage_issue(groups, state, generated_at=None):
    if not groups or any(g['target']<=0 for g in groups):
        raise ValueError('invalid coverage')
    # A second read of the same cached page is not a second recovery.
    prior = state.get('last_quote_snapshot')
    if generated_at is not None:
        if prior and stamp(generated_at) < stamp(prior):
            raise ValueError('terminal snapshot moved backwards')
        state['last_quote_snapshot'] = generated_at
    severe=sorted(g['market'] for g in groups if g['fresh']*2<g['target'])
    if severe:
        state['healthy_quotes']=0
        return ','.join(severe)
    if all(g['fresh']*10>=9*g['target'] for g in groups):
        if generated_at is None or not prior or stamp(generated_at) > stamp(prior):
            state['healthy_quotes']=state.get('healthy_quotes',0)+1
    else:
        state['healthy_quotes']=0
    return None

def page_due(x,now):
    age=now-stamp(x['generated_at'])
    if age < -timedelta(minutes=2):
        raise ValueError('future terminal')
    if age > timedelta(minutes=90):
        return True
    # Recheck a lunch snapshot once even the last pre-break trade must be
    # stale. The published snapshot describes its generation time only.
    if any(r.get('market') == 'HK' for r in x.get('markets', [])):
        from public_terminal import hk_lunch
        lunch = hk_lunch(now)
        if lunch:
            cutoff = lunch[1] + timedelta(minutes=40)
            if stamp(x['generated_at']) <= cutoff < now:
                return True
    return False

def main():
    now=datetime.now(UTC)
    hour=now.replace(minute=0,second=0,microsecond=0)
    day=hour.replace(hour=0)
    yesterday=str((day-timedelta(days=1)).date())
    root=pipeline.remote(local=True)
    persist=os.getenv('AUTO_RECOVER')=='true'
    path=root+'monitoring/collection_guard_v2/state.json'
    state=gh_read(path) if persist else {'active':{},'hours':[]}
    previous=state['active']
    failures={}
    checked=set()
    pending=set()
    current=None
    def retry(*args):
        pending.add(current)
        return recover(*args)
    def check(label,fn):
        nonlocal current
        current=label
        checked.add(label)
        try:
            if fn(): failures[label]='RETRY_LIMIT'
        except Exception as exc:
            print(label+' verification unavailable '+type(exc).__name__,flush=True)
            failures[label]='VERIFY_'+type(exc).__name__
    def options():
        since=stamp(state.get('checked_at',now.isoformat()))
        # Reconcile the trailing day on a deep audit. Normal polling
        # reads a bounded tail and keeps previously verified hours.
        depth=24 if os.getenv('DEEP')=='true' else min(24,max(1,int((now-since).total_seconds()/3600)+1))
        data=receipts(root+'broad/crypto_options/',64,option_hours=(hour-timedelta(hours=depth),hour))
        hours={stamp(h) for h in state['hours']}
        for q in data:
            h=option_hour(q)
            if h is not None and h<=hour: hours.add(h)
        start=hour-timedelta(hours=24)
        hours={h for h in hours if h>=start}
        state['hours']=sorted(h.isoformat() for h in hours)
        # Exclude the hour just closed during the upload grace period.
        gaps=[(hour-timedelta(hours=i)).isoformat() for i in range(1 if now.minute>=10 else 2,25)
              if hour-timedelta(hours=i) not in hours]
        state['unverified_hours_utc'] = gaps
        checked.add('snapshot_history')
        if gaps:
            print('Unverified crypto option hours UTC (never backdated)', gaps)
            failures['snapshot_history']=max(gaps)
        for q in data:
            if options_ok(q,hour):
                print('crypto options verified',q['created_at'],q['contracts'],'vendor Greeks',q.get('greek_rows'),'model',q.get('model_greek_rows',0))
                return
        if now.minute>=4:return retry('broad_crypto_options',hour)
        pending.add(current)
        print('crypto options grace period')
    check('crypto_options',options)
    def sample_check():
        since=stamp(state.get('checked_at',now.isoformat()))
        depth=24 if os.getenv('DEEP')=='true' else min(24,max(1,int((now-since).total_seconds()/3600)+1))
        data=receipts(root+'broad/crypto_options_ccxt/',96,option_hours=(hour-timedelta(hours=depth),hour))
        current_ok=reconcile_ccxt(state,data,now)
        if state['ccxt_missing_hours']:
            # Stable signature until all holes in the window roll out or verify.
            failures['ccxt_history']='MISSING_EXCHANGE_SAMPLE'
            print('CCXT missing closed hours:',len(state['ccxt_missing_hours']))
        if current_ok:
            print('CCXT receipt verified: 12 of 12')
        elif (now.minute>=20 and hour.isoformat() in state['hours']
              and 'crypto_options' not in pending and 'crypto_options' not in failures
              and datetime.now(UTC).replace(minute=0,second=0,microsecond=0)==hour):
            # Reuse the bounded serial path. Primary skips the sealed hour.
            # Never clear historical gaps or treat accepted dispatch as a sample.
            pending.add('ccxt_history')
            recover('broad_crypto_options',hour)
    if os.getenv('BROAD_CRYPTO_CCXT_ENABLED')=='true' and os.getenv('BROAD_CRYPTO_OPTIONS_ENABLED')=='true':
        check('ccxt_history',sample_check)
    def market5_check():
        since=stamp(state.get('checked_at',now.isoformat()))
        depth=24 if os.getenv('DEEP')=='true' else min(24,max(1,int((now-since).total_seconds()/3600)+1))
        data=receipts(root+'broad/crypto_market5/',96,option_hours=(hour-timedelta(hours=depth),hour))
        ok=reconcile_feed(state,data,now,'market5',market5_hour)
        checked.add('market5_history')
        if state['market5_missing_hours']:
            failures['market5_history']='MISSING_OR_THIN_DERIVATIVES'
            print('Derivatives missing or thin closed hours:',len(state['market5_missing_hours']))
        if ok:
            print('Derivatives minimum coverage receipt verified')
        elif market5_retry_due(now, datetime.now(UTC)):
            return retry('crypto_market5',hour)
        else:
            pending.add('market5')
    if os.getenv('BROAD_CRYPTO_MARKET5_ENABLED')=='true':
        check('market5',market5_check)
    session=pipeline.closed_sessions(now)[-1]
    import exchange_calendars as xc
    close=xc.get_calendar('XNYS').session_close(session).to_pydatetime()
    print('Target US session',session,'UTC crypto day',yesterday,flush=True)
    def website():
        with urllib.request.urlopen('https://pepe760.github.io/market-data-pipeline/data/latest.json',timeout=30) as r:
            x=json.load(r)
        gaps={g['market']:g['stale'] for g in x['coverage']['groups'] if g['stale']}
        print('Pages',x['generated_at'],'stale',gaps)
        if not x['markets']:raise ValueError('empty terminal')
        due = page_due(x,now)
        problem=coverage_issue(x['coverage']['groups'],state,x['generated_at'])
        checked.add('quote_coverage')
        if problem:
            failures['quote_coverage']=problem
        elif due or state.get('healthy_quotes',0)<2:
            pending.add('quote_coverage')
        if due or problem:
            # Completed refreshes before this stale snapshot are not
            # failed retries for the current delay.
            since = now-timedelta(hours=3)
            if due:
                since = max(since, stamp(x['generated_at']))
            limited=retry('public_terminal',since)
            # The coverage incident already owns its retry limit.
            return limited and due
    check('Pages',website)
    def daily():
        data=receipts(root,6)
        prices=next((q for q in data if q.get('expected_sessions')),None)
        opts=next((q for q in data if q.get('kind')=='options'),None)
        outcome = check_option_session(data, state, session, now-close)
        checked.add('option_session')
        if outcome == 'open':
            failures['option_session'] = 'SESSION_NOT_VERIFIED'
        elif outcome == 'pending':
            pending.add('option_session')
        failed=False
        if prices and prices.get('derived_ranges'):
            print('Daily high/low derived from 15m bars:',len(prices['derived_ranges']))
        if not prices or prices['expected_sessions'][-1]<session or prices['status']!='COMPLETE':
            failed=retry('daily',close)
        else:
            print('Daily',prices['expected_sessions'][-1],prices['expected_price_tickers'])
            if any(prices.get(k) for k in ('pending_official_closes','overdue_official_closes','vendor_price_defects')):
                print('Close gaps remain')
                if now-close>timedelta(hours=6): failed=retry('daily',close)
        if not opts or opts['collection_date']<session or opts['status']!='COMPLETE' or not opts['option_rows']:
            # No backdating, no weekend retry of expired chains.
            if now-close<timedelta(hours=7):failed=retry('options',close) or failed
            else:print('Historical option snapshot unavailable')
        else:print('Option snapshot',opts['collection_date'],opts['option_rows'])
        return failed
    def spot():
        deep=now.hour==9 or os.getenv('DEEP')=='true'
        data=receipts(root+'broad/crypto1h/',20 if deep else 4)
        if not any(spot_ok(q,yesterday) for q in data):
            return retry('broad_crypto_hourly',day)
        print('300+ hourly spot symbols verified',yesterday)
        if deep:
            # Only recover demonstrated gaps within the span of the inspected receipts.
            earliest=min(q['date'] for q in data if q.get('date'))
            for offset in range(2,8):
                target=str((day-timedelta(days=offset)).date())
                if target<earliest:
                    print('Spot history outside bounded receipt sample')
                    break
                if not any(spot_ok(q,target) for q in data):
                    print('Missing spot day',target)
                    return retry('broad_crypto_hourly',day,{'date':target})
    def core():
        data=receipts(root+'intraday15m/',1)
        if not data or data[0].get('bar_lane_status')!='COMPLETE' or data[0].get('grid_last_session','')<session or data[0].get('crypto_last_day','')<yesterday:
            return retry('intraday15m',max(day,close))
        print('Core bar grid verified. SPY/XSP 15m chains separate, not certified.')
    def stocks():
        def inspect(i):
            a=receipts(root+f'broad/stocks15m/part{i:02d}/',1)
            return a[0] if a else {}
        with ThreadPoolExecutor(4) as pool: rows=list(pool.map(inspect,range(24)))
        missing=[i for i,q in enumerate(rows) if not stock_ok(q,session)]
        print('Stock shards reaching target session',24-len(missing),'of 24')
        if any(q.get('status')!='COMPLETE' for q in rows): print('Stock windows partial. Missing slots are not filled synthetically.')
        if rows:print('Latest shard receipts, missing slots',sum(q.get('capture',{}).get('missing_slots',0) for q in rows))
        if missing:return retry('broad_stocks',close,{'shards':json.dumps(missing)})
    check('daily',daily)
    # Allow publication of Binance UTC daily archives before recovery.
    if 6<=now.hour<21:check('core',core)
    if now.hour>=6:check('crypto1h',spot)
    if now.hour in (3,9,16,23) or os.getenv('DEEP')=='true':check('stocks',stocks)
    if persist and not failures and not (previous.keys() - checked) and os.getenv('DEEP')!='true':
        try:
            confirm_hourly(root, state, checked, pending, now)
        except Exception as exc:
            print('Hourly receipt confirmation pending:', type(exc).__name__, flush=True)
    active,new=transition(previous,checked,failures,pending)
    state.update(active=active,checked_at=now.isoformat())
    if persist:
        save_state(path, state)
        report_incidents(active, pending, os.getenv('GITHUB_OUTPUT'))
    report='Open incidents: '+(', '.join(sorted(active)) or 'none')+' | Recovered: '+(', '.join(sorted(previous.keys()-active.keys())) or 'none')
    print(report)
    if os.getenv('GITHUB_STEP_SUMMARY'):
        with open(os.environ['GITHUB_STEP_SUMMARY'],'a') as f:f.write(report+'\n')
    if new:raise SystemExit('New or changed incidents: '+','.join(new))
if __name__=='__main__':main()
