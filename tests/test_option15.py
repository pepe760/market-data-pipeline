import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import Mock, patch

import exchange_calendars as xc

import option15 as xsp


def utc(value):
    return datetime.fromisoformat(value).replace(tzinfo=timezone.utc)


class Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.calendar=xc.get_calendar("XNYS")
        cls.now=utc("2026-11-06T14:32:00")
        cls.session=xsp.market_slot(cls.now,cls.calendar)

    def test_calendar(self):
        self.assertEqual(self.session[:2],(utc("2026-11-06T14:30:00"),("2026-11-06","2026-11-09")))
        self.assertEqual(xsp.market_slot(utc("2026-07-08T13:32:00"),self.calendar)[0],utc("2026-07-08T13:30:00"))
        self.assertIsNone(xsp.market_slot(utc("2026-11-26T15:02:00"),self.calendar))
        self.assertIsNone(xsp.market_slot(utc("2026-11-27T18:02:00"),self.calendar))
        self.assertIsNotNone(xsp.market_slot(utc("2026-11-27T17:47:00"),self.calendar))

    def fetch(self,path):
        from urllib.parse import parse_qs,urlsplit
        rec={"received_at_utc":self.now.isoformat()}
        if path.startswith("/v2/"):
            return {"symbol":"SPY","quote":{"bp":599,"ap":600,"t":self.now.isoformat()}},rec
        q=parse_qs(urlsplit(path).query)
        self.assertEqual(q["feed"],["indicative"])
        expiry=q["expiration_date"][0][2:].replace("-","")
        right="P" if "page_token" in q else "C"
        key=xsp.SYMBOL+expiry+right+"00600000"
        return {"snapshots":{key:{"latestQuote":{"t":"2026-11-06T14:31:23.123456789Z","bp":1,"ap":2},
                "greeks":{"delta":0.4},"impliedVolatility":0.23}},
                "next_page_token":None if right=="P" else "page2"},rec

    def test_xsp(self):
        packet,q=xsp.collect(Mock(get=self.fetch),*self.session)
        self.assertEqual(q["status"],"DATA_PARTIAL")
        self.assertIsNone(packet["underlying"])
        self.assertEqual(q["rows"],4)
        self.assertEqual(packet["quotes"][0]["delta"],0.4)
        self.assertFalse(packet["quotes"][0]["executable_quote"])

    def test_spy(self):
        import re
        with patch.object(xsp,"SYMBOL","SPY"), patch.object(xsp,"OCC",re.compile("SPY"+xsp.OCC.pattern[3:])):
            packet,q=xsp.collect(Mock(get=self.fetch),*self.session)
            self.assertEqual(q["status"],"CAPTURED_INDICATIVE")
            self.assertEqual(packet["underlying"]["symbol"],"SPY")

    def test_token_cycle(self):
        def loop(path):
            body,rec=self.fetch(path)
            body["next_page_token"]="page2"
            return body,rec
        packet,q=xsp.collect(Mock(get=loop),*self.session)
        self.assertEqual(q["status"],"NO_QUOTES")
        self.assertFalse(packet["quotes"])

    def test_clocks(self):
        def parse(symbol,ts,bid=1):
            return xsp.normalize(symbol,{"latestQuote":{"bp":bid,"ap":2,"t":ts}},
                                  "2026-11-06",self.now,self.session[0])
        key="XSP261106C00600000"
        with self.assertRaises(xsp.CaptureError):
            parse("SPY261106C00600000",None)
        self.assertEqual(parse(key,None)["bbo_status"],"UNKNOWN_CLOCK")
        self.assertEqual(parse(key,None,2)["bbo_status"],"LOCKED_OR_CROSSED")
        self.assertEqual(parse(key,"2026-11-06T14:29:59Z")["bbo_status"],"OUTSIDE_SLOT")
        self.assertIsNone(parse(key,"2026-11-06T14:33:00Z")["quote_ts"])

    def test_published_marker_follows_hash_verified_readback(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            batch = root / "20261105T150200Z-ae9b99aa0123"
            archive = root / "drive"
            xsp.stage_batch(batch, {"quotes": [{"symbol": "XSP"}]}, {"rows": 1})
            actions = []
            destination = Mock(batches="VerifiedFolderId")

            def transfer(command, source, dest, *flags):
                destination.folder.assert_called_once_with(destination.batches)
                self.assertEqual(flags[-2:], ("--drive-root-folder-id", destination.batches))
                self.assertNotIn("xsp15m/", str(source) + str(dest))
                actions.append((command, str(source), str(dest)))
                if command == "copy" and source == batch:
                    shutil.copytree(batch, archive, ignore=shutil.ignore_patterns("COMMITTED.json"))
                elif command == "copy":
                    shutil.copytree(archive, dest)
                elif isinstance(source, Path):
                    shutil.copyfile(source, archive / "COMMITTED.json")
                else:
                    shutil.copyfile(archive / "COMMITTED.json", dest)

            with patch.object(xsp.pipeline, "rclone", side_effect=transfer):
                self.assertEqual(xsp.publish(batch, "test:", destination)["rows"], 1)
            self.assertEqual([a[0] for a in actions], ["copy", "copy", "copyto", "copyto"])
            xsp.verify_batch(batch)
            (batch / "quality.json").write_text("{}")
            with self.assertRaises(xsp.CaptureError):
                xsp.verify_batch(batch)

    def test_shared_drive_destination_rejected(self):
        private = {
            "id": "1234567890", "mimeType": xsp.DRIVE_FOLDER, "ownedByMe": True,
            "shared": False, "permissions": [{"type": "user", "role": "owner"}],
        }
        self.assertEqual(xsp.DrivePrivateDestination.check(private, True), private["id"])
        with self.assertRaises(xsp.CaptureError):
            xsp.DrivePrivateDestination.check(dict(private, shared=True), True)
        with self.assertRaises(xsp.CaptureError):
            xsp.DrivePrivateDestination.check(dict(private, permissions=[]), True)

    def test_inventory_distinguishes_verified_gap_from_future(self):
        label = "2026-11-05"
        now = utc("2026-11-05T15:20:00")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "batches").mkdir()
            batch = root / "batches" / "20261105T144700Z-ae9b99aa0123"
            xsp.stage_batch(batch, {"quotes": []}, {
                "rows": 0, "status": "NO_QUOTES", "session_et": label,
                "target_slot_utc": "2026-11-05T14:30:00+00:00",
                "observed_at_utc": "2026-11-05T14:47:00+00:00",
            })
            grid = xsp.inventory(root, label, now, self.calendar)
        self.assertEqual(len(grid["buckets"]), 26)
        self.assertEqual([item["status"] for item in grid["buckets"][:4]],
                         ["NO_QUOTES", "MISSING_CAPTURE", "MISSING_CAPTURE", "AWAITING_CAPTURE"])


if __name__ == "__main__":
    unittest.main()
