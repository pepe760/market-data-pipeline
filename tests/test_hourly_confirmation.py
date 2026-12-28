from datetime import datetime
from unittest import TestCase
from unittest.mock import patch
import collection_watchdog as guard


class ConfirmationTests(TestCase):
    hour = guard.stamp('2026-12-28T13:00:00Z')
    keys = ('hours', 'ccxt_verified_hours', 'market5_verified_hours')
    lanes = {'crypto_options','ccxt_history','market5'}

    def exercise(self, *, missing=None, rollover=False, extra=None):
        prior = self.hour-guard.timedelta(hours=1)
        before = self.hour+guard.timedelta(minutes=7)
        after = self.hour+guard.timedelta(minutes=11)
        end = self.hour+guard.timedelta(hours=1) if rollover else after
        state = {key:[prior.isoformat()] for key in self.keys}
        if missing:
            state[missing] = []
        pending = {'market5','crypto_options'}
        if extra:
            pending.add(extra)
        with patch.object(guard,'datetime') as clock, patch.object(guard.time,'sleep') as wait, \
             patch.object(guard,'receipts',return_value=[{}]) as read, \
             patch.object(guard,'option_hour',return_value=self.hour), \
             patch.object(guard,'ccxt_hour',return_value=self.hour), \
             patch.object(guard,'market5_hour',return_value=self.hour), \
             patch.object(guard,'recover') as dispatch:
            clock.now.side_effect = [before,after,end]
            clock.fromisoformat.side_effect = datetime.fromisoformat
            guard.confirm_hourly('test/',state,self.lanes,pending,before)
            dispatch.assert_not_called()
            self.assertLessEqual(wait.call_count,1)
            self.assertLessEqual(read.call_count,3)
            if extra:
                wait.assert_not_called()
                read.assert_not_called()
        return state,pending

    def test_requires_both_hours_for_each_feed(self):
        state,pending = self.exercise()
        self.assertFalse(pending)
        for key in self.keys:
            self.assertIn(self.hour.isoformat(),state[key])
        for key in self.keys:
            state,pending = self.exercise(missing=key)
            self.assertEqual(pending,{'market5','crypto_options'})
            self.assertNotIn(self.hour.isoformat(),state['hours'])

    def test_skips_other_work_and_fails_closed_on_rollover(self):
        self.assertIn('Pages',self.exercise(extra='Pages')[1])
        self.assertIn('market5',self.exercise(rollover=True)[1])
