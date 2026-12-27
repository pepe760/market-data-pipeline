"""Standard-library private writer, run outside the disposable public fetch container."""
import gzip
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import uuid

import collection_watchdog as guard
import deribit_ccxt as sampler
import intraday15m as core
import pipeline


def covered(root, hour):
    pipeline.rclone("mkdir", root + "batches")
    for q in guard.receipts(root, 24, option_hours=(hour, hour)):
        if (q.get("lane") == sampler.LANE and q.get("schema_version") == 1
                and q.get("status") == "COMPLETE"
                and q.get("contracts") == q.get("target") == q.get("valid_contracts") == sampler.TARGET
                and all(guard.stamp(q[key]).replace(minute=0, second=0, microsecond=0) == hour
                        for key in ("started_at", "created_at"))):
            return True
    return False


def build(base, sample, now):
    rows, quality = sampler.validate(sample, now)
    out = base / (sampler.utc(sample["started_ms"]).strftime("%Y%m%dT%H%M%SZ-") + uuid.uuid4().hex[:12])
    out.mkdir()
    for path in (__file__, sampler.__file__, core.__file__):
        shutil.copyfile(path, out / Path(path).name)
    # Parsed exchange info, selected market metadata and selection summaries only.
    core.save(out / "sample.json", sample)
    with gzip.open(out / "options.jsonl.gz", "wt") as f:
        for row in rows:
            f.write(json.dumps(row, allow_nan=False) + "\n")
    core.save(out / "quality.json", quality)
    core.seal(out)
    core.verify(out)
    return out, quality


def publish(batch, root):
    core.verify(batch)
    dest = root + "batches/" + batch.name
    pipeline.rclone("copy", batch, dest, "--exclude", "COMMITTED.json", "--immutable")
    with tempfile.TemporaryDirectory() as tmp:
        back = Path(tmp) / batch.name
        pipeline.rclone("copy", dest, back)
        marker = back / "COMMITTED.json"
        expected = (batch / marker.name).read_bytes()
        marker.write_bytes(expected)
        core.verify(back)
        marker.unlink()  # Force an actual marker download.
        pipeline.rclone("copyto", batch / marker.name, dest + "/" + marker.name, "--immutable")
        pipeline.rclone("copyto", dest + "/" + marker.name, marker)
        if marker.read_bytes() != expected:
            raise ValueError("marker mismatch")
        core.verify(back)


def main(command):
    root = pipeline.remote() + "broad/" + sampler.LANE + "/"
    if command == "check":
        hour = core.now().replace(minute=0, second=0, microsecond=0)
        skip = covered(root, hour) and core.now().replace(minute=0, second=0, microsecond=0) == hour
        with open(os.environ["GITHUB_OUTPUT"], "a") as f:
            print("needed=" + str(not skip).lower(), file=f)
        print("Verified existing hourly receipt." if skip else "Hourly sample pending.")
        return 0
    if command != "publish":
        raise ValueError("command")
    path = Path(os.environ["RUNNER_TEMP"]) / "ccxt-sample.json"
    if not 0 < path.stat().st_size <= 2_000_000:
        raise ValueError("size")
    sample = json.loads(path.read_bytes())
    with tempfile.TemporaryDirectory() as tmp:
        batch, q = build(Path(tmp), sample, sampler.clock())
        hour = sampler.utc(sample["started_ms"]).replace(minute=0, second=0, microsecond=0)
        if covered(root, hour):
            print("Verified existing hourly receipt. Skipped duplicate.")
            return 0
        publish(batch, root)
        print("Private sample verified", q["status"], q["valid_contracts"], "of", q["target"])
        return 0 if q["status"] == "COMPLETE" else 2


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1]))
    except Exception:
        print("Private sample verification or storage failed.")
        sys.exit(1)
