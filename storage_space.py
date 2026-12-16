"""Local disk accounting and verified, non-expiring SQLite backup rotation."""
from __future__ import annotations

from collections import defaultdict
from contextlib import ExitStack, closing
import gzip
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import tempfile
from threading import Event, Lock, Thread
from time import time
import zlib


KEEP = 10
CACHE_DIRS = ('raw', 'intraday_raw', 'free_float_financial', 'concept_tags', 'control_owners',
              'shareholders', 'suspension_history_raw', 'history-cache')
DATABASES = ('archive.sqlite3', 'intraday.sqlite3', 'personal-preferences.sqlite3', 'archive.seals.sqlite3')
QUERY_CACHE = 'archive.sqlite3.queries.sqlite3'
SIDECARS = ('-wal', '-shm', '-journal')
VERSION = r'20\d\d\.\d\d\.\d\d(?:\.\d+)?'
NATIVE = re.compile(rf'before-native-(?:{VERSION}-[\da-f]{{10}}|app-[\da-f]{{32}})')
HISTORY = re.compile(r'\d{4}-\d\d-\d\d_\d{4}-\d\d-\d\d')
BACKUP_NAMES = (
    re.compile(rf'(?:personal-preferences-)?(before-{VERSION}-[\da-f]{{32}})'),
    re.compile(r'(before-personal-import-[\da-f]{32})(?:-preferences)?'),
    re.compile(r'(?:archive|personal-preferences)-(\d{8}T\d{6}Z-(?:[\da-f]{8}|[\da-f]{32}))'),
    re.compile(r'(intraday-before-[a-z0-9-]+-\d{8}-\d{6}(?:-\d{6})?)'),
)


def _receipt():
    return Path.home() / 'Library/Caches/LianbanArchive/local-build.json'


def record_local_build(project, bundle):
    # A local receipt, never a source path inside a distributable app.
    path = _receipt()
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode='w', dir=path.parent, delete=False) as file:
        json.dump({'root': str(project), 'id': bundle}, file)
    Path(file.name).replace(path)


def _local_build(root):
    try:
        receipt = json.loads(_receipt().read_text(encoding='utf-8'))
        bundle = json.loads((root / 'BUNDLE.json').read_bytes())['id']
        project = Path(receipt['root'])
        if project.is_absolute() and project.resolve() == project and receipt['id'] == bundle:
            report = json.loads((project / '.runtime/native-app-build.json').read_bytes())
            if report['bundle_id'] == bundle:
                return project
    except (OSError, ValueError, TypeError, KeyError):
        pass
    return None


def _installation(root):
    if root.name != 'lianban-archive-desktop' or root.parent.parent.name != 'versions':
        return None
    base = root.parents[2]
    try:
        marker = base / 'managed-project.txt'
        if marker.is_file() and marker.read_text(encoding='utf-8').strip() == 'lianban-archive-desktop-macos':
            return base
        owner = json.loads((base / 'installer-owner.json').read_text(encoding='utf-8-sig'))
        if isinstance(owner, dict) and owner.get('product') in ('x107108/lianban-archive-desktop', 'woyah/lianban-archive-desktop'):
            return base
    except (OSError, ValueError):
        pass
    return None


def _group(relative, name):
    """Keep all databases from one upgrade/import together, even across a restart."""
    if not name.endswith('.sqlite3'):
        return None
    if not relative.parts:
        for pattern in BACKUP_NAMES:
            match = pattern.fullmatch(name[:-8])
            if match:
                return match[1]
    elif name in (*DATABASES, QUERY_CACHE):
        if len(relative.parts) == 1 and NATIVE.fullmatch(relative.name):
            return relative.name
        if len(relative.parts) == 2 and relative.name == 'before' and HISTORY.fullmatch(relative.parent.name):
            return relative.parent.name
    return None


def _inventory(archive, root, cancelled):
    data = archive.parent
    base = _installation(root)
    sizes = dict(database=0, snapshots=0, cache=0, builds=0)
    seen = set()
    groups = defaultdict(dict)
    unreadable = 0

    def visit(path, category, start=None):
        nonlocal unreadable
        if cancelled():
            raise InterruptedError
        if path == data:
            return  # A selected data folder nested in a build or backup tree is counted separately.
        try:
            info = path.lstat()
            if stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                return
            if stat.S_ISDIR(info.st_mode):
                if start and start.name == 'history-cache' and path.name == 'before' and HISTORY.fullmatch(path.parent.name):
                    category = 'snapshots'
                with os.scandir(path) as entries:
                    for entry in entries:
                        visit(path / entry.name, category, start)
                return
            if not stat.S_ISREG(info.st_mode):
                return
            if info.st_nlink > 1:
                identity = (info.st_dev, info.st_ino)
                if identity in seen:
                    return
                seen.add(identity)
            sizes[category] += info.st_size
            if category == 'snapshots' and path.parent != data:
                name = path.name.removesuffix('.gz')
                group = _group(path.parent.relative_to(start), name)
                if group:
                    groups[start, group][path] = info
        except FileNotFoundError:
            pass  # Optional files and short-lived SQLite sidecars.
        except InterruptedError:
            raise
        except OSError:
            unreadable += 1

    for database in (archive, *(data / name for name in DATABASES[1:]), data / QUERY_CACHE):
        for suffix in ('', *SIDECARS):
            visit(database.with_name(database.name + suffix), 'cache' if database.name == QUERY_CACHE else 'database')
    for folder in dict.fromkeys((data, root, base)):
        if folder:
            for name in ('snapshots', 'backups'):
                visit(folder / name, 'snapshots', folder / name)
    for name in CACHE_DIRS:
        visit(data / name, 'cache', data / name)
    visit(data / 'auction-one-price-coverage.json', 'cache')
    project = _local_build(root) if base else None
    for folder in dict.fromkeys((root, base, project)):
        if folder:
            visit(folder / '.build', 'builds')
            visit(folder / 'dist', 'builds')
    if base:
        visit(base / 'downloads', 'builds')
        visit(base / '旧版本归档.noindex', 'builds')

    entries = []
    for (start, label), members in groups.items():
        files = sorted(members, key=str)
        plain_members = [info for path, info in members.items() if path.suffix == '.sqlite3']
        newest = max(info.st_mtime_ns for info in (plain_members or list(members.values())))
        identity = hashlib.sha256('\0'.join(
            f'{path}:{info.st_dev}:{info.st_ino}:{info.st_size}:{info.st_mtime_ns}'
            for path in files for info in (members[path],)
        ).encode()).hexdigest()[:24]
        entries.append({'id': identity, 'label': label, 'files': members, 'file_count': len(files),
                        'bytes': sum(x.st_size for x in members.values()), 'modified': newest,
                        'compressed': not any(path.suffix == '.sqlite3' for path in files)})
    entries.sort(key=lambda item: (item['modified'], item['label']), reverse=True)
    plain = [entry for entry in entries if not entry['compressed']]
    backups = [{key: value for key, value in entry.items() if key not in ('files',)} |
               {'modified': entry['modified'] // 1_000_000_000} for entry in entries]
    return dict(sizes=sizes, total=sum(sizes.values()), plain=len(plain), compressed=len(entries)-len(plain),
                backups=backups, _backup_entries=entries, keep=KEEP, unreadable=unreadable, saved=0, skipped=0), [
                    {path: info for path, info in entry['files'].items()} for entry in plain[KEEP:]
                ]


def measure(archive, root):
    report, _ = _inventory(archive, root, lambda: False)
    report.pop('_backup_entries', None)
    return report


def _unchanged(path, expected):
    current = path.lstat()
    if (not stat.S_ISREG(current.st_mode) or current.st_nlink != 1 or path.resolve() != path
            or not os.path.samestat(current, expected) or current.st_size != expected.st_size
            or current.st_mtime_ns != expected.st_mtime_ns or current.st_ctime_ns != expected.st_ctime_ns
            or any(os.path.lexists(str(path) + suffix) for suffix in SIDECARS)):
        raise OSError('备份正在使用或内容已变更')


def _digest(stream, cancelled, output=None):
    digest = hashlib.sha256()
    while chunk := stream.read(1024 * 1024):
        if cancelled():
            raise InterruptedError
        digest.update(chunk)
        if output is not None:
            output.write(chunk)
    return digest.digest()


def _stage(path, info, cleanup, cancelled):
    _unchanged(path, info)
    if os.path.lexists(str(path) + '.gz'):
        raise FileExistsError
    # immutable avoids even the read-only sidecars sqlite normally creates in WAL mode.
    with closing(sqlite3.connect(path.as_uri() + '?mode=ro&immutable=1', uri=True)) as db:
        db.set_progress_handler(lambda: int(cancelled()), 10000)
        if db.execute('PRAGMA quick_check(1)').fetchone() != ('ok',):
            raise ValueError('备份不完整')
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix='.lianban-', suffix='.part', delete=False) as out:
        temp = Path(out.name)
        cleanup.callback(temp.unlink, missing_ok=True)
        with path.open('rb') as source, gzip.GzipFile(filename='', mode='wb', fileobj=out,
                                                       compresslevel=3, mtime=int(info.st_mtime)) as target:
            digest = _digest(source, cancelled, target)
        out.flush()
        os.fsync(out.fileno())
    if temp.stat().st_size >= info.st_size:
        raise ValueError('压缩后未节省空间')
    with gzip.open(temp, 'rb') as restored:
        if _digest(restored, cancelled) != digest:
            raise ValueError('解压校验失败')
    os.utime(temp, ns=(info.st_atime_ns, info.st_mtime_ns))
    return temp


def _rollback_link(path, original, temp, published):
    try:
        _unchanged(path, original)
        if os.path.samestat(temp.stat(), published.lstat()):
            published.unlink()
    except OSError:
        pass  # Keep the verified copy if the original or either link has changed.


def _compress(group, cancelled):
    with ExitStack() as cleanup:
        staged = {p: _stage(p, info, cleanup, cancelled) for p, info in group.items() if p.suffix == '.sqlite3'}
        # link() publishes exclusively; never overwrite a competing or pre-existing archive.
        for path, temp in staged.items():
            _unchanged(path, group[path])
            published = path.with_suffix('.sqlite3.gz')
            os.link(temp, published)
            cleanup.callback(_rollback_link, path, group[path], temp, published)
        for directory in {p.parent for p in staged}:
            if os.name == 'posix':
                fd = os.open(directory, os.O_RDONLY)
                try:
                    os.fsync(fd)
                finally:
                    os.close(fd)
        saved = 0
        for path, temp in staged.items():
            _unchanged(path, group[path])
            if cancelled() or not os.path.samestat(temp.stat(), path.with_suffix('.sqlite3.gz').lstat()):
                raise InterruptedError
            saved += group[path].st_size - temp.stat().st_size
            path.unlink()
        return saved


def delete_backups(archive, root, backup_ids):
    """Delete explicitly selected, currently inventoried backup groups only."""
    if (not isinstance(backup_ids, list) or not backup_ids or len(backup_ids) > 500
            or any(not isinstance(item, str) or not re.fullmatch(r'[0-9a-f]{24}', item) for item in backup_ids)
            or len(set(backup_ids)) != len(backup_ids)):
        raise ValueError('备份选择无效，请刷新列表后重试。')
    report, _ = _inventory(archive, root, lambda: False)
    if report['unreadable']:
        raise OSError('备份列表统计不完整，请修复文件夹权限后重试。')
    inventory = report.pop('_backup_entries', [])
    by_id = {item['id']: item for item in inventory}
    selected = [by_id.get(backup_id) for backup_id in backup_ids]
    if any(item is None for item in selected):
        raise FileNotFoundError('部分备份已变化或不存在，请刷新列表后重试。')
    active = Path(archive).resolve()
    groups = []
    for entry in selected:
        paths = sorted(entry['files'], key=str)
        for path in paths:
            info = path.lstat()
            expected = entry['files'][path]
            if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or path.resolve() != path
                    or path == active or any(path.name.endswith(suffix) for suffix in SIDECARS)
                    or not os.path.samestat(info, expected) or info.st_size != expected.st_size
                    or info.st_mtime_ns != expected.st_mtime_ns or info.st_ctime_ns != expected.st_ctime_ns):
                raise OSError('备份文件不安全或已变化，未删除任何文件。')
        groups.append(paths)
    # All requested members are recognized and revalidated before removing the first one.
    deleted_groups = 0
    deleted_files = 0
    for paths in groups:
        for path in paths:
            path.unlink()
            deleted_files += 1
        deleted_groups += 1
    return {'deleted': deleted_groups, 'files': deleted_files}


def maintain(archive, root, *, cancelled=lambda: False, progress=None):
    result, older = _inventory(archive, root, cancelled)
    result.pop('_backup_entries', None)
    if result['unreadable']:
        return result  # Incomplete inventory: do not guess the ten newest groups.
    for group in reversed(older):
        if cancelled():
            raise InterruptedError
        if progress:
            progress(result)
        try:
            saved = _compress(group, cancelled)
        except (OSError, EOFError, ValueError, OverflowError, zlib.error, sqlite3.Error):
            if cancelled():
                raise InterruptedError
            result['skipped'] += 1
        else:
            result['sizes']['snapshots'] -= saved
            result['total'] -= saved
            result['saved'] += saved
            result['plain'] -= 1
            result['compressed'] += 1
    current, _ = _inventory(archive, root, cancelled)
    current.pop('_backup_entries', None)
    current['saved'] = result['saved']
    current['skipped'] = result['skipped']
    return current


class StorageManager(Thread):
    """A single cancellable worker per active local data folder."""

    def __init__(self, archive, root):
        super().__init__(name='storage-maintenance', daemon=True)
        self.archive, self.root = archive, root
        self.cancelled, self.pending, self.idle = Event(), Event(), Event()
        self.lock = Lock()
        self.operation_lock = Lock()
        self.report = {'status': 'scanning'}
        self.pending.set()

    def stop(self):
        self.cancelled.set()
        self.pending.set()
        self.join()

    def status(self):
        with self.lock:
            return self.report.copy()

    def delete_backups(self, backup_ids):
        with self.operation_lock:
            result = delete_backups(self.archive, self.root, backup_ids)
            self.refresh()
            return result

    def refresh(self):
        with self.lock:
            if self.idle.is_set():
                self.report = {**self.report, 'status': 'scanning'}
            self.idle.clear()
            self.pending.set()

    def run(self):
        saved = 0

        def progress(info):
            with self.lock:
                self.report = {**info, 'sizes': info['sizes'].copy(), 'status': 'compressing',
                               'saved': saved + info['saved']}

        while not self.cancelled.is_set():
            self.pending.wait(3600)
            if self.cancelled.is_set():
                break
            with self.lock:
                self.pending.clear()
                self.idle.clear()
                self.report = {**self.report, 'status': 'scanning'}
            try:
                with self.operation_lock:
                    info = maintain(self.archive, self.root, cancelled=self.cancelled.is_set, progress=progress)
                saved += info['saved']
                report = {**info, 'status': 'ready', 'saved': saved, 'updated': int(time())}
            except InterruptedError:
                if self.cancelled.is_set():
                    break
                report = {'status': 'error'}
            except (OSError, ValueError, RuntimeError):
                report = {'status': 'error'}
            with self.lock:
                if not self.pending.is_set():
                    self.report = report
                    self.idle.set()
