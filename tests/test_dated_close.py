import unittest
from unittest.mock import patch
import public_terminal as t

class CloseTests(unittest.TestCase):
    def test_close_only(self):
        point=dict(date='12/15/2026',low='$10',high='$11',close='$10.5',volume='N/A')
        data=dict(symbol='AACO',tradesTable=dict(rows=[point]))
        with patch.object(t,'fetch',return_value=dict(status=dict(rCode=200),data=data)), patch.object(t,'utc_now',return_value=t.datetime(2026,12,16,tzinfo=t.UTC)):
            r=dict(symbol='AACO',market='US',series=[])
            out=t.dated_close(r,'2026-12-15')
            self.assertEqual(out['quality'],'CLOSE_VOLUME_UNKNOWN')
            self.assertEqual(out['series'],[])
            self.assertFalse(t.missing_cash_close(out,'2026-12-15'))
            for k,v in [('close','$15'),('date','12/14/2026')]:
                with patch.dict(point,{k:v}),self.assertRaises(t.SourceError):
                    t.dated_close(r,'2026-12-15')
            data['symbol']='AAC'
            with self.assertRaises(t.SourceError):t.dated_close(r,'2026-12-15')
