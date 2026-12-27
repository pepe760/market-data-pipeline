"""Offline UTC-hour receipt and writer contracts."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import broad_collect as b
import collection_watchdog as w
import pipeline


HOUR = w.stamp('2026-12-26T11:00:00Z')
BEFORE = HOUR - w.timedelta(seconds=1)
OK = dict(lane='crypto_options', status='COMPLETE', created_at=HOUR.isoformat(),
          contracts=300, underlying_assets=list('ABCDEFG'))
ERROR = dict(lane='crypto_options', status='PARTIAL', error_class='SourceError')


class Tests(unittest.TestCase):
    def test_cloud_gate(self):
        self.assertEqual(b.run_exit_code(OK), 0)
        for q in [ERROR, dict(OK, underlying_assets=list('ABCDEFF')),
                  dict(OK, underlying_assets=list('ABCDEF')), dict(OK, contracts=299),
                  dict(OK, created_at='invalid'), dict(OK, created_at='2026-12-26T11:00:00'),
                  dict(OK, unknown_metadata=['X'])]:
            self.assertFalse(w.options_ok(q, HOUR))
            self.assertEqual(b.run_exit_code(q), 2)

    def test_watchdog_retries_only_uncovered_live_hour(self):
        class Stop(Exception):pass
        class Clock(w.datetime):
            @classmethod
            def now(cls, tz):
                return HOUR + w.timedelta(minutes=20)
        for rows, should_retry in [([ERROR], True), ([ERROR, OK], False)]:
            with patch('builtins.print'), patch.dict(os.environ, {'AUTO_RECOVER':'false'}), \
                 patch.object(w, 'datetime', Clock), patch.object(w, 'receipts', return_value=rows), \
                 patch.object(pipeline, 'remote', return_value='mock:'), \
                 patch.object(pipeline, 'closed_sessions', side_effect=Stop), \
                 patch.object(w, 'recover', return_value=False) as recover:
                with self.assertRaises(Stop):
                    w.main()
                if should_retry:
                    recover.assert_called_once_with('broad_crypto_options', HOUR)
                else:
                    recover.assert_not_called()

    def test_current_observation_behind_partial_and_uncommitted(self):
        names = ['20261226T'+t+'Z-0123456789ab/' for t in
                 ('085900','105959','110100','110200','110300','120000')]
        def copy(op, src, dest=None, *args):
            if op=='copy' and '110300' not in src:
                dest.mkdir()
                (dest/'COMMITTED.json').touch()
        with patch.object(pipeline, 'remote', return_value='mock:'), \
             patch.object(pipeline, 'rclone', side_effect=copy) as rc, \
             patch.object(w.subprocess, 'check_output', side_effect=[b'batches/\n','\n'.join(names)]), \
             patch.object(w, 'verified', side_effect=[ERROR, ERROR, OK]), \
             patch.object(b.core, 'now', return_value=HOUR+w.timedelta(minutes=5)), \
             patch.object(b, 'collect_options') as collect,patch.object(b,'transfer') as publish:
            self.assertEqual(b.cloud('crypto_options'), OK)
            self.assertEqual(rc.call_count, 5)  # mkdir and four bounded candidate reads
            collect.assert_not_called()
            publish.assert_not_called()

    def test_scan_limit_never_assumes_absence(self):
        names=''.join(f'20261226T110000Z-{i:012x}/\n' for i in range(25))
        with patch.object(w.subprocess,'check_output',return_value=names),patch.object(pipeline,'rclone') as rc:
            with self.assertRaisesRegex(ValueError,'scan limit'):
                w.receipts('mock:',24,option_hours=(HOUR,HOUR))
            rc.assert_not_called()

    def test_hour_changes_during_readback(self):
        with patch.object(pipeline, 'remote', return_value='mock:'),patch.object(pipeline, 'rclone'), \
             patch.object(w.subprocess, 'check_output', return_value=b'batches/\n'), \
             patch.object(w, 'receipts', side_effect=[[dict(OK,created_at=BEFORE.isoformat())],[OK]]) as read, \
             patch.object(b.core,'now',side_effect=[BEFORE,HOUR,HOUR,HOUR]), \
             patch.object(b,'collect_options') as collect:
            self.assertEqual(b.cloud('crypto_options'), OK)
            self.assertEqual(read.call_count, 2)
            collect.assert_not_called()

    def test_quote_hour_not_metadata_refresh_time(self):
        for mixed in [False,True]:
            metadata=[dict(instrument_name=str(i),kind='option',is_active=True,
                           expiration_timestamp=4000000000000,base_currency='BTC',
                           quote_currency='USD',settlement_currency='ETH' if mixed and i==299 else 'BTC',
                           strike=100,option_type='call') for i in range(300)]
            def response(rows):
                return json.dumps({'result':rows}).encode()
            books=[dict(instrument_name=str(i)) for i in range(300)]
            if mixed:
                replies=[response(metadata),response(books[:-1]),response(books[-1:])]
            else:
                replies=[response(metadata[:-1]),response(books),response(metadata)]
            with tempfile.TemporaryDirectory() as d,patch.object(b.core,'HTTP') as http, \
                 patch.object(b.core,'now',side_effect=[BEFORE,BEFORE,HOUR]):
                http.return_value.get.side_effect=replies
                http.return_value.used_calls=3
                batch,q=b.collect_options(Path(d))
                b.core.verify(batch)
                self.assertEqual(q['created_at'],(HOUR if mixed else BEFORE).isoformat())
                self.assertEqual(q['status'],'PARTIAL' if mixed else 'COMPLETE')
                self.assertEqual(q['metadata_refreshed'],not mixed)
