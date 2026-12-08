"""Current-day source failover, cache preservation and the opening-session boundary."""
from contextlib import closing
from datetime import datetime
from pathlib import Path
import json
import tempfile
import unittest
from unittest.mock import patch

import auction_history as history
import database as db
import intraday
import intraday_sources
import tdx_auction


DAY, CODE = '2026-12-08', '002298'
NOW = DAY + 'T13:30:00+08:00'


class CurrentAuctionTests(unittest.TestCase):
    def setUp(self):
        self.archive = Path(tempfile.mkdtemp(prefix='current-auction-')) / 'archive.sqlite3'
        clock = patch.object(db, 'now_iso', return_value=NOW)
        clock.start()
        self.addCleanup(clock.stop)
        with closing(db.connect(self.archive)) as conn:
            db.save_day(conn, DAY, [{'code': CODE, 'name': '样本', 'boards': 1,
                                    'close': 11, 'pct_change': 10}], 'fixture')
            db.save_stock_note(conn, CODE, '保留个人备注', 0)
        self.points = [
            {'time': '09:15:00', 'price': 10.1, 'matched_volume': 1000,
             'unmatched_volume': 500, 'unmatched_side': 'buy', 'kind': 'indicative'},
            {'time': '09:24:57', 'price': 10.2, 'matched_volume': 2000,
             'unmatched_volume': 600, 'unmatched_side': 'sell', 'kind': 'indicative'}]
        self.evidence = {'date': DAY, 'code': CODE, 'points': self.points, 'raw': b'dated fixture'}
        self.quote = {'rc': 0, 'data': {'f57': CODE, 'f60': 1000, 'f59': 2,
            'f86': int(datetime.fromisoformat(NOW).timestamp())}}
        self.ticks = {'rc': 0, 'data': {'code': CODE, 'market': 0, 'prePrice': 10,
            'details': ['09:15:00,10.1,10,0,4', '09:20:00,10.15,15,0,4', '09:25:00,10.2,20,0,1']}}

    def save_actual(self):
        actual = [{'time': '09:25', 'price': 10.2, 'volume': 2000, 'amount': 20400}]
        with closing(intraday.connect(intraday.store_path(self.archive))) as conn, conn:
            conn.execute('INSERT INTO auctions VALUES (?,?,?,?,?,?,?,?)',
                         (DAY, CODE, 'match_only', json.dumps(actual), 'actual', 'sina', NOW, ''))
        return actual

    def test_today_uses_dated_series_and_clears_old_proxy_failure(self):
        history._save(self.archive, DAY, CODE, {'status': 'error', 'points': []}, error='ProxyError')
        actual = self.save_actual()
        with patch.object(tdx_auction, 'history', return_value=self.evidence) as fetch, \
                patch.object(history, 'fetch', side_effect=AssertionError('primary succeeded')):
            result = history.collect(self.archive, DAY, CODE, force=True)
        fetch.assert_called_once_with('sz' + CODE, DAY)
        self.assertEqual(result['points'], self.points)
        self.assertEqual(result['status'], 'full_fields')
        self.assertTrue(result['opening_complete'])
        self.assertNotIn('refresh_error', result)
        self.assertFalse(result['needs_collection'])
        self.assertEqual(intraday.auction_view(self.archive, DAY, CODE)['points'], actual)
        self.assertEqual(intraday.stock_view(self.archive, DAY, CODE)['stock']['note'], '保留个人备注')
        self.assertEqual(next((self.archive.parent / 'intraday_raw').glob('*.bin')).read_bytes(), b'dated fixture')

    def test_today_falls_back_to_verified_current_ticks(self):
        with patch.object(tdx_auction, 'history', side_effect=OSError('TDX offline')), \
                patch.object(history, 'fetch', side_effect=[(self.quote, 'quote'), (self.ticks, 'ticks')]):
            result = history.collect(self.archive, DAY, CODE)
        self.assertEqual(result['source'], history.SOURCE)
        self.assertEqual(len(result['points']), 3)
        self.assertNotIn('refresh_error', result)
        self.assertFalse(result['unmatched_available'])

    def test_fallback_rejects_other_day_and_mismatched_actual_trade(self):
        self.save_actual()
        for wrong in ('date', 'match'):
            quote, ticks = json.loads(json.dumps(self.quote)), json.loads(json.dumps(self.ticks))
            if wrong == 'date':
                quote['data']['f86'] -= 86400
            else:
                ticks['data']['details'][-1] = '09:25:00,10.2,21,0,1'
            with self.subTest(wrong=wrong), \
                    patch.object(tdx_auction, 'history', side_effect=OSError('TDX offline')), \
                    patch.object(history, 'fetch', side_effect=[(quote, 'quote'), (ticks, 'ticks')]):
                result = history.collect(self.archive, DAY, CODE, force=True)
            self.assertFalse(result['points'])
        with patch.object(tdx_auction, 'history', return_value={**self.evidence, 'date': '2026-12-07'}), \
                patch.object(history, 'fetch', side_effect=OSError('EM offline')):
            result = history.collect(self.archive, DAY, CODE, force=True)
        self.assertFalse(result['points'])
        self.assertIn('日期或代码不符', result['refresh_error'])

    def test_both_sources_fail_without_erasing_cached_points(self):
        previous = history.normalize_eastmoney(self.quote, self.ticks, DAY, CODE)
        history._save(self.archive, DAY, CODE, previous)
        with patch.object(tdx_auction, 'history', side_effect=OSError('TDX offline')), \
                patch.object(history, 'fetch', side_effect=OSError('EM offline')):
            result = history.collect(self.archive, DAY, CODE, force=True)
        self.assertEqual(result['points'], previous['points'])
        self.assertIn('TDX offline', result['refresh_error'])
        self.assertIn('EM offline', result['refresh_error'])

    def test_richer_series_keeps_previous_reference_and_unique_ticks(self):
        previous = history.normalize_eastmoney(self.quote, self.ticks, DAY, CODE)
        history._save(self.archive, DAY, CODE, previous)
        with patch.object(tdx_auction, 'history', return_value=self.evidence), \
                patch.object(history, 'fetch', side_effect=AssertionError('primary succeeded')):
            result = history.collect(self.archive, DAY, CODE, force=True)
        self.assertEqual(result['previous_close'], 10)
        self.assertEqual(len(result['points']), 4)
        self.assertEqual(result['previous_evidence']['points'], previous['points'])
        with patch.object(tdx_auction, 'history', side_effect=OSError('offline')), \
                patch.object(history, 'fetch', side_effect=AssertionError('keep richer cache')):
            failed = history.collect(self.archive, DAY, CODE, force=True)
        self.assertEqual(failed['points'], result['points'])
        self.assertEqual(failed['status'], 'full_fields')

    def test_preopen_full_fields_refresh_after_0925_then_reuse_offline(self):
        with patch.object(db, 'now_iso', return_value=DAY + 'T09:20:00+08:00'), \
                patch.object(tdx_auction, 'history', return_value=self.evidence):
            result = history.collect(self.archive, DAY, CODE)
        self.assertFalse(result['opening_complete'])
        self.assertTrue(history.view(self.archive, DAY, CODE)['needs_collection'])
        with patch.object(tdx_auction, 'history', return_value=self.evidence):
            result = history.collect(self.archive, DAY, CODE)
        self.assertTrue(result['opening_complete'])
        with patch.object(tdx_auction, 'history', side_effect=AssertionError('reuse finished opening')), \
                patch.object(history, 'fetch', side_effect=AssertionError('reuse finished opening')):
            self.assertEqual(history.collect(self.archive, DAY, CODE)['points'], result['points'])

    def test_next_day_finishes_preopen_cache_and_checks_actual_separately(self):
        with patch.object(db, 'now_iso', return_value=DAY + 'T09:20:00+08:00'), \
                patch.object(tdx_auction, 'history', return_value=self.evidence):
            history.collect(self.archive, DAY, CODE)
        actual = {'points': [{'time': '09:25', 'price': 10.2, 'volume': 2000, 'amount': 20400}], 'raw': b'actual'}
        with patch.object(db, 'now_iso', return_value='2026-12-09T10:00:00+08:00'), \
                patch.object(intraday, '_cached', return_value=({(DAY, CODE): {'previous_close': 10}}, {})), \
                patch('tdx_minutes.auction_history', return_value=actual) as match, \
                patch.object(tdx_auction, 'history', return_value=self.evidence) as series, \
                patch.object(history, 'fetch', side_effect=AssertionError('historical date')):
            result = history.collect(self.archive, DAY, CODE)
        self.assertEqual(match.call_count, 1)
        self.assertEqual(series.call_count, 1)
        self.assertTrue(result['opening_complete'])
        self.assertTrue(result['historical_match_checked'])
        self.assertEqual(intraday.auction_view(self.archive, DAY, CODE)['points'], actual['points'])

    def test_card_collection_can_restore_auction_while_minutes_refresh_fails(self):
        with patch.object(tdx_auction, 'history', return_value=self.evidence), \
                patch.object(intraday_sources, 'fetch_json', side_effect=OSError('HTTP offline')), \
                patch.object(history, 'fetch', side_effect=AssertionError('primary succeeded')):
            result = intraday_sources.collect_requested(self.archive, DAY, CODE)
        self.assertEqual(result['auction']['history']['points'], self.points)
        self.assertEqual(result['date'], DAY)
        self.assertEqual(result['stock']['code'], CODE)

    def test_complete_import_is_preserved_even_with_manual_refresh_today(self):
        history.import_data(self.archive, {'schema': 1, 'date': DAY, 'code': CODE,
            'source': 'imported evidence', 'volume_unit': 'shares', 'points': self.points})
        with patch.object(tdx_auction, 'history', side_effect=AssertionError('preserve import')), \
                patch.object(history, 'fetch', side_effect=AssertionError('preserve import')):
            result = history.collect(self.archive, DAY, CODE, force=True)
        self.assertEqual(result['source'], 'imported evidence')
        self.assertEqual(len(result['points']), 2)


if __name__ == '__main__':
    unittest.main()
