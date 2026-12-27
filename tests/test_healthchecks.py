"""Offline tests for the exact stdlib program embedded in the no-checkout workflow."""
import http.client
import os
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest.mock import patch
from contextlib import redirect_stdout
import io

import collection_watchdog as guard

WORKFLOWS = Path(__file__).resolve().parents[1] / '.github/workflows'
HOST = 'https://hc-ping.com'
RUN = '/00000000-0000-4000-8000-000000000001'
STATUS = '/00000000-0000-4000-8000-000000000002'


def delivery():
    src = (WORKFLOWS / 'healthchecks.yml').read_text()
    code = textwrap.dedent(src.split("python3 -IB - <<'PY'\n", 1)[1].split('\n          PY\n', 1)[0])
    module = {'__name__': 'offline'}
    exec(compile(code, 'delivery', 'exec'), module)
    return module['main']


class MonitorTest(unittest.TestCase):
    def send(self, lane='collection', result='success', state='clear', code=200, body=b'OK', url=HOST+RUN):
        params = dict(LANE=lane, OUTCOME=result, INCIDENTS=state, HEARTBEAT=url, QUALITY=HOST+STATUS)
        with patch.dict(os.environ, params), patch.object(http.client, 'HTTPSConnection') as client, \
             patch('time.sleep'), redirect_stdout(io.StringIO()) as buf:
            conn = client.return_value
            response = conn.getresponse.return_value
            response.status = code
            response.read.return_value = body
            ok = delivery()()
            for call in client.call_args_list:
                self.assertEqual(call.args, ('hc-ping.com',))
            paths = []
            for call in conn.request.call_args_list:
                self.assertEqual(call.args[0], 'GET')
                self.assertEqual(len(call.args), 2)
                self.assertFalse(call.kwargs)
                paths.append(call.args[1])
            self.assertNotIn(HOST, buf.getvalue())
            return ok, paths

    def test_transition_only_after_verified_receipt(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)/'outputs'
            guard.report_incidents({'snap':'private'}, {'snap'}, path)
            guard.report_incidents({}, {'snap'}, path)
            guard.report_incidents({}, set(), path)
            self.assertEqual(path.read_text(), 'incidents=open\nincidents=pending\nincidents=clear\n')

    def test_new_or_ongoing_not_false_recovery(self):
        for result in ['success','failure']:
            self.assertEqual(self.send(result=result,state='open'), (True,[RUN,STATUS+'/fail']))
        self.assertEqual(self.send(state='pending'), (True,[RUN]))
        self.assertEqual(self.send(), (True,[RUN,STATUS]))

    def test_missing_readback(self):
        self.assertEqual(self.send(result='failure',state=''), (True,[RUN+'/fail']))
        self.assertEqual(self.send(state=''), (False,[RUN+'/fail']))

    def test_forward(self):
        self.assertEqual(self.send('forward'), (True,[RUN]))
        self.assertEqual(self.send('forward','failure'), (True,[RUN+'/fail']))

    def test_fail_closed_and_no_redirects(self):
        self.assertEqual(self.send('forward', url=HOST+'.invalid'+RUN), (False,[]))
        self.assertEqual(self.send('forward', url=''), (False,[]))
        self.assertEqual(self.send('forward',code=302), (False,[RUN]))
        self.assertEqual(self.send('forward',code=503), (False,[RUN]*3))
        self.assertEqual(self.send('forward',body=b'HTML'), (False,[RUN]))

    def test_isolation(self):
        s=(WORKFLOWS/'healthchecks.yml').read_text()
        for term in ('checkout@', 'DRIVE_', 'RSR_READ_TOKEN', 'secrets: inherit'):
            self.assertNotIn(term,s)
        for lane,name in [('collection','collection_watchdog'),('forward','forward_paper')]:
            caller=(WORKFLOWS/(name+'.yml')).read_text().split('  monitor:\n')[1]
            self.assertIn('lane: '+lane,caller)
            self.assertIn('permission'+'s: {}',caller)
            self.assertIn('refs/heads/main',caller)
            self.assertIn('!cancelled()',caller)
            self.assertIn('uses: ./.github/workflows/healthchecks.yml',caller)

    def test_option_session_not_replaced_by_holiday_or_unsealed_rows(self):
        state = {}
        rows = [dict(kind='options', collection_date='2026-12-25', status='COMPLETE', option_rows=123)]
        day = '2026-12-24'
        before = guard.timedelta(hours=6)
        after = guard.timedelta(hours=7)
        self.assertEqual(guard.check_option_session(rows, state, day, before), 'pending')
        self.assertEqual(guard.check_option_session(rows, state, day, after), 'open')
        rows.append(dict(rows[0], collection_date=day, status='PARTIAL'))
        self.assertEqual(guard.check_option_session(rows, state, day, after), 'open')
        rows[-1]['status'] = 'COMPLETE'
        self.assertEqual(guard.check_option_session(rows, state, day, after), 'clear')
        self.assertEqual(guard.check_option_session([], state, day, after), 'clear')
        self.assertEqual(guard.check_option_session([], state, '2026-12-28', after), 'open')
