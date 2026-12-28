# Broad collection expansion — 2026-10-26 HKT

William authorized source push/deploy, private Drive storage, 300 different crypto
hourly price symbols and (after feasibility review) Deribit's7 currently observed
option underlyings instead of inventing300 coin option markets. No subscription,
trade or public redistribution authorized. Old collectors remain unchanged apart
from backward-compatible optional1h parsing, tested alongside their old fixtures.

## Universe comparison

Local Sharadar ticker metadata:21,859 historical rows, June20 export, NOT current
PIT membership. Filter snapshot-not-delisted/USD/common-stock/NYSE-NASDAQ-NYSEMKT,
then exact-symbol intersect with fresh official Nasdaq current directories:

- 5,816 snapshot-active common symbols;5,549 current-directory matches.
- 267 snapshot-active names not matched; NOT automatically declared delisted.
- Current old price batch has612 observed symbols;584 match the new list.
- 4,965 matched candidates additional to the old observed price list.
- 5,549 is a collection target, not proof all have usable Yahoo15m bars.
- Existing14-symbol15m lane and615-name daily config are retained. ETF/new-listing
  names outside the stale Sharadar universe are not falsely removed from old data.
- Private comparison preserves source-file hash, current directory bytes, missing
  names and chosen symbols. No alias/successor splicing, historical universe/PIT
  certification, Sharadar overwrite or new delisting settlement assumptions.

## Lanes and delivery

| Lane | Source/size | Proposed/activated by explicit flag | Storage prefix |
|---|---|---|---|
| stocks15m | Yahoo/chart;5,549 candidates /24 stable shards,max2 simultaneous | Tue-Sat16:13HKT, BROAD_COLLECTION_ENABLED | broad/stocks15m/part00..23/ |
| crypto1h | Binance official archive;300 qualified distinct USDT base-symbol pairs | daily12:29HKT inclweekends, BROAD_COLLECTION_ENABLED | broad/crypto1h/ |
| crypto_options | Deribit active metadata + per-settlement full-chain summaries | one snapshot per UTC hour, attempts at :08 / :23 / :38 / :53, BROAD_CRYPTO_OPTIONS_ENABLED | broad/crypto_options/ |

Activation and remote hash acceptance must be checked in dated task receipts;
the existence of workflow source is NOT proof of deployment. All schedules are
best effort. Existing intraday_run_guard monitors the OLD intraday15m workflow
only; do not claim it already covers these three new workflows.

Private config `config/broad_universe.json`; no licensed symbol list or raw price
data in public Git. `broad_collect.py cloud --lane ...` downloads that config.
Stock shards are deterministic strides over the fixed private list. No new PAT;
reuse established private Drive Secrets. Each shard has independent checkpoint
and workflow concurrency; failure of one does not cancel the others.

## Crypto qualification / semantics

### Classification correction — supersedes initial alphabetical cohort acceptance

Initial300 technically complete archive pairs included tokenized equities
(AAPLB/NFLXB etc.). That cohort is NOT accepted as300 different classified crypto
assets. Original bytes/manifests are preserved; the three earlier batches are
listed in private`broad/crypto1h/qualification_overrides.json`, not silently erased.
`refine_crypto_universe.py` resolves candidates against current public coin-name/ID
metadata, excludes tokenized-stock/ETF/commodity names, prioritizes the original
major coins and all seven option underlyings, and requires300distinct public asset
IDs plus24validhourly bars. The mapping remains provisional symbol/name matching,
not exchange-contract or historical-PIT identity certification. Current ranking
is a collection-order choice only, not a trading signal or historical universe.

Cloud crypto now requires a unique-ID mapping in private
`config/broad_crypto_asset_ids.json`; classification version2 becomes part of task
identity so old unclassified checkpoints cannot falsely certify the new cohort.
New bars retain asset ID and classification availability separately from bar and
retrieval clocks. Legacy raw cohorts remain quarantined until explicitly filtered.

Complete official archive listing:3,749 symbols /696 filtered USDT candidates.
The selected300 must each have24 valid1h bars for a recent complete UTC day and
pass the vendor archive CHECKSUM. Selection is first300 qualified alphabetical
candidates, NOT marketcap/liquidity ranking or survivor-free historical universe.
Known stablecoin/leveraged-pair filters are limited heuristics; identity mapping
and independent price checks remain unverified. Preserve source observations;
do not splice renamed assets or extend prelisting history.

Native1h archives retained with original ZIP and CHECKSUM inside `raw_bundle.zip`.
Volume is base quantity, not USD notional. Crypto is24/7; no NYSE calendar.
Cloud revisits yesterday and preceding UTC day for one-day outage catch-up.
Older gaps require an explicit dated backfill, not fabricated prices. Initial
qualification of one day is NOT years of history or live hourly delivery.

## Crypto option feasibility / limits

Four public venue listings were inspected: Deribit, OKX, Binance and Bybit. They
did NOT establish300 crypto option underlyings. Bybit's legacy no-baseCoin query
defaults toBTC; its dedicated crypto option-base-coins endpoint was used instead.
Commodity/XAU/XAG/oil and tokenized-gold exposure are not counted as hundreds of
additional crypto assets. This is a bounded venue check, not an exhaustive proof
that no other option market exists anywhere.

Live Deribit pilot:5,044 contracts acrossAVAX/BTC/ETH/HYPE/SOL/TRX/XRP, three
settlement currencies BTC/ETH/USDC. This is7 assets, NOT5,044 assets.447 rows have
BBO flags; all retained, not silently promoted to executable quotes. Summary
includes bid/ask,mark,mark IV,OI,24hvolume and vendor underlying/index.

- Hourly snapshots start prospectively when deployed; NOT historical hourly BBO.
- Observed/summary clocks distinct; summary time is NOT bid/ask exchange clock.
- Premium currency is settlement currency; strike currency is instrument counter
  currency. InverseBTC premiums must NOT be mistaken for USD premiums.
- `mark_iv_vendor_percent` is percent. Mark/IV are not trades or fills.
- The full chain has `greeks=null` and `bid_ask_size=null`. Its separate
  `model_greeks` field uses Black-76 with discount factor 1.
- Same-summary underlying is NOT a synchronous executable spot quote or PIT join.
- The collector reads fresh instrument metadata. It refreshes once on unknown
  instruments and keeps unresolved batches PARTIAL with their raw responses.
- Compressed options JSONL and raw response ZIP retain lossless bytes + original
  SHA256 mapping. Initial uncompressed pilot ~10MB/snapshot; compression tested
  separately. Actual daily storage and Google quota must still be monitored.

### Optional hourly CCXT sample

On main, set `BROAD_CRYPTO_CCXT_ENABLED=true` or dispatch with
`ccxt_sample=true`. A successful existing writer enables an independent,
nonblocking job with its own concurrency group. The original schedule,
full-chain archive, recovery timers and historical gaps remain unchanged.
A verified complete receipt for this UTC hour skips public requests.
A workflow success alone cannot verify the optional job.

The sampler selects BTC and ETH inverse call/put pairs with positive open
interest, two-sided summaries and strikes within 10% of the summary forward.
It takes the nearest eligible distinct expiries to 7, 30 and 90 days, then
the nearest paired strike for each. At most 12 public `fetch_greeks` ticker
reads plus four transient retries. CCXT runs in a disposable container
without Drive access. Update the package pin in the workflow together
with `VERSION` in `deribit_ccxt.py`.

The standard-library writer verifies private
`broad/crypto_options_ccxt/batches/` payloads and reads back the final marker.
`sample.json` keeps parsed CCXT results including exchange `info`, selected
metadata and selection summaries. `options.jsonl.gz` separates selection,
request, exchange ticker and retrieval times. Displayed amounts retain
Deribit's native units. `exchange_greeks` holds delta, gamma, vega, theta
and rho. Underlying, index and mark IV percent come from the same ticker
and stay null when unavailable. No synchronous joins, execution claims,
backfills or full-chain coverage claims. COMPLETE requires 12 valid contracts
with exchange and retrieval timestamps within one UTC hour,
matching IDs and fields, positive uncrossed BBO with sizes and fresh clocks
(maximum 120 seconds old or 5 seconds ahead). Flagged rows retain their
source privately and suppress normalized metrics. PARTIAL receipts permit
another attempt. A failed request without any selected observations leaves
the hour uncovered.

### Hourly option recovery

Keep `BROAD_CRYPTO_OPTIONS_ENABLED` enabled for automatic collection. The
scheduled job, collection watchdog, independent collector completions and
reserve all use the same serialized writer. A retry verifies the existing
commit marker, manifest and quality receipt before it skips a covered hour.
A complete hour requires one UTC observation hour, at least 7 distinct assets,
at least 300 contracts and no unresolved instrument IDs. Mixed-hour batches
stay partial. Preserve past holes when snapshots were missed.

`crypto_reserve.yml` schedules a rolling set of 17 GitHub environment waits.
Each environment must have a matching wait timer in repository settings,
with no secrets or manual approvals. Use `crypto-reserve-NNNm` for the
zero-padded minutes 002, 047, 092, …, 722 in steps of 45. After provisioning,
dispatch the workflow on main once. A waiting run is expected. Check the
first job after two minutes and the outstanding final timer. Independent
workflows and the two-hour cron can refresh the window after five hours.
A timer checks the current hour only and can request the writer when
needed. Delayed Actions, provider outages or failed storage can still leave
gaps. Check the watchdog's private receipt history to confirm actual coverage.

## Integrity and local use

Root batches contain source snapshots, config, original raw bundle, normalized
Parquet (bars) or `options.jsonl.gz`, quality and manifest. COMMITTED marker goes
LAST after full remote download SHA256 verification. Checkpoint/cache are then
uploaded and read back. Partial source errors are distinct from transfer success.

Local CLI example (exact private lane root required):

```
LOCAL_RCLONE_REMOTE=gdrive_market LOCAL_DRIVE_FOLDER_ID=<existing-private-root-id> \
  python broad_collect.py sync --lane crypto1h --root /absolute/private/broad/crypto1h
```

For stocks pass`--lane stocks15m --shard N`; keep independent root perpartN.
Never run the legacy daily importer on this schema. Catalog indexes immutable
batches; globbed bars overlap across retrieval vintages. Deduplicate intentionally
by instrument/venue/interval/bar_start and choose availability vintage explicitly.
No source is upgraded to trading/PIT/OOS certification by checksum or CI success.

`broad_local_sync.py fast --root /absolute/private/broad` imports only new
crypto/option batches; `stocks` imports the24stock shard prefixes. It caps each
lane at100new batches per pass, keeps remaining/uncommitted counts, and does not
rehash all history every hour. Latest private config is stored as`universe.json`.
Local scheduled use requires the Mac, user session and network; it does not drive
the cloud collector. Planned local slots: fast eachhour:58, stocks18:17/22:17HKT.

Official sources:
- https://github.com/binance/binance-public-data
- https://docs.deribit.com/articles/options-data-collection-best-practices
- https://docs.deribit.com/api-reference/market-data/public-get_book_summary_by_currency
- https://bybit-exchange.github.io/docs/v5/market/option-base-coins

## Collection watchdog

Scheduled at :16 and :53 UTC, also available via workflow_dispatch. The main-only job checks the committed manifest and quality SHA-256 in private Drive. It does not re-download raw payloads or certify quote correctness. It checks completed XNYS dates with the publication buffer, core 15m grids, previous UTC day spot coverage from 06 UTC, current UTC hour Deribit snapshots and Pages. All 24 stock shards are checked at UTC hours 03, 09, 16, 23 or with deep=true. Sparse stock windows remain PARTIAL even after successful source capture. First post-upgrade grid receipts add the last eligible session explicitly.

Recovery only dispatches the existing workflows on main. Active runs suppress dispatch. After two manual starts per window the check fails and requires review. See Actions warnings for incomplete source data. Disable the watchdog workflow to stop its retries. Historical option snapshots are never synthesized. The separate Alpaca 15m lanes require credentials and an authorized storage switch.

Deribit summary greeks remain null. model_greeks is a separate Black-76 approximation using the reported underlying as forward, mark IV percent, ACT/365 from observation, discount factor one. Per unit of underlying, delta and gamma refer to forward changes, theta is per calendar day and vega per one IV percentage point in strike currency. These are not inverse-coin P&L, exchange Greeks, or executable quotes.

Daily Yahoo range recovery only follows two Invalid OHLCV reads. A continuous regular-session 15m grid with matching open and valid bars can supply the daily high and low. The optional zero-volume close marker must agree with the reported close and is excluded from the range. The daily close, adjusted close, actions and volume remain vendor observations. Rows with range_source=YAHOO_15M_RTH_DERIVED_NOT_OFFICIAL retain original_daily_range, recovery observation time and response digest. Exclude these from official-range studies. quality.json lists derived_ranges and retains daily rejection details.

### 2026-12-26 — Hourly receipt recovery

The options writer has four best-effort UTC triggers per hour (:08, :23, :38, :53). Scheduled public-terminal ticks also check for a missing hourly writer and request a bounded dispatch. Workflow completions and manual page refreshes cannot trigger the fallback. The serialized writer verifies an existing complete receipt before skipping a duplicate. Only the receipt proves capture. If both GitHub scheduling and the local Mac are unavailable, missed option quotes cannot be reconstructed. A deep guard pass reconciles the latest 30 batches and records missing hours in the rolling 24-hour window. Historical gaps age out of the alert, not into the dataset.

FX freshness uses the existing closed-market age limit over the New York Friday 17:00 to Sunday 17:00 break and on December 25 and January 1 (New York dates). This is an operational quiet window; timestamps remain the vendor's. The guard needs two distinct healthy page snapshots to clear a coverage alarm.

## Hourly derivatives and recent liquidation orders

`crypto_market5.yml` runs on main. Dispatch with `sample=true` to test one private
batch. Set `BROAD_CRYPTO_MARKET5_ENABLED=true` after verification to schedule at
:12 and :42 UTC daily including weekends, plus a fallback on completion of
the same repository's main crypto options job. All triggers share one writer.
One usable snapshot per UTC hour stops further uploads. At most two sealed
attempts per hour per scope version. GitHub can delay or skip triggers. The existing collection
watchdog independently tracks the last 24 hours from first enablement, with
a ten-minute grace for closed hours. It can request a current-hour retry from
minute 04, so the hourly reserve check near :07 can recover a missing
snapshot. The guard skips active runs and caps manual requests at two per
UTC hour. The separate CCXT sample keeps its minute 20 threshold.
A missed historical quote is never inferred.

The read-only collector requests listed instruments in bulk from Bitget,
Bybit, KuCoin, Gate, Kraken, OKX, MEXC, Binance USD-M and BingX, subject
to availability. It uses public exchange endpoints directly. The existing
CCXT option sample is independent. No keys, account endpoints, orders,
proxies or geographic workarounds. Max 70 logical GETs and one transient
retry each, 80 MB response budget. Missing source data remains visible.
The Drive writer replays recorded responses offline, verifies the uploaded
payload by downloading it and publishes the commit marker last. Only the
private folder `broad/crypto_market5/batches/<UTC-start>-<id>/` holds data.

- Open `coverage.csv` to find which venues supplied each metric by candidate
  base label. See `quality.json` for aggregate checks, retrieval errors,
  truncated pages and exclusions. A usable batch needs 300 candidate labels
  each for funding, OI, perpetual premium and book imbalance, one conventional
  dated basis, one untruncated Gate or Bitget order feed, and a single UTC
  observation hour. These are monitoring floors. Coverage is always partial.
- `markets.jsonl.gz` preserves native instrument, venue, quote, expiry,
  receipt and source clocks (Unix ms). Only use values after observed_ms.
  Filter scope=crypto_candidate. Vendor flags and native categories screen out
  identified TradFi/RWA, and XBT maps to BTC. Labels can still contain
  stablecoins, multipliers, aliases or collisions. They are not verified IDs.
  Use scope_version=2 in quality.json. The initial acceptance batch without
  this field is superseded. KuCoin now requires both marketType and assetClass
  to be CRYPTO. joint_perp_labels counts labels with funding, OI, L1 imbalance
  and mark/index premium on the same perpetual instrument at one venue.
  Across batches, select the first usable capture per UTC hour and scope
  version before joining snapshots. Deduplicate liquidation events separately.
- Funding is fractional. Separate current, predicted and last rates and
  funding_interval_hours. Null periods stay unknown. OI uses oi_unit and
  native contract definitions. Never add raw OI across incompatible units.
- Mark / same-venue index minus one gives dated_basis for fixed expiry,
  perp_premium for perpetuals, and x_perp_premium separately for funded
  X-Perps. Simple annual basis uses 365 days and remaining time at receipt.
  L1 imbalance is (bid size − ask size) / (bid size + ask size), with two
  positive sizes and an uncrossed, unlocked book. It measures one level.
  When available, check source stamps within 120 seconds for books and
  300 seconds for other inputs, allowing five seconds of positive skew and
  60 seconds between mark and index. Missing clocks give receipt-only evidence.
- `liquidations.jsonl.gz` records the trailing three hours before capture.
  Gate USDT and Bitget futures orders can be delayed, capped or unavailable.
  Bitfinex margin/derivative triggers and executions are different observations.
  Do not treat orders as executed volume or absence as zero liquidations.
  Run `python3 market5.py <batch-dir> ... > events.jsonl` locally over overlapping
  windows to verify sealed batches and keep the first receipt per event_id.
  Fingerprints can conflate identical records across page boundaries. Respect
  received_ms when replaying history.
- `responses.zip` holds successful raw JSON bodies and requests.json with request
  order, receipt times and failures. With the matching source.zip extracted
  locally, call `market5.materialize(path_to_responses_zip)` for offline replay.
  No public artifacts, raw responses, positions or Drive credentials in logs.

Market references include [MEXC](https://www.mexc.com/api-docs/futures/market-endpoints/get-ticker-contract-market-data),
[Binance](https://developers.binance.com/docs/derivatives/usds-margined-futures/market-data/rest-api/Mark-Price),
[Gate](https://www.gate.com/docs/developers/apiv4/en/futures/),
[Bitget](https://www.bitget.com/docs/catalog/market/derivatives) and
[Bitfinex](https://docs.bitfinex.com/reference/rest-public-liquidations).
