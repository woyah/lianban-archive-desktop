"""Disk accounting and lossless rotation using only synthetic, isolated files."""
from contextlib import closing
import gzip
import json
import os
from pathlib import Path
import sqlite3
from threading import Event
import unittest
from unittest.mock import patch

from tools.testing import temporary_workspace
from tools import cache_history
import storage_space as space


class StorageSpaceTests(unittest.TestCase):
    def setUp(self):
        self.base = temporary_workspace(self)
        self.root = self.base / 'versions/v1/lianban-archive-desktop'
        self.root.mkdir(parents=True)
        (self.base / 'managed-project.txt').write_text('lianban-archive-desktop-macos')
        self.data = self.base / 'external'
        self.data.mkdir()
        self.db = self.data / 'archive.sqlite3'
        with closing(sqlite3.connect(self.db)) as conn, conn:
            conn.execute('CREATE TABLE sample(value)')
            conn.execute('INSERT INTO sample VALUES (zeroblob(16384))')
        self.original = self.db.read_bytes()
        self.folder = self.base / 'snapshots'
        self.folder.mkdir()

    def backup(self, index, path=None):
        path = path or self.folder / f'before-2026.12.15.{index}-{index:032x}.sqlite3'
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(self.original)
        os.utime(path, (1700000000 + index, 1700000000 + index))
        return path

    def test_counts_selected_data_sidecars_caches_and_builds_once(self):
        for path, size in [('archive.sqlite3-wal', 7), ('intraday.sqlite3', 15),
                           ('personal-preferences.sqlite3', 8), ('archive.seals.sqlite3', 3),
                           ('archive.sqlite3.queries.sqlite3', 10), ('raw/a', 11),
                           ('intraday_raw/nested/b', 12), ('history-cache/report.json', 13),
                           ('backups/notes.txt', 14), ('unrelated.txt', 80)]:
            target = self.data / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(bytes(size))
        for path in (self.root / '.build', self.root / 'dist', self.base / 'downloads'):
            path.mkdir()
            (path / 'file').write_bytes(b'package')
        (self.root / '.build' / 'link').symlink_to(self.data, target_is_directory=True)
        os.link(self.db, self.root / 'dist/copy')
        self.backup(1)
        self.backup(2, self.data / 'history-cache/2026-01-01_2026-01-02/before/archive.sqlite3')
        info = space.measure(self.db, self.root)
        self.assertEqual(info['sizes'], dict(database=len(self.original) + 33, cache=46,
                                             snapshots=2 * len(self.original) + 14, builds=21))
        self.assertEqual(info['total'], sum(info['sizes'].values()))
        self.assertEqual((info['plain'], info['compressed']), (2, 0))

    def test_retains_ten_groups_across_sources_and_verifies_restorable_gzip(self):
        files = [self.backup(i) for i in range(10)]
        prefs = [self.backup(i, self.folder / ('personal-preferences-' + files[i].name)) for i in (0, 2)]
        self.backup(10, self.data / 'backups' / ('before-personal-import-' + 'b'*32 + '.sqlite3'))
        self.backup(11, self.folder / 'intraday-before-sample-20261215-101010.sqlite3')
        result = space.maintain(self.db, self.root)
        self.assertEqual((result['plain'], result['compressed'], result['skipped']), (10, 2, 0))
        self.assertEqual(sum(not item['compressed'] for item in result['backups']), 10)
        self.assertGreater(result['saved'], 0)
        for path in [*files[:2], prefs[0]]:
            self.assertFalse(path.exists())
            restored = gzip.decompress(Path(str(path) + '.gz').read_bytes())
            self.assertEqual(restored, self.original)
        for path in [*files[2:], prefs[1], self.db]:
            self.assertEqual(path.read_bytes(), self.original)
        self.assertEqual(space.maintain(self.db, self.root)['saved'], 0)

    def test_delete_removes_only_selected_verified_backup_and_rejects_stale_id(self):
        first = self.backup(1)
        second = self.backup(2)
        report = space.measure(self.db, self.root)
        selected = next(item for item in report['backups'] if item['label'].endswith(f'-{1:032x}'))
        self.assertEqual(space.delete_backups(self.db, self.root, [selected['id']]), {'deleted': 1, 'files': 1})
        self.assertFalse(first.exists())
        self.assertTrue(second.exists())
        with self.assertRaises(FileNotFoundError):
            space.delete_backups(self.db, self.root, [selected['id']])
        self.assertTrue(second.exists())

    def test_batch_delete_removes_all_selected_groups_and_validates_before_unlinking(self):
        first = self.backup(1)
        second = self.backup(2)
        prefs = self.backup(1, self.folder / ('personal-preferences-' + first.name))
        report = space.measure(self.db, self.root)
        selected = [item['id'] for item in report['backups']]
        self.assertEqual(len(selected), 2)
        with self.assertRaises(FileNotFoundError):
            space.delete_backups(self.db, self.root, [selected[0], 'f' * 24])
        self.assertTrue(first.exists())
        self.assertTrue(prefs.exists())
        self.assertTrue(second.exists())
        self.assertEqual(space.delete_backups(self.db, self.root, selected), {'deleted': 2, 'files': 3})
        self.assertFalse(first.exists())
        self.assertFalse(prefs.exists())
        self.assertFalse(second.exists())

    def test_batch_delete_rejects_duplicate_or_oversized_selection(self):
        backup = self.backup(1)
        backup_id = space.measure(self.db, self.root)['backups'][0]['id']
        for ids in ([backup_id, backup_id], ['a' * 24] * 501, [[], 'a' * 24]):
            with self.assertRaises(ValueError):
                space.delete_backups(self.db, self.root, ids)
        self.assertTrue(backup.exists())

    def test_delete_preserves_backup_when_any_group_member_changed(self):
        first = self.backup(1)
        report = space.measure(self.db, self.root)
        backup_id = report['backups'][0]['id']
        first.write_bytes(b'changed')
        with self.assertRaises(OSError):
            space.delete_backups(self.db, self.root, [backup_id])
        self.assertTrue(first.exists())

    def test_history_cache_does_not_recreate_archived_before_images(self):
        before = self.data / 'history-cache/2025-01-01_2026-01-01/before'
        original = self.backup(0, before / 'archive.sqlite3')
        native = self.backup(1, self.folder / 'before-native-2026.12.07.2-d16c18411f/intraday.sqlite3')
        for i in range(2, 12):
            self.backup(i)
        space.maintain(self.db, self.root)
        cache_history.snapshot(self.db, before)
        for path in (native, original):
            self.assertFalse(path.exists())
            self.assertEqual(gzip.decompress(Path(str(path) + '.gz').read_bytes()), self.original)

    def test_unmanaged_base_and_symlinks_cannot_redirect_rotation(self):
        (self.base / 'managed-project.txt').write_text('other')
        (self.data / 'backups').symlink_to(self.folder, target_is_directory=True)
        files = [self.backup(i) for i in range(12)]
        info = space.maintain(self.db, self.root)
        self.assertEqual(info['sizes']['snapshots'], 0)
        self.assertTrue(all(path.exists() for path in files))

    def test_unsafe_snapshots_never_replace_an_existing_file(self):
        files = [self.backup(i) for i in range(14)]
        collision = Path(str(files[0]) + '.gz')
        collision.write_bytes(b'different')
        Path(str(files[1]) + '-wal').write_bytes(b'pending')
        os.link(files[2], self.data / 'other')
        files[3].write_bytes(b'incomplete')
        os.utime(files[3], (1, 1))
        unknown = self.backup(0, self.folder / 'unrelated.sqlite3')
        link = self.folder / ('before-2026.12.15-' + 'f'*32 + '.sqlite3')
        link.symlink_to(self.db)
        result = space.maintain(self.db, self.root)
        self.assertGreaterEqual(result['skipped'], 4)
        self.assertEqual(collision.read_bytes(), b'different')
        self.assertTrue(link.is_symlink())
        self.assertTrue(all(path.is_file() for path in [unknown, *files]))
        self.assertEqual(self.db.read_bytes(), self.original)

    def test_failed_verification_or_interrupted_write_preserves_raw_backup(self):
        files = [self.backup(i) for i in range(11)]
        for failure in (patch('storage_space.gzip.open', side_effect=gzip.BadGzipFile()),
                        patch('storage_space.os.fsync', side_effect=OSError('no space'))):
            with failure:
                result = space.maintain(self.db, self.root)
            self.assertEqual((result['skipped'], result['saved']), (1, 0))
            self.assertEqual(files[0].read_bytes(), self.original)
            self.assertEqual(set(self.folder.iterdir()), set(files))

    def test_windows_installer_pairs_and_manual_archive_sort_by_file_time(self):
        (self.base / 'managed-project.txt').write_text('')
        (self.base / 'installer-owner.json').write_text(json.dumps({'product': 'x107108/lianban-archive-desktop'}))
        directory = self.base / 'backups'
        prefix = '20261215T121212Z-' + 'f'*32 + '.sqlite3'
        files = [self.backup(0, directory / (name + prefix)) for name in ('archive-', 'personal-preferences-')]
        for i in range(1, 11):
            self.backup(i, self.data / 'backups' / f'archive-20261201T010000Z-{i:08x}.sqlite3')
        result = space.maintain(self.db, self.root)
        self.assertEqual((result['plain'], result['compressed']), (10, 1))
        self.assertTrue(all(not f.exists() for f in files))

    def test_installed_build_counts_workspace_only_with_a_matching_local_receipt(self):
        with patch.object(Path, 'home', return_value=self.base):
            project = self.base / 'workspace'
            (project / '.runtime').mkdir(parents=True)
            (project / '.build').mkdir()
            (project / '.build/app').write_bytes(b'build')
            bundle = 'eb2f7b1b2aa10001'
            (self.root / 'BUNDLE.json').write_text(json.dumps({'id': bundle}))
            (project / '.runtime/native-app-build.json').write_text(json.dumps({'bundle_id': bundle}))
            space.record_local_build(project, bundle)
            self.assertEqual(space.measure(self.db, self.root)['sizes']['builds'], 5)
            (self.root / 'BUNDLE.json').write_text(json.dumps({'id': 'eb2f7b1b2aa10002'}))
            self.assertEqual(space.measure(self.db, self.root)['sizes']['builds'], 0)

    def test_background_start_refresh_and_stop_do_not_leave_a_writer(self):
        files = [self.backup(i) for i in range(11)]
        worker = space.StorageManager(self.db, self.root)
        self.addCleanup(worker.stop)
        worker.start()
        self.assertTrue(worker.idle.wait(5))
        self.assertFalse(files[0].exists())
        self.assertEqual(worker.status()['plain'], 10)
        self.backup(11)
        worker.refresh()
        self.assertTrue(worker.idle.wait(5))
        self.assertEqual(worker.status()['compressed'], 2)
        self.assertFalse(files[1].exists())
        worker.stop()
        self.assertFalse(worker.is_alive())

    def test_cancel_during_stream_preserves_source_and_leaves_no_part_file(self):
        files = [self.backup(i) for i in range(11)]
        cancel = Event()
        with self.assertRaises(InterruptedError):
            space.maintain(self.db, self.root, cancelled=cancel.is_set, progress=lambda _: cancel.set())
        self.assertEqual(set(self.folder.iterdir()), set(files))

    def test_partial_pair_publish_rolls_back_only_the_new_link_and_allows_retry(self):
        files = [self.backup(i) for i in range(11)]
        prefs = self.backup(0, self.folder / ('personal-preferences-' + files[0].name))
        link = os.link
        def fail_second(src, dest):
            if list(self.folder.glob('*.gz')):
                raise OSError('interrupted')
            link(src, dest)
        with patch('storage_space.os.link', side_effect=fail_second):
            result = space.maintain(self.db, self.root)
        self.assertEqual(result['skipped'], 1)
        self.assertEqual(set(self.folder.iterdir()), {*files, prefs})
        self.assertEqual(space.maintain(self.db, self.root)['compressed'], 1)

    def test_nested_selected_data_is_not_also_counted_as_build_output(self):
        directory = self.root / '.build/local-data'
        archive = self.backup(0, directory / 'archive.sqlite3')
        (directory / 'raw').mkdir()
        (directory / 'raw/quote').write_bytes(b'quote')
        (directory.parent / 'package').write_bytes(b'pkg')
        result = space.measure(archive, self.root)
        self.assertEqual(result['sizes']['builds'], 3)
        self.assertEqual(result['total'], len(self.original) + 8)
