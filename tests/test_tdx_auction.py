"""Dated indicative snapshots, separate from actual opening trades."""
from contextlib import closing
from pathlib import Path
from struct import pack
import json
import tempfile
import unittest
from unittest.mock import patch

import auction_history
import database as db
import intraday


def packet(rows):
    return pack('<H', len(rows)) + b''.join(
        pack('<HfIiBB', minute, price, matched, unmatched, 0, second)
        for minute, second, price, matched, unmatched in rows)


ROWS = [(555, 0, 10.16, 6, 332), (564, 57, 10.16, 637, -307),
        (565, 0, 10.17, 700, 0), (897, 0, 10.4, 800, 20)]


class AuctionProcessTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix='auction-process-')
        self.addCleanup(self.directory.cleanup)
        self.archive = Path(self.directory.name) / 'archive.sqlite3'
        with closing(db.connect(self.archive)) as conn:
            db.save_day(conn, '2025-12-12', [{'code': '002298', 'name': '样本',
                'boards': 1, 'close': 11, 'pct_change': 10}], 'fixture')
            db.save_stock_note(conn, '002298', '保留个人备注', 0)

    def test_old_checked_match_is_eligible_for_process_upgrade(self):
        auction_history._save(self.archive, '2025-12-12', '002298', {
            'status': 'matched_only', 'historical_match_checked': True,
            'points': [{'time': '09:25:00', 'price': 10.17, 'matched_volume': 70000}]})
        self.assertTrue(auction_history.view(self.archive, '2025-12-12', '002298')['needs_collection'])

    def test_decode_seconds_units_direction_and_keep_indicative_match_separate(self):
        import tdx_auction
        points = tdx_auction.decode(packet(ROWS))
        self.assertEqual(len(points), 3)
        self.assertEqual(points[0], {'time': '09:15:00', 'price': 10.16,
            'matched_volume': 600, 'unmatched_volume': 33200, 'unmatched_side': 'buy',
            'kind': 'indicative'})
        self.assertEqual(points[1]['unmatched_side'], 'sell')
        self.assertEqual(points[1]['matched_volume'], 63700)
        self.assertEqual(points[-1]['kind'], 'indicative')
        self.assertEqual(points[-1]['unmatched_side'], 'none')

    def test_invalid_or_truncated_series_is_rejected(self):
        import tdx_auction
        for bad in [packet(ROWS)[:-1], packet([ROWS[1], ROWS[0]]),
                    packet([(555, 60, 10, 1, 0)]),
                    packet([(555, 0, float('nan'), 1, 0)]),
                    packet([(555, 0, -1, 1, 0)]), packet([(570, 0, 10, 1, 0)])]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                tdx_auction.decode(bad)

    def test_post_auction_boundary_update_does_not_discard_opening_history(self):
        import tdx_auction
        rows = [ROWS[0], ROWS[1], (565, 1, 10.17, 700, 20), ROWS[-1],
                (900, 1, 10.4, 800, 10)]
        points = tdx_auction.decode(packet(rows))
        self.assertEqual([point['time'] for point in points], ['09:15:00', '09:24:57'])
        self.assertTrue(all(point['kind'] == 'indicative' for point in points))

    def test_multiple_updates_in_one_second_keep_final_observation(self):
        import tdx_auction
        raw = packet([ROWS[0], (555, 0, 10.2, 8, -20), ROWS[1], ROWS[1]])
        with patch.object(tdx_auction, '_fetch', return_value=raw):
            result = tdx_auction.history('sh600272', '2026-08-14')
        self.assertEqual(result['raw'], raw, 'all original updates remain available')
        self.assertEqual(len(result['points']), 2)
        self.assertEqual(result['points'][0]['price'], 10.2)
        self.assertEqual(result['points'][0]['matched_volume'], 800)
        self.assertEqual(result['points'][0]['unmatched_side'], 'sell')

    def test_dated_request_uses_dedicated_nodes_and_fails_over_empty_history(self):
        import tdx_auction
        with patch.object(tdx_auction, '_fetch', side_effect=[pack('<H', 0), packet(ROWS)]) as fetch:
            result = tdx_auction.history('sz002298', '2025-12-12')
        self.assertEqual(len(result['points']), 3)
        request = fetch.call_args.args[1]
        self.assertEqual(request[10:12], pack('<H', 0x056a))
        self.assertEqual(request[12:20], b'\x00\x00002298')
        self.assertEqual(request[20:24], pack('<I', 20251212))
        self.assertNotEqual(fetch.call_args_list[0].args[0], fetch.call_args_list[1].args[0])
        self.assertEqual(result['date'], '2025-12-12')
        self.assertEqual(result['code'], '002298')

    def test_process_upgrade_keeps_actual_match_and_reopens_offline(self):
        import tdx_auction
        match = [{'time': '09:25', 'price': 10.18, 'volume': 80000, 'amount': 814400}]
        with closing(intraday.connect(intraday.store_path(self.archive))) as conn, conn:
            conn.execute('INSERT INTO auctions VALUES (?,?,?,?,?,?,?,?)',
                ('2025-12-12', '002298', 'match_only', json.dumps(match),
                 'actual match', 'dated trades', db.now_iso(), ''))
        auction_history._save(self.archive, '2025-12-12', '002298', {
            'status': 'matched_only', 'historical_match_checked': True,
            'points': [{'time': '09:25:00', 'price': 10.18, 'matched_volume': 80000}]})
        with patch.object(tdx_auction, '_fetch', return_value=packet(ROWS)), \
                patch('tdx_minutes.auction_history', side_effect=AssertionError('reuse actual match')):
            result = auction_history.collect(self.archive, '2025-12-12', '002298')
        self.assertEqual(result['status'], 'full_fields')
        self.assertEqual(len(result['points']), 3)
        self.assertEqual(intraday.auction_view(self.archive, '2025-12-12', '002298')['points'], match)
        with patch.object(tdx_auction, '_fetch', side_effect=AssertionError('cached process stays offline')):
            again = auction_history.collect(self.archive, '2025-12-12', '002298')
        self.assertFalse(again['needs_collection'])
        self.assertEqual(again['points'], result['points'])
        detail = intraday.stock_view(self.archive, '2025-12-12', '002298')
        self.assertEqual(detail['stock']['note'], '保留个人备注')
        self.assertEqual(detail['auction']['unmatched'], {
            'time': '09:25:00', 'price': 10.17, 'side': 'none', 'volume': 0, 'amount': 0})

    def test_failed_process_fetch_preserves_evidence_and_cools_down(self):
        import tdx_auction
        previous = {'status': 'matched_only', 'historical_match_checked': True,
                    'points': [{'time': '09:25:00', 'price': 10.18, 'matched_volume': 80000}]}
        auction_history._save(self.archive, '2025-12-12', '002298', previous)
        with patch.object(tdx_auction, '_fetch', side_effect=OSError('offline')):
            result = auction_history.collect(self.archive, '2025-12-12', '002298')
        self.assertEqual(result['points'], previous['points'])
        self.assertTrue(result['historical_series_checked'])
        self.assertFalse(result['needs_collection'])
        self.assertIn('refresh_error', result)

    def test_process_success_does_not_prevent_retry_of_missing_actual_match(self):
        import tdx_auction
        with patch.object(tdx_auction, '_fetch', return_value=packet(ROWS)):
            result = auction_history.collect(self.archive, '2025-12-12', '002298')
        self.assertEqual(result['status'], 'full_fields')
        self.assertIn('refresh_error', result, 'missing reference for actual match remains visible')
        with closing(intraday.connect(intraday.store_path(self.archive))) as conn, conn:
            conn.execute("UPDATE auction_history SET checked_at='2025-12-12T15:00:00+08:00'")
        self.assertTrue(auction_history.view(self.archive, '2025-12-12', '002298')['needs_collection'])
        session = {('2025-12-12', '002298'): {'previous_close': 10}}
        match = {'points': [{'time': '09:25', 'price': 10.18, 'volume': 80000, 'amount': 814400}], 'raw': b'actual'}
        with patch.object(intraday, '_cached', return_value=(session, {})), \
                patch('tdx_minutes.auction_history', return_value=match), \
                patch.object(tdx_auction, '_fetch', side_effect=AssertionError('reuse saved process')):
            retried = auction_history.collect(self.archive, '2025-12-12', '002298', force=True)
        self.assertEqual(retried['points'], result['points'])
        self.assertNotIn('refresh_error', retried)
        self.assertEqual(intraday.auction_view(self.archive, '2025-12-12', '002298')['points'], match['points'])

    def test_sparse_new_series_keeps_old_unique_points_and_original_evidence(self):
        import tdx_auction
        previous = {'status': 'matched_only', 'historical_match_checked': True,
            'source': 'previous source', 'points': [
                {'time': '09:20:00', 'price': 10.12, 'matched_volume': 5000},
                {'time': '09:25:00', 'price': 10.18, 'matched_volume': 80000}]}
        auction_history._save(self.archive, '2025-12-12', '002298', previous)
        with patch.object(tdx_auction, '_fetch', return_value=packet(ROWS)):
            result = auction_history.collect(self.archive, '2025-12-12', '002298')
        retained = next(p for p in result['points'] if p['time'] == '09:20:00')
        self.assertEqual(retained['matched_volume'], 5000)
        self.assertNotIn('unmatched_volume', retained)
        self.assertEqual(retained['source'], 'previous source')
        self.assertEqual(result['previous_evidence']['points'], previous['points'])


if __name__ == '__main__':
    unittest.main()
