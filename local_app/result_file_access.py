"""Exact-file access for one work session, separate from file-write attribution.

Only metadata is kept. Successful native writes can record access directly;
other result links require an expiring, file-bound confirmation first.
"""
from __future__ import annotations

from collections import OrderedDict
import ctypes
import json
import os
from pathlib import Path
import re
import secrets
import stat
import threading
import time
import uuid

from .artifacts import DOCUMENT_TYPES
from .file_preview import ARCHIVE_TYPES, CODE_LANGUAGES, private_name
from .windows_paths import redirects_path, workspace_path

MAX_GRANTS = 100
MAX_PENDING = 100
MAX_BYTES = 1024 * 1024
CONFIRM_SECONDS = 120
SUFFIXES = frozenset(DOCUMENT_TYPES) | frozenset(ARCHIVE_TYPES) | frozenset(CODE_LANGUAGES)
SECRET_DIRECTORIES = frozenset({'.ssh', '.aws', '.gnupg', '.git'})
_RUN = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}\Z')


def _sid(value):
    if not isinstance(value, str) or len(value) != 36:
        raise ValueError('파일을 선택한 업무를 다시 확인해 주세요.')
    try:
        if str(uuid.UUID(value)) != value:
            raise ValueError()
    except (ValueError, AttributeError):
        raise ValueError('파일을 선택한 업무를 다시 확인해 주세요.') from None
    return value


def _run(value):
    if not isinstance(value, str) or not _RUN.fullmatch(value):
        raise ValueError('결과 파일의 요청 기록을 확인해 주세요.')
    return value


def _lexical(value):
    if not isinstance(value, (str, Path)):
        raise ValueError('파일의 전체 경로를 확인해 주세요.')
    raw = str(value)
    if (not raw or len(raw) > 4096 or any(ord(char) < 32 for char in raw)
            or raw.replace('\\', '/').startswith('//')):
        raise ValueError('연결 경로나 네트워크 위치는 결과 파일로 열 수 없습니다.')
    path = Path(raw)
    if not path.is_absolute() or '..' in path.parts:
        raise ValueError('파일의 전체 경로를 확인해 주세요.')
    # Block Windows alternate streams as well as malformed URI/device paths.
    if any(':' in part for part in path.parts[1:]) or (os.name != 'nt' and ':' in raw):
        raise ValueError('파일의 전체 경로를 확인해 주세요.')
    return path


def _local(path):
    if os.name == 'nt':
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        lookup = kernel.GetDriveTypeW
        lookup.argtypes = [ctypes.c_wchar_p]
        lookup.restype = ctypes.c_uint
        if lookup(path.anchor) in {0, 1, 4}:
            raise ValueError('네트워크 위치는 결과 파일로 열 수 없습니다.')
    return path


def _directory(value, *, exists=True):
    path = _local(_lexical(value))
    workspace_path(path)
    path = path.resolve(strict=exists)
    workspace_path(path)
    if exists and not path.is_dir():
        raise ValueError('업무 폴더의 실제 위치를 확인해 주세요.')
    return path


def _fingerprint(info):
    return [info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns]


def _valid_fingerprint(value):
    return (isinstance(value, list) and len(value) == 4
            and all(type(number) is int and 0 <= number < 2 ** 128 for number in value))


class ResultFileAccessStore:
    def __init__(self, root):
        self.root = _directory(root, exists=False)
        self.state = self.root.parent
        self.lock = threading.RLock()
        self.pending = OrderedDict()

    def _capture(self, value):
        path = _local(_lexical(value))
        if (path.suffix.lower() not in SUFFIXES or private_name(path.name)
                or any(part.casefold() in SECRET_DIRECTORIES for part in path.parts)
                or path.is_relative_to(self.state)):
            raise ValueError('이 파일은 결과 파일로 열 수 없습니다.')
        workspace_path(path)
        path = path.resolve(strict=True)
        workspace_path(path)
        if path.is_relative_to(self.state):
            raise ValueError('앱의 내부 자료는 결과 파일로 열 수 없습니다.')
        info = path.lstat()
        if redirects_path(info) or not stat.S_ISREG(info.st_mode):
            raise ValueError('결과 파일 하나를 선택해 주세요.')
        fingerprint = _fingerprint(info)
        if not _valid_fingerprint(fingerprint):
            raise ValueError('파일 상태를 확인하지 못했습니다.')
        return path, fingerprint

    def _storage(self, sid):
        workspace_path(self.root)
        target = self.root / (_sid(sid) + '.json')
        workspace_path(target)
        return target

    def _load(self, sid, workspace):
        target = self._storage(sid)
        try:
            info = target.lstat()
        except FileNotFoundError:
            return []
        if not stat.S_ISREG(info.st_mode) or redirects_path(info) or info.st_size > MAX_BYTES:
            raise ValueError('결과 파일의 허용 기록을 확인하지 못했습니다.')
        with target.open('rb') as stream:
            raw = stream.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            raise ValueError('결과 파일의 허용 기록을 확인하지 못했습니다.')
        try:
            data = json.loads(raw)
            if (not isinstance(data, dict) or set(data) != {'schema', 'workspace', 'files'}
                    or type(data['schema']) is not int or data['schema'] != 1
                    or not isinstance(data['files'], list) or len(data['files']) > MAX_GRANTS):
                raise ValueError()
            recorded_workspace = _lexical(data['workspace'])
            if recorded_workspace != workspace:
                return []
            seen = set()
            for row in data['files']:
                if (not isinstance(row, dict) or set(row) != {'path', 'runId', 'source', 'fingerprint'}
                        or row['source'] not in {'tool', 'selected'} or not _valid_fingerprint(row['fingerprint'])):
                    raise ValueError()
                path = _lexical(row['path'])
                key = os.path.normcase(str(path))
                if key in seen:
                    raise ValueError()
                seen.add(key)
                _run(row['runId'])
            return data['files']
        except (ValueError, TypeError, KeyError, UnicodeError, RecursionError):
            raise ValueError('결과 파일의 허용 기록을 확인하지 못했습니다.') from None

    def _save(self, sid, workspace, rows):
        target = self._storage(sid)
        self.root.mkdir(parents=True, exist_ok=True)
        workspace_path(self.root)
        raw = json.dumps({'schema': 1, 'workspace': str(workspace), 'files': rows[-MAX_GRANTS:]},
                         ensure_ascii=False, separators=(',', ':')).encode('utf-8')
        if len(raw) > MAX_BYTES:
            raise ValueError('결과 파일의 허용 기록이 너무 큽니다.')
        temporary = self.root / ('.result-' + secrets.token_hex(16) + '.tmp')
        try:
            with temporary.open('xb') as stream:
                stream.write(raw)
                stream.flush()
                os.fsync(stream.fileno())
            workspace_path(self.root)
            workspace_path(target)
            os.replace(temporary, target)
        finally:
            # Only this unique single file is eligible for cleanup; never a tree.
            try:
                workspace_path(temporary)
                temporary.unlink(missing_ok=True)
            except (OSError, ValueError):
                pass

    def _record(self, sid, workspace, path, fingerprint, run_id, source):
        rows = self._load(sid, workspace)
        rows = [row for row in rows if Path(row['path']) != path]
        rows.append({'path': str(path), 'runId': _run(run_id), 'source': source,
                     'fingerprint': fingerprint})
        self._save(sid, workspace, rows)

    def record(self, sid, workspace, path, run_id, *, source='tool'):
        try:
            _sid(sid)
            _run(run_id)
            if source not in {'tool', 'selected'}:
                return False
            workspace = _directory(workspace)
            path, fingerprint = self._capture(path)
            with self.lock:
                self._record(sid, workspace, path, fingerprint, run_id, source)
            return True
        except (OSError, ValueError, TypeError):
            return False

    def allows(self, sid, workspace, path):
        try:
            workspace = _directory(workspace)
            path, fingerprint = self._capture(path)
            with self.lock:
                return any(Path(row['path']) == path and row['fingerprint'] == fingerprint
                           for row in self._load(sid, workspace))
        except (OSError, ValueError, TypeError):
            return False

    def _expire(self):
        now = time.monotonic()
        for token, value in list(self.pending.items()):
            if value['expires'] <= now:
                self.pending.pop(token, None)

    def propose(self, sid, workspace, path, run_id):
        _sid(sid)
        _run(run_id)
        try:
            workspace = _directory(workspace)
            path, fingerprint = self._capture(path)
        except (OSError, ValueError, TypeError):
            raise ValueError('결과 파일의 실제 위치를 확인해 주세요.') from None
        with self.lock:
            self._expire()
            for token, row in self.pending.items():
                if (row['sid'] == sid and row['workspace'] == workspace and row['path'] == path
                        and row['fingerprint'] == fingerprint and row['runId'] == run_id):
                    return {'token': token, 'path': str(path), 'name': path.name}
            token = secrets.token_urlsafe(32)
            self.pending[token] = {'sid': sid, 'workspace': workspace, 'path': path,
                                   'fingerprint': fingerprint, 'runId': run_id,
                                   'expires': time.monotonic() + CONFIRM_SECONDS}
            while len(self.pending) > MAX_PENDING:
                self.pending.popitem(last=False)
            return {'token': token, 'path': str(path), 'name': path.name}

    def confirm(self, sid, workspace, token):
        _sid(sid)
        try:
            workspace = _directory(workspace)
        except (OSError, ValueError, TypeError):
            raise ValueError('결과 파일을 선택한 업무 폴더를 다시 확인해 주세요.') from None
        if not isinstance(token, str) or len(token) > 128:
            raise ValueError('결과 파일을 다시 선택해 주세요.')
        with self.lock:
            self._expire()
            row = self.pending.get(token)
            if row is None or row['sid'] != sid or row['workspace'] != workspace:
                raise ValueError('결과 파일을 선택한 업무에서 다시 확인해 주세요.')
            self.pending.pop(token)
            try:
                path, fingerprint = self._capture(row['path'])
                if fingerprint != row['fingerprint']:
                    raise ValueError()
                self._record(sid, workspace, path, fingerprint, row['runId'], 'selected')
            except (OSError, ValueError, TypeError):
                raise ValueError('파일이 변경되었거나 허용을 저장하지 못했습니다. 파일을 다시 선택해 주세요.') from None
            return path

    def discard(self, sid):
        _sid(sid)
        with self.lock:
            for token, row in list(self.pending.items()):
                if row['sid'] == sid:
                    self.pending.pop(token, None)
            self._storage(sid).unlink(missing_ok=True)
