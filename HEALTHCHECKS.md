# Independent delivery checks

Only the default branch calls the local reusable workflow. The reporting job
runs separately with no checkout and no repository permissions. Give each
check its own UUID ping URL in Actions secrets. The endpoint receives an
empty success or failure request. Do not put URLs in the repository, logs,
job summaries or artifacts.

| Secret | What it measures | Deadline |
| --- | --- | --- |
| HC_COLLECTION_RUN | Collection watchdog completed its private ledger write and readback | 60 min period + 60 min grace |
| HC_COLLECTION_STATUS | Open incidents in the existing collection guard | Explicit failure while open, 24 h period + 1 h grace for missing status |
| HC_FORWARD_PAPER | Pinned forward job completed, including its private receipt | UTC 23 1,6,10 * * 1-6 plus 3 h grace |

The watchdog also checks for a missing forward trigger 30 to 155 minutes
after each Monday–Saturday UTC slot, leaving room for the 22-minute writer
before the three-hour deadline. The isolated job can request the existing
main-branch workflow only when no writer is active and no run was created
since the slot. Even failed or cancelled attempts suppress that request.
The reserve has no Drive or Healthchecks credentials. Only the original
workflow can verify the receipt and report forward health. A late scheduler
may still start a run, subject to the same writer lock and event checks.

The watchdog checks daily prices and options, the core grid, stock capture
shards, hourly crypto bars, crypto option snapshots and public quote freshness
at their existing cadences. It does not certify every bar. In particular,
partial stock observations remain partial. The separate optional SPY/XSP
intraday chain is outside this guard. Equity option receipts must match the
target US session. Missing evidence after seven hours is an incident.

A new incident can fail the audit step even after a verified ledger update.
Conversely a repeat incident can have a green workflow. Both cases send
liveness success and incident failure. If no incidents remain but a retry or
confirmation is pending, the incident signal is withheld. A successful audit
with no open or pending issues clears it. A gap leaving a rolling window
does not restore the missing observations. A forward pass may be a calendar
check with no event due. It is not independent approval of a paper return.

On an alert inspect the named workflow, then its private receipt. Let
scheduled retries run. Never ping green manually or reconstruct old option
snapshots. Cancelled or absent jobs are detected by timeout. Failure to deliver
a ping fails only the reporting job, never rerun a completed writer to resend it.
When updating the frozen forward launcher retain the monitor job and reusable
workflow. Pause the matching check before deliberately disabling a schedule.

When both crypto option flags are enabled, the watchdog independently verifies
the hourly CCXT sample in private storage. Full-chain success cannot clear
a missing exchange sample. Monitoring starts at the first enabled check.
The current hour can retry after minute 20 within the existing writer budget.
Past hours enter the 24-hour incident window after ten minutes of upload grace.
The private ledger lists exact holes. Repeated gaps keep one incident open.
Recovery after the window moves does not restore lost quotes.

When the only outstanding work is hourly receipt confirmation, a normal
watchdog run can wait once for 150 seconds and check the pending snapshots
again. This pass cannot dispatch a writer. It requires evidence for both the
current and preceding UTC hours for all enabled hourly snapshot feeds.
A rollover, missing evidence, or a read error keeps the quality check pending.
Open historical gaps still take precedence.
