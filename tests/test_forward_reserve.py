"""Exercise the exact no-checkout reserve code, with GitHub mocked."""
import json
import textwrap
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

WORKFLOWS = Path(__file__).resolve().parents[1] / '.github/workflows'
JOB = (WORKFLOWS / 'collection_watchdog.yml').read_text().split('  forward-reserve:\n')[1].split('  verify:\n')[0]
SCRIPT = textwrap.dedent(JOB.split("python3 -IB - <<'PY'\n")[1].split('\n          PY\n')[0])
MODULE = {'__name__': 'offline'}
exec(compile(SCRIPT, 'forward-reserve', 'exec'), MODULE)
reserve = MODULE['reserve']


class ForwardReserveTests(unittest.TestCase):
    due = datetime(2026, 12, 28, 1, 23, tzinfo=timezone.utc)

    def exercise(self, now, rows, *, read=True, launch=False):
        with patch('subprocess.check_output', return_value=json.dumps({'workflow_runs': rows})) as query, \
             patch('subprocess.run') as dispatch:
            reserve(now)
            self.assertEqual(query.call_count, int(read))
            if read:
                self.assertIn('forward_paper.yml/runs?branch=main&', query.call_args.args[0][-1])
            self.assertEqual(dispatch.call_count, int(launch))
            if launch:
                self.assertEqual(dispatch.call_args.args[0], ['gh','workflow','run','forward_paper.yml',
                    '--repo','pepe760/market-data-pipeline','--ref','main','-f','verify_sources=false'])
                self.assertTrue(dispatch.call_args.kwargs['check'])

    def test_frozen_job_is_only_writer(self):
        self.assertIn("cron: '23 1,6,10 * * 1-6'", (WORKFLOWS/'forward_paper.yml').read_text())
        for word in ['secrets.', 'checkout', 'rclone', 'hc-ping']:
            self.assertNotIn(word, JOB)

    def test_reserve_after_absent_trigger(self):
        old = dict(created_at='2026-12-28T01:22:59Z', status='completed')
        for hour in (1, 6, 10):
            for minutes in (30, 44, 154):
                self.exercise(self.due.replace(hour=hour)+timedelta(minutes=minutes), [old], launch=True)
        self.exercise(self.due+timedelta(days=5, minutes=44), [], launch=True)

    def test_sunday_or_outside_window(self):
        for minutes in (-5, 0, 29, 155, 182, -1440+44):
            self.exercise(self.due+timedelta(minutes=minutes), [], read=False)

    def test_running_or_already_attempted(self):
        now = self.due+timedelta(minutes=44)
        for status in ('queued','in_progress','waiting'):
            self.exercise(now, [dict(created_at='2026-12-28T01:22:00Z', status=status)])
        for conclusion in ('success','failure','cancelled'):
            self.exercise(now, [dict(created_at='2026-12-28T01:23:00Z', status='completed', conclusion=conclusion)])

    def test_unreadable_runs_never_dispatch(self):
        with patch('subprocess.check_output',return_value=b'{"workflow_runs":null}'), patch('subprocess.run') as start:
            with self.assertRaises(ValueError):
                reserve(self.due+timedelta(minutes=44))
            start.assert_not_called()
