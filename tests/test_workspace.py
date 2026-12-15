"""Test data belongs to the creating test, including when setUp fails."""
from contextlib import redirect_stderr
from io import StringIO
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from tools.testing import temporary_workspace


class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.enterContext(patch.object(tempfile, 'tempdir', str(self.root)))
        self.enterContext(patch.dict(os.environ, LIANBAN_KEEP_TEST_DATA='0'))

    def test_only_new_fixtures_disappear_on_success_failure_and_setup_error(self):
        existing = self.root / 'archive.sqlite3'
        existing.write_bytes(b'untouched')

        class Fixture(unittest.TestCase):
            def setUp(self):
                self.folder = temporary_workspace(self)
                (self.folder / 'backups').mkdir()
                (self.folder / 'backups' / 'archive.sqlite3').write_bytes(b'synthetic')
                if self.phase == 'setup':
                    raise ValueError('setup failed')

            def runTest(self):
                if self.phase == 'failure':
                    self.fail('test failed')

        for phase in ('success', 'failure', 'setup'):
            with self.subTest(phase=phase):
                case = Fixture()
                case.phase = phase
                result = case.run()
                self.assertEqual((len(result.failures), len(result.errors)),
                                 (int(phase == 'failure'), int(phase == 'setup')))
                self.assertEqual(case.folder.parent, self.root)
                self.assertEqual(list(self.root.iterdir()), [existing])
                self.assertEqual(existing.read_bytes(), b'untouched')

    def test_overlapping_tests_cannot_clean_up_each_others_files(self):
        first, second = unittest.TestCase(), unittest.TestCase()
        a, b = temporary_workspace(first), temporary_workspace(second)
        self.assertNotEqual(a, b)
        first.doCleanups()
        self.assertFalse(a.exists())
        self.assertTrue(b.is_dir())
        second.doCleanups()
        self.assertFalse(b.exists())

    def test_explicit_debug_mode_keeps_and_reports_the_new_directory(self):
        case = unittest.TestCase()
        output = StringIO()
        with patch.dict(os.environ, LIANBAN_KEEP_TEST_DATA='1'), redirect_stderr(output):
            folder = temporary_workspace(case)
            case.doCleanups()
        self.assertEqual(folder.parent, self.root)
        self.assertTrue(folder.is_dir())
        self.assertIn(str(folder), output.getvalue())
