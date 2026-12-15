"""Dated minute/auction backfill, real cache reuse and safe source boundaries."""
from contextlib import closing
from struct import pack
import unittest
from unittest.mock import patch

from tools.testing import temporary_workspace
import database as db
import intraday
import intraday_sources as sources
import tdx_minutes as tdx
import auction_history
import intraday_comparison


def integer(number):
    value = abs(number)
    first = (value & 63) | (64 if number < 0 else 0)
    value >>= 6
    result = bytearray([first | (128 if value else 0)])
    while value:
        part = value & 127
        value >>= 7
        result.append(part | (128 if value else 0))
    return bytes(result)


def minute_packet(count=240):
    return pack('<Hf', count, 10) + b''.join(
        integer(1100 if i == 0 else 0) + integer(0) + integer(100)
        for i in range(count))


def tick_packet(rows, previous=10):
    data, price = bytearray(pack('<Hf', len(rows), previous)), 0
    for clock, value, volume in rows:
        hour, minute = map(int, clock.split(':'))
        data.extend(pack('<H', hour * 60 + minute) + integer(value - price)
                    + integer(volume) + integer(2) + integer(0))
        price = value
    return bytes(data)


class HistoricalStockChartTests(unittest.TestCase):
    def setUp(self):
        historical_source = patch('tdx_auction.history', side_effect=OSError('fixture has no process'))
        historical_source.start()
        self.addCleanup(historical_source.stop)

    def test_minute_end_samples_have_real_times_units_and_unknown_amount(self):
        with patch.object(tdx, '_history', return_value=minute_packet()):
            data = tdx.stock_history('sz002298', '2025-12-05')
        self.assertEqual(data['previous_close'], 10)
        self.assertEqual(len(data['points']), 240)
        self.assertEqual([data['points'][i]['time'] for i in (0, 119, 120, 239)],
                         ['09:31', '11:30', '13:01', '15:00'])
        self.assertEqual(data['points'][0]['volume'], 10000)
        self.assertIsNone(data['points'][0]['amount'])
        self.assertIsNone(data['points'][0]['average'])
        event = {'date': '2025-12-05', 'code': '002298', 'close': 11,
                 'minute_sampling': 'end'}
        self.assertEqual(intraday.validate_points(data['points'], event)[0], 'ok')

    def test_history_auction_walks_back_to_first_page_and_checks_reference(self):
        newest = tick_packet([('14:59', 1100, 3)] * 1999 + [('15:00', 1100, 4)])
        oldest = tick_packet([('09:25', 1090, 20), ('09:30', 1100, 10)])
        calls = []
        def exchange(packet):
            calls.append(packet)
            offset = int.from_bytes(packet[-4:-2], 'little')
            return newest if offset == 0 else oldest if offset == 2000 else pack('<Hf', 0, 10)
        with patch.object(tdx, '_request', side_effect=exchange):
            result = tdx.auction_history('sz002298', '2025-12-05', 10)
        self.assertEqual(result['points'], [{'time': '09:25', 'price': 10.9,
                                            'volume': 2000, 'amount': 21800}])
        self.assertEqual(int.from_bytes(calls[0][12:16], 'little'), 20251205)
        with patch.object(tdx, '_request', return_value=tick_packet([('09:25', 1090, 20)], previous=9)):
            with self.assertRaisesRegex(ValueError, '昨收'):
                tdx.auction_history('sz002298', '2025-12-05', 10)

    def test_after_close_fixed_price_trades_do_not_hide_opening_auction(self):
        raw = bytearray(tick_packet([('09:25', 1090, 20), ('15:08', 1100, 2)]))
        raw[-2] = 5  # TDX marks the post-close session separately.
        with patch.object(tdx, '_request', return_value=bytes(raw)):
            result = tdx.auction_history('sz002298', '2025-12-05', 10)
        self.assertEqual(result['points'][0]['volume'], 2000)

    def test_last_break_is_a_trade_transition_across_pages_not_the_last_seal(self):
        newest = tick_packet([('14:05', 1099, 1)] * 1999 + [('15:00', 1040, 1)])
        oldest = tick_packet([('09:25', 1100, 1), ('09:30', 1099, 10), ('14:01', 1100, 2)])
        row = dict(code='002298', name='样本', date='2025-12-05', close=10.4, pct_change=4, last_time='14:01:01')
        with patch.object(tdx, '_request', side_effect=[newest, oldest]):
            self.assertEqual(sources.last_broken_minute(row), '14:05')
        for ticks in [[('09:25', 1099, 1), ('15:00', 1040, 1)],
                      [('09:25', 1100, 1), ('09:30', 1099, 1), ('15:00', 1040, 1)]]:
            with patch.object(tdx, '_request', return_value=tick_packet(ticks)):
                self.assertIsNone(sources.last_broken_minute(row))
        with patch.object(tdx, '_request', return_value=tick_packet([('09:25', 1100, 1), ('15:00', 1050, 1)])):
            with self.assertRaisesRegex(ValueError, '收盘'):
                sources.last_broken_minute(row)

    def test_bad_minutes_and_ambiguous_auction_are_rejected(self):
        with patch.object(tdx, '_history', return_value=minute_packet(239)[:-1]):
            with self.assertRaises(ValueError):
                tdx.stock_history('sz002298', '2025-12-05')
        for rows in ([('09:25', 1100, 2), ('09:25', 1100, 3)],
                     [('09:30', 1100, 2), ('09:25', 1100, 3)]):
            with self.subTest(rows=rows), patch.object(tdx, '_request', return_value=tick_packet(rows)):
                with self.assertRaises(ValueError):
                    tdx.auction_history('sz002298', '2025-12-05', 10)

    def test_old_card_collects_dated_sources_and_reopens_offline(self):
        archive = temporary_workspace(self) / "archive.sqlite3"
        with closing(db.connect(archive)) as conn:
            db.save_day(conn, '2025-12-05', [{'code': '002298', 'name': '样本', 'boards': 1,
                                           'close': 11, 'pct_change': 10}], 'fixture')
            db.save_stock_note(conn, '002298', '保留备注', 0)
        def exchange(packet):
            if packet[:12] == tdx.HISTORY:
                return minute_packet()
            offset = int.from_bytes(packet[-4:-2], 'little')
            return tick_packet([('09:25', 1090, 20), ('09:30', 1100, 10)]) if offset == 0 else pack('<Hf', 0, 10)
        with patch.object(tdx, '_request', side_effect=exchange), \
                patch.object(sources, 'fetch_json', side_effect=OSError('recent source has no old session')), \
                patch('auction_history.fetch', side_effect=OSError('latest-only endpoint')):
            result = sources.collect_requested(archive, '2025-12-05', '002298')
        self.assertEqual(result['status'], 'ok')
        self.assertEqual(len(result['points']), 240)
        self.assertEqual(result['auction']['points'][0]['volume'], 2000)
        self.assertFalse(result['needs_collection'])
        self.assertIn('09:15', result['auction']['history']['note'])
        with patch.object(tdx, '_request', side_effect=AssertionError('cached chart must stay offline')), \
                patch.object(sources, 'fetch_json', side_effect=AssertionError('cached chart must stay offline')), \
                patch('auction_history.fetch', side_effect=AssertionError('cached chart must stay offline')):
            reopened = sources.collect_requested(archive, '2025-12-05', '002298')
        self.assertEqual(reopened['points'], result['points'])
        self.assertEqual(reopened['stock']['note'], '保留备注')

    def test_partial_recent_cache_upgrades_without_overlapping_opening_volume(self):
        archive = temporary_workspace(self) / "archive.sqlite3"
        event = {'date': '2025-12-05', 'code': '002298', 'name': '样本', 'boards': 1,
                 'close': 11, 'pct_change': 10}
        with closing(db.connect(archive)) as conn:
            db.save_day(conn, event['date'], [event], 'fixture')
        with closing(intraday.connect(intraday.store_path(archive))) as conn:
            intraday.save_session(conn, event, [{'time': '09:30', 'price': 11, 'volume': 100,
                                               'amount': 1100}], 'fixture', '')
        with patch.object(tdx, '_request', return_value=minute_packet()), \
                patch.object(sources, 'fetch_json', side_effect=OSError('no recent history')), \
                patch.object(tdx, 'auction_history', side_effect=OSError('no ticks')):
            result = sources.collect_requested(archive, event['date'], event['code'])
        self.assertEqual(result['status'], 'ok')
        self.assertEqual(len(result['points']), 240)
        self.assertEqual(result['points'][0]['time'], '09:31')
        self.assertEqual(result['points'][0]['volume'], 10000)

    def test_old_unsupported_marker_retries_new_source_and_preserves_richer_evidence(self):
        archive = temporary_workspace(self) / "archive.sqlite3"
        day, code = '2025-12-05', '002298'
        with closing(db.connect(archive)) as conn:
            db.save_day(conn, day, [{'code': code, 'name': '样本', 'boards': 1,
                                    'close': 11, 'pct_change': 10}], 'fixture')
        data = {'status': 'matched_only', 'points': [
            {'time': '09:15:00', 'price': 10.8, 'matched_volume': 1000},
            {'time': '09:25:00', 'price': 10.9, 'matched_volume': 2000}], 'note': '公开竞价过程'}
        auction_history._save(archive, day, code, data)
        with patch.object(tdx, '_history', return_value=minute_packet()):
            sources.collect_historical_minutes(archive, day, code, intraday.stock_view(archive, day, code))
        with patch.object(tdx, '_request', return_value=tick_packet([('09:25', 1090, 20)])):
            result = auction_history.collect(archive, day, code)
        self.assertEqual(result['points'], data['points'])
        self.assertFalse(result['needs_collection'])

    def test_comparison_candidates_also_use_historical_minutes(self):
        archive = temporary_workspace(self) / "archive.sqlite3"
        with closing(db.connect(archive)) as conn:
            db.save_day(conn, '2025-12-05', [{'code': '002298', 'name': '样本', 'boards': 1,
                                           'close': 11, 'pct_change': 10}], 'fixture')
        with patch.object(tdx, '_request', return_value=minute_packet()), \
                patch.object(sources, 'fetch_json', side_effect=ValueError('outside recent window')):
            result = intraday_comparison.collect(archive, '2025-12-05', '002298')
        row, = result['rows']
        self.assertEqual(row['status'], 'ok')
        self.assertEqual(len(row['points']), 240)

    def test_undated_sina_reply_cannot_contaminate_historical_auction(self):
        archive = temporary_workspace(self) / "archive.sqlite3"
        with closing(db.connect(archive)) as conn:
            db.save_day(conn, '2025-12-05', [{'code': '002298', 'name': '样本', 'boards': 1,
                                           'close': 11, 'pct_change': 10}], 'fixture')
        def recent(url, *_args):
            if url == sources.AUCTION_URL:
                return [{'symbol': 'sz002298', 'ticktime': '09:25:00', 'price': '12', 'volume': '5000'}], 'undated.json'
            raise OSError('no old minutes')
        def exchange(packet):
            return minute_packet() if packet[:12] == tdx.HISTORY else tick_packet([('09:25', 1090, 20)])
        with patch.object(tdx, '_request', side_effect=exchange), patch.object(sources, 'fetch_json', side_effect=recent):
            result = sources.collect_requested(archive, '2025-12-05', '002298')
        self.assertEqual(result['auction']['points'][0]['price'], 10.9)

    def test_conflicting_actual_match_does_not_replace_existing_auction_process(self):
        archive = temporary_workspace(self) / "archive.sqlite3"
        day, code = '2025-12-05', '002298'
        with closing(db.connect(archive)) as conn:
            db.save_day(conn, day, [{'code': code, 'name': '样本', 'boards': 1,
                                    'close': 11, 'pct_change': 10}], 'fixture')
        with patch.object(tdx, '_history', return_value=minute_packet()):
            sources.collect_historical_minutes(archive, day, code, intraday.stock_view(archive, day, code))
        data = {'status': 'matched_only', 'points': [
            {'time': '09:15:00', 'price': 10.8, 'matched_volume': 1000},
            {'time': '09:25:00', 'price': 10.9, 'matched_volume': 2000}], 'note': '公开竞价过程'}
        auction_history._save(archive, day, code, data)
        with patch.object(tdx, '_request', return_value=tick_packet([('09:25', 1080, 30)])):
            result = auction_history.collect(archive, day, code)
        self.assertEqual(result['points'], data['points'])
        self.assertIn('不一致', result['refresh_error'])
        self.assertEqual(intraday.auction_view(archive, day, code)['points'], [])


if __name__ == '__main__':
    unittest.main()
