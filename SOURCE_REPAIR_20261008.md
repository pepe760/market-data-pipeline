# Collection source repairs — 2026-10-08

BRK.B / BF.B remain canonical stored IDs; Yahoo requests use BRK-B / BF-B.
SATS requests on windows starting June 24, 2026 or later use ECHO; the provider symbol is recorded with each observation. The issuer states the CUSIP is unchanged:
https://ir.echostar.com/news-releases/news-release-details/echostar-changing-stocker-ticker-sats-echo-marking-companys-next

AVB/EQR windows wholly after August 17 and EA windows wholly after August 4 have no expected observations. Preserve old IDs and batches; do not map merger successors onto their historical prices. Status NOT_EXPECTED_RETIRED is explicit in private quality checks:
https://www.sec.gov/Archives/edgar/data/915912/000110465926097833/tm2623381d1_ex99-1.htm
https://careers.ea.com/ea-play/news/ea-announces-completion-of-acquisition

News empty responses get one bounded retry. They still remain EMPTY_UNVERIFIED if no usable response returns. Missing/invalid rows still make the batch PARTIAL; no success threshold is weakened. Private quality reports now contain rejection reasons and exception types without raw exception responses. HUBB/PSKY/WBD failures require this new evidence; no fabricated values, forward filling or presumed delistings.

## Live readback

Source commit 566d695; recovery run 37777562727 saved private batch 20261008T123243Z-03827a65e4f0, read back its quality.json. Prices: 610 OK, 3 NOT_EXPECTED_RETIRED, 2 PARTIAL. BF.B, BRK.B, SATS and HUBB now OK. PSKY remains missing September 17–October 2; WBD has missing sessions and a non-positive October 5 row. All seven news responses remain EMPTY_UNVERIFIED after retry. Batch transfer succeeded, but run still returns 2 for incomplete source coverage; operational failure remains explicitly unresolved for these feeds.

ETF option dependency fix ba3ad92, recovery run 37777419220 SUCCESS. Full parquet-test dependency is now installed by option workflow.

## 2026-12-09 AES / TECH regular-session boundary

Both cash mergers completed December 2, 2026, with trading stopped before that
regular open. AES issuer [SEC 8-K Item 3.01](https://www.sec.gov/Archives/edgar/data/874761/000114036126046489/ef20086798_8k.htm)
establishes the before-open suspension. TECH's [Nasdaq completion notice](https://www.nasdaqtrader.com/TraderNews.aspx?id=ECA2026-890)
explicitly lists December 1 as its last trading date. Each ticker's last expected
regular-session price is therefore December 1. Formal delisting dates are a
separate procedure; neither buyer nor replacement index member is a ticker alias.

For a collection window crossing that date, missing earlier sessions still fail
unless the existing bounded, hash-verified archive recovery supplies them. The
original source and `available_at` remain unchanged. Checks record `retired_after`
even for a straddling window. Finite Yahoo rows dated after the verified trading
boundary are not admitted as ordinary prices or used as live overlap anchors.
Prior raw batches containing such observations remain immutable; they are not
proof of post-suspension trading and require this lifecycle qualification when
used for research. No synthetic cash-settlement prices or successor series are
created. All other missing-price, event and PARTIAL/exit-2 rules remain in force.
