"""Trusted hourly private writer. Only local replay and Drive I/O in this process."""
import csv
import gzip
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import uuid
import zipfile

import collection_watchdog as guard
from deribit_ccxt_writer import publish
import intraday15m as core
import market5
from market5_capture import now
import pipeline


def hour_of(when):
    return when.replace(minute=0, second=0, microsecond=0)


def check(root, hour):
    pipeline.rclone("mkdir", root + "batches")
    receipts = guard.receipts(root, 12, option_hours=(hour, hour))
    if any(guard.market5_hour(q) == hour for q in receipts):
        return "VERIFIED"
    attempts = sum(q.get("lane") == market5.LANE and q.get("scope_version") == 2 and
                   hour_of(guard.stamp(q["started_at"])) == hour for q in receipts)
    return "RETRY_CAP" if attempts >= 2 else "NEEDED"


def coverage(path, rows):
    # For a quick review in a spreadsheet. No trading quantities are summed across units.
    by_base = {}
    for r in rows:
        if r["scope"] != "crypto_candidate":
            continue
        label = r["base_label"]
        if not label.isalnum():
            label = "'" + label
        items = by_base.setdefault(label, [set() for _ in market5.METRICS])
        for i, key in enumerate(market5.METRICS):
            if r[key] is not None:
                items[i].add(r["venue"])
    with path.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.writer(f)
        writer.writerow(["candidate_base_label", *market5.METRICS])
        for label, entries in sorted(by_base.items()):
            if any(entries):
                writer.writerow([label, *["|".join(sorted(s)) for s in entries]])


def build(base, path, clock):
    rows, events, q = market5.materialize(path)
    start = guard.stamp(q["started_at"])
    end_ms = round(guard.stamp(q["created_at"]).timestamp() * 1000)
    if not -1000 <= clock - end_ms <= 300_000:
        raise ValueError("stale capture")
    batch = base / (start.strftime("%Y%m%dT%H%M%SZ-") + uuid.uuid4().hex[:12])
    batch.mkdir()
    shutil.copyfile(path, batch / "responses.zip")
    src = Path(__file__).resolve().parent
    with zipfile.ZipFile(batch / "source.zip", "x", compression=zipfile.ZIP_DEFLATED) as z:
        for file in sorted(src.glob("market5*.py")) + [src / name for name in (
                "intraday15m.py", "collection_watchdog.py", "deribit_ccxt_writer.py",
                "deribit_ccxt.py", "pipeline.py", "BROAD_COLLECTION.md")]:
            z.write(file, file.name)
    for key, records in (("markets", rows), ("liquidations", events)):
        with gzip.open(batch / (key + ".jsonl.gz"), "wt") as f:
            for r in records:
                f.write(json.dumps(r, allow_nan=False, separators=(",", ":")) + "\n")
    coverage(batch / "coverage.csv", rows)
    core.save(batch / "quality.json", q)
    core.seal(batch)
    core.verify(batch)
    return batch, q


def main(command):
    root = pipeline.remote() + "broad/" + market5.LANE + "/"
    if command == "check":
        hour = hour_of(core.now())
        result = check(root, hour)
        if hour != hour_of(core.now()):
            result = "NEEDED"
        with open(os.environ["GITHUB_OUTPUT"], "a") as f:
            print("needed=" + str(result == "NEEDED").lower(), file=f)
        print("Hourly receipt check", result)
        return
    if command != "publish":
        raise ValueError("command")
    with tempfile.TemporaryDirectory() as tmp:
        batch, q = build(Path(tmp), Path(os.environ["RUNNER_TEMP"]) / "market5.zip", now())
        hour = hour_of(guard.stamp(q["started_at"]))
        result = check(root, hour)
        if result != "NEEDED":
            print("Skipped publish", result)
            return
        publish(batch, root)
        print("Private batch hash verified", q["status"], "candidate bases", q["base_counts"],
              "events", q["events"], "healthy order feeds", len(q["healthy_order_feeds"]))
        if guard.market5_hour(q) is None:
            print("::warning::Preserved partial capture. Hour remains unverified.")


if __name__ == "__main__":
    try:
        main(sys.argv[1])
    except Exception as exc:
        sys.exit("Private writer failed: " + type(exc).__name__)
