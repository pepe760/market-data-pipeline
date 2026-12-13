# SPY / XSP — Alpaca Basic indicative snapshots

Only market-data GET requests. No trades or paid OPRA fallback. Independent of daily Yahoo and historical ThetaData files. Original historical status is unchanged. The free indicative feed has modified prices and 15-minute delayed trades. Never use as OPRA NBBO, a synchronous spread fill or a PIT valuation. Quote clock, trade clock and receipt clock are separate. Missing Greeks, open interest, daily volume or index spot are not imputed. SPY spot uses a separate IEX quote. XSP spot stays null; test actual XSP free-chain availability.

[Chain](https://docs.alpaca.markets/us/reference/optionchain) · [Feed](https://docs.alpaca.markets/us/docs/historical-option-data)

Use repository Actions secrets APCA_API_KEY_ID and APCA_API_SECRET_KEY from a paper account, never a live brokerage key. Manual option15.yml is a no-storage probe during regular hours. Outside hours SKIP proves nothing. Check both roots and expiration counts. No credential, private folder ID or vendor response belongs in logs.
After confirming automated private storage rights, use repository variables OPTION15_STORAGE_AUTHORIZED=true and OPTION15_ENABLED=true. Disable ENABLED to pause. Owner-only spy15m/batches and xsp15m/batches must already exist under the private pipeline root. Drive readback verifies checksums.

Weekdays New York 09:32–15:47 at 15-minute steps with XNYS holiday and early close gates. Target is the actual request start floored to a quarter hour; no 15-minute backdating. Fetch today's and next trading session's expirations separately (Friday to Monday may be 3 days). Follow bounded pagination, discard incomplete pages for that expiry. Missing or late runs leave gaps. BOTH_RIGHTS_OBSERVED means at least one in-slot positive, uncrossed indicative quote per side, not a complete chain. DATA_PARTIAL for missing index, underlying or option coverage. XSP quote-only capture can succeed with a warning. NO_QUOTES fails.

For each root set OPTION15_ROOT to SPY or XSP. Use python option15.py sync --root <separate-local-root> with existing local rclone environment, then python option15.py inventory --root <same-local-root> --session YYYY-MM-DD. Check slot counts and failed attempts before use.
