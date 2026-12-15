"""Isolated scratch space for file-backed unittest fixtures."""
import os
from pathlib import Path
import sys
import tempfile
import unittest


def temporary_workspace(case: unittest.TestCase) -> Path:
    """Allocate a fresh directory. Never scan or reuse existing test data."""
    if os.environ.get('LIANBAN_KEEP_TEST_DATA') == '1':
        folder = Path(tempfile.mkdtemp(prefix='lianban-test-')).resolve()
        print(f'保留测试数据 {case.id()}  {folder}', file=sys.stderr)
        return folder

    directory = tempfile.TemporaryDirectory(prefix='lianban-test-')
    # Registered first so later cleanups close servers and databases before it runs.
    case.addCleanup(directory.cleanup)
    return Path(directory.name).resolve()
