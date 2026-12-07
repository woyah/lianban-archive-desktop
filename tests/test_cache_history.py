"""Batch coverage, safe resume and dated valuation validation."""
from contextlib import closing
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import database as db
import intraday
from tools import cache_history as cache
from tools import cache_history_details as details


class HistoryCacheTests(unittest.TestCase):
    def setUp(self):
        self.directory = Path(tempfile.mkdtemp(prefix='history-cache-test-'))
        self.path = self.directory / 'archive.sqlite3'
        self.rows = [dict(date='2025-12-01', code=code, name=name, boards=1, close=11, pct_change=10)
                     for code, name in [('000001', '*ST样本'), ('300001', '创业样本'), ('688001', '科创样本')]]
        with closing(db.connect(self.path)) as conn:
            db.save_day(conn, '2025-12-01', self.rows, 'test')
        with closing(intraday.connect(intraday.store_path(self.path))):
            pass

    def test_scope_keeps_all_recorded_markets_and_st(self):
        self.assertEqual([row['code'] for row in cache.events(self.path, '2025-12-01', '2026-12-07')],
                         ['000001', '300001', '688001'])

    def test_snapshot_is_consistent_and_never_replaced(self):
        target = self.directory / 'before'
        cache.snapshot(self.path, target)
        original = (target / 'archive.sqlite3').read_bytes()
        with closing(db.connect(self.path)) as conn:
            db.save_blacklist(conn, '000001', 'add')
        cache.snapshot(self.path, target)
        self.assertEqual((target / 'archive.sqlite3').read_bytes(), original)

    def test_resume_uses_actual_cache_and_retries_failed_jobs(self):
        with closing(intraday.connect(intraday.store_path(self.path))) as conn, conn:
            conn.execute('INSERT INTO sessions VALUES (?,?,?,?,?,?,?,?,?)',
                         ('2025-12-01', '000001', 'test', 'ok', '', db.now_iso(), '', 10, '[]'))
        with patch.object(cache, 'collect_chart', return_value=('error', 'offline')) as fetch:
            cache.run_phase(self.path, self.rows, 'minutes', self.directory, 1)
            self.assertEqual(fetch.call_count, 2)
            cache.run_phase(self.path, self.rows, 'minutes', self.directory, 1)
            self.assertEqual(fetch.call_count, 4)

    def test_process_is_not_reported_as_actual_match(self):
        with patch('auction_history.collect_historical_series') as collect:
            collect.return_value = {'status': 'full_fields', 'points': [{}, {}]}
            status, _ = cache.collect_chart(self.path, self.rows[0], 'process')
            self.assertEqual(status, 'ok')
            self.assertIn('待单独核验', collect.call_args.args[3]['refresh_error'])
        result = cache.report(self.path, self.rows, self.directory)
        self.assertEqual(result['totals']['match_ok'], 0)
        self.assertEqual(result['missing_records'], 3)

    def test_invalid_match_is_retried_on_a_new_connection(self):
        stream = Mock()
        with patch.object(cache.tdx_minutes._worker, 'stream', stream, create=True), \
                patch('auction_history.collect_historical_match', side_effect=[
                    {'refresh_error': '历史成交时刻无效'}, {'historical_match_checked': True}]) as collect, \
                patch('intraday.auction_view', side_effect=[
                    {'status': 'unavailable', 'points': []},
                    {'status': 'match_only', 'points': [{'time': '09:25'}]}]):
            status, message = cache.collect_chart(self.path, self.rows[0], 'match')
        self.assertEqual((status, message), ('ok', ''))
        self.assertEqual(collect.call_count, 2)
        stream.close.assert_called_once()

    def test_valuation_rejects_another_date_before_saving(self):
        row = {'SECUCODE': '000001.SZ', 'TRADE_DATE': '2025-12-02', 'CLOSE_PRICE': 11,
               'TOTAL_MARKET_CAP': 100, 'NOTLIMITED_MARKETCAP_A': 80}
        response = Mock(content=b'raw')
        response.json.return_value = {'success': True, 'result': {'pages': 1, 'count': 1, 'data': [row]}}
        with patch('requests.get', return_value=response), self.assertRaises(ValueError):
            details.valuations(self.path, '2025-12-01', self.rows[:1])
        self.assertIsNone(details.QueryCache(self.path).get('valuation:000001:2025-12-01', 'eastmoney-close-v1'))

    def test_valuation_retains_only_verified_close_and_reports_missing(self):
        rows = [{'SECUCODE': '000001.SZ', 'TRADE_DATE': '2025-12-01', 'CLOSE_PRICE': 11,
                 'TOTAL_MARKET_CAP': 100, 'NOTLIMITED_MARKETCAP_A': 80},
                {'SECUCODE': '300001.SZ', 'TRADE_DATE': '2025-12-01', 'CLOSE_PRICE': 99,
                 'TOTAL_MARKET_CAP': 100, 'NOTLIMITED_MARKETCAP_A': 80}]
        response = Mock(content=b'raw')
        response.json.return_value = {'success': True, 'result': {'pages': 1, 'count': 2, 'data': rows}}
        with patch('requests.get', return_value=response), patch.object(details.time, 'sleep'):
            result = details.valuations(self.path, '2025-12-01', self.rows[:2])
        self.assertEqual(result, {'saved': 1, 'total': 2})
        with closing(cache.read_connection(self.path.with_name(self.path.name+'.queries.sqlite3'))) as conn:
            self.assertEqual(tuple(conn.execute('SELECT key,retained FROM results').fetchone()),
                             ('valuation:000001:2025-12-01', 1))


if __name__ == '__main__':
    unittest.main()
