"""Test the clock and dispatch decisions offline without GitHub credentials."""
from datetime import datetime,timedelta,timezone
import json, re, textwrap, unittest
from pathlib import Path
from unittest.mock import patch

SOURCES=Path(__file__).resolve().parents[1]/'.github/workflows'
S=(SOURCES/'crypto_reserve.yml').read_text()
NOW=datetime(2026,12,26,11,40,tzinfo=timezone.utc)
def embedded():
    clocks=[]
    for block in S.split("python3 -IB - <<'PY'\n")[1:]:
        mod={'__name__':'test'}
        exec(compile(textwrap.dedent(block.split('\n          PY\n')[0]),'reserve','exec'),mod)
        clocks.append(mod)
    return clocks

class TestReserve(unittest.TestCase):
    def test_incident_replay(self):
        _,clock=embedded()
        decision=clock['decision']
        rows=[dict(created_at='2026-12-26T10:08:24Z',event='workflow_dispatch',status='completed',conclusion='success')]
        self.assertEqual(decision(NOW,rows),'dispatch')
        self.assertEqual(decision(NOW+timedelta(hours=1),rows),'dispatch')
        live=dict(rows[0],created_at='2026-12-26T11:30:01Z')
        self.assertNotEqual(decision(NOW,[live]),'dispatch')
        self.assertNotEqual(decision(NOW,[dict(live,status='in_progress',conclusion=None)]),'dispatch')
        self.assertEqual(decision(NOW,[dict(live,conclusion='failure')]),'dispatch')
        self.assertNotEqual(decision(NOW,[dict(live,conclusion='failure')]*2),'dispatch')
        self.assertEqual(decision(NOW,[dict(rows[0],status='queued',conclusion=None)]),'dispatch')

    def test_rearm(self):
        arm,_=embedded()
        arm['api']=lambda url:{'jobs':[dict(name='reserve-722',status='waiting')]}
        r=dict(id=7,created_at=(NOW-timedelta(hours=4)).isoformat(),status='waiting')
        self.assertTrue(arm['covered'](NOW,8,[r]))
        self.assertFalse(arm['covered'](NOW,7,[r]))
        self.assertFalse(arm['covered'](NOW+timedelta(hours=2),8,[r]))
        self.assertFalse(arm['covered'](NOW,8,[dict(r,status='completed')]))
        arm['api']=lambda url:{'jobs':[]}
        self.assertFalse(arm['covered'](NOW,8,[r]))

    def test_real_waits_and_coverage(self):
        offsets=[int(x) for x in re.findall(r"'(\d{3})'",S)]
        self.assertEqual(offsets,list(range(2,723,45)))
        for start in range(60):
            # Every complete intervening clock hour, regardless of arm minute.
            hours={(start+m)//60 for m in offsets}
            self.assertTrue(set(range(1,12)).issubset(hours))
        self.assertIn('deployment: false',S)
        self.assertIn('cancel-in-progress: false',(SOURCES/'broad_crypto_options.yml').read_text())

    def test_late_timer_no_old_hour_and_no_retry_after_uncertain_post(self):
        _,clock=embedded()
        calls=[]
        def api(*args):
            calls.append(args)
            if len(calls)==1:return b'{"created_at":"2025-12-26T10:00:00Z"}'
            if len(calls)==2:return b'{"workflow_runs":[]}'
            raise TimeoutError()
        clock['api']=api
        with patch.dict('os.environ',GITHUB_RUN_ID='1',DELAY='002'):
            with self.assertRaises(TimeoutError):clock['run']()
        self.assertEqual(len(calls),3)
        self.assertEqual(calls[-1],('--method','POST',clock['PATH']+'/dispatches','-f','ref=main'))

    def test_no_writing_secrets_or_recursive_chain(self):
        for keyword in ('secrets.', 'checkout@','DRIVE_TOKEN','Crypto option chain snapshots','Public market research terminal'):
            self.assertNotIn(keyword,S)
        gate=(SOURCES/'public_terminal.yml').read_text().split('  option-fallback:')[1].split('  publish:')[0]
        names=json.loads(gate.split("fromJSON('")[1].split("')")[0])
        self.assertIn('Private 15-minute research archive',names)
        self.assertNotIn('Crypto option chain snapshots',names)
        self.assertIn('head_repository.full_name == github.repository',gate)
