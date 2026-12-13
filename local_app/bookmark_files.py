"""Optional, current local text from the source work request of a bookmark.

Only a selected answer can contribute links. Discovery uses its history and
bounded local metadata, never a folder scan, network URL or client path.
"""
from __future__ import annotations

import hashlib
import math
import os
from pathlib import Path
import re
import stat
import xml.etree.ElementTree as ET
import zipfile
import zlib

from . import bookmark_html, bookmark_links, chat_attachments as reader
from .artifacts import workspace_write_name
from .executions import safe_run_id
from .file_preview import private_name
from .history import MAX_ARTIFACTS, entry_id
from .result_file_access import _fingerprint, _lexical, _local
from .windows_paths import workspace_path
from .workspace_recovery import requires_trust


MAX_CHARS = 4000
_RESULT_TYPES = {'.htm', '.html'}
PREVIEW_CHARS = 480
# PDF and image attachments in chat use binary transmission. Never use that
# fallback for a text reference, or launch an application to convert a file.
_TYPES = reader.OFFICE_TYPES | {'.txt', '.md', '.markdown', '.csv', '.tsv', '.json', '.log'}
_UNAVAILABLE = '선택한 파일의 현재 내용을 읽지 못했어요. 원래 업무에서 파일과 폴더 권한을 확인하거나 파일을 제외해 주세요.'


def _root(item):
    if (item.get('kind', 'work') != 'work' or item.get('runtimeProfile', 'work') != 'work'
            or item.get('trusted') is not True or requires_trust(item)):
        raise ValueError(_UNAVAILABLE)
    return _lexical(item['workspace'])


def _current(app, sid, root):
    with app.lock:
        return _root(app._session_entry_locked(sid)) == root


def _reserved(part):
    if hasattr(os.path, 'isreserved'):
        return os.path.isreserved(part)
    return part.endswith((' ', '.')) or Path(part).is_reserved()  # Python 3.11 and 3.12


def _source(app, sid, run_id, snapshot, entry=None):
    if not safe_run_id(run_id):
        raise ValueError(_UNAVAILABLE)
    with app.lock:
        item = app._session_entry_locked(sid)
        root = _root(item)
        cold = item.get('_historyUnloaded')
        pending = item.get('observedChanges', [])[-MAX_ARTIFACTS:]
        if not cold:
            # A concurrently opened work session supersedes its disk snapshot.
            messages = item['messages'][-150:]
            offset = len(item['messages']) - len(messages)
            body = {'messages': messages, 'artifacts': item.get('artifacts', [])[-MAX_ARTIFACTS:]}
    if cold:
        offset = 0
        body = snapshot if snapshot is not None else app.history.read_body(
            {'id': sid, 'kind': 'work', 'runtimeProfile': 'work'})
        if (body['id'] != sid or body['workspace'] != str(root) or requires_trust(body)
                or not _current(app, sid, root)):
            raise ValueError(_UNAVAILABLE)
    rows = []
    for index, row in enumerate(body['messages'], offset):
        if row.get('runId') == run_id:
            # Use the same stable ID as message_library._body for a legacy
            # message that has not yet been saved with an explicit entryId.
            if entry and row.get('role') == 'assistant':
                row = dict(row, entryId=entry_id(sid, index, row))
            rows.append(row)
    if not rows or any(row.get('workspaceDetached') for row in rows):
        raise ValueError(_UNAVAILABLE)
    questions = [row for row in rows if row.get('role') == 'user']
    if len(questions) > 1:
        raise ValueError(_UNAVAILABLE)
    answers = [row for row in rows if entry and row.get('entryId') == entry and row.get('role') == 'assistant']
    if entry and len(answers) != 1:
        raise ValueError(_UNAVAILABLE)
    answer = answers[0] if answers else None
    # Pending observations never grant access. They can veto an older result
    # if a different request has since changed it, or a conflict is known.
    blockers = [dict(row, observedAt=row.get('createdAt')) for row in pending
                if row.get('conflict') or row.get('change') == 'deleted' or row.get('runId') != run_id]
    return root, questions[0] if questions else None, body['artifacts'] + blockers, answer


def _observed_at(row):
    value = row.get('observedAt')
    return value if type(value) in (int, float) and 0 < value < math.inf else None


def _latest_artifacts(artifacts):
    # Manual confirmations can append an older observation after a newer
    # write. Group before filtering by run, so neither old rows nor answer
    # links can reclaim a path that was overwritten, deleted or contested.
    grouped = {}
    for row in artifacts:
        if isinstance(row.get('path'), str):
            grouped.setdefault(Path(row['path']), []).append(row)
    latest = {}
    for path, rows in grouped.items():
        if len(rows) == 1:
            latest[path] = rows[0]
            continue
        stamps = [_observed_at(row) for row in rows]
        latest[path] = None
        if None not in stamps:
            newest = max(stamps)
            if stamps.count(newest) == 1:
                latest[path] = rows[stamps.index(newest)]
    return latest


def _result_metadata(path):
    try:
        workspace_path(_local(path))
        info = path.stat()
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or path.resolve(strict=True) != path:
            return None
        return info
    except (OSError, ValueError, RuntimeError, OverflowError):
        return None


def _link_matches(info, answer, question):
    # A Markdown URL alone does not prove that the model produced this file.
    # Only preselect newly created local reports close to this answer's time.
    end, start = answer.get('createdAt'), (question or {}).get('createdAt')
    if not isinstance(end, (int, float)) or end <= 0:
        return False
    since = start if isinstance(start, (int, float)) and 0 < start <= end else end - 300
    born = getattr(info, 'st_birthtime', info.st_ctime)
    return since - 2 <= born <= end + 2 and since - 2 <= info.st_mtime <= end + 2


def _files(app, sid, run_id, root, question, artifacts, answer=None, *, only=None):
    found, seen = {}, set()
    state = app.state.absolute()
    copies = app.attachment_store.root.absolute() / sid
    approved = answer and app.workspace_preferences.approved(root)
    links = bookmark_links.linked_results(answer.get('text', ''), root) if approved else []

    def add(value, kind, name=None, *, linked=False, artifact=None):
        try:
            path = _lexical(value)
        except ValueError:
            return
        if only is not None and path != only:
            return
        if (path in seen or (path.suffix.lower() not in _TYPES and not (kind == "result" and path.suffix.lower() in _RESULT_TYPES))
                or any(private_name(part) for part in path.parts)
                or re.search(r'[\x7f\u202a-\u202e\u2066-\u2069]', path.name)
                or os.name == 'nt' and any(_reserved(part) for part in path.parts[1:])):
            return
        if kind == 'result':
            relative = workspace_write_name(root, value)
            if not relative or not isinstance(name, str) or Path(name) != Path(relative):
                return
        if path.is_relative_to(state):
            # Managed demo workspaces live under state. Other private state
            # files are never inputs, except for this request's own uploads.
            managed = app.managed_workspace_root
            if kind == 'input' and path.is_relative_to(copies):
                parts = path.relative_to(copies).parts
                if len(parts) != 2 or not re.fullmatch('[0-9a-f]{32}', parts[0]):
                    return
            elif not (managed and root.is_relative_to(managed) and path.is_relative_to(root)):
                return
        auto = False
        if linked:
            info = _result_metadata(path)
            if info is None:
                return
            auto = _link_matches(info, answer, question)
        elif (approved and artifact and (not links or path in links)
              and type(artifact.get('size')) is int and _observed_at(artifact)):
            # When the answer links specific reports, keep incidental outputs
            # from the same request available for manual selection only.
            # Legacy reports and subsequently edited files are still available
            # for manual selection of their current contents.
            info = _result_metadata(path)
            auto = (info is not None and info.st_size == artifact['size']
                    and info.st_mtime <= artifact['observedAt'])
        key = hashlib.sha256('\0'.join((sid, run_id, str(root), kind, str(path))).encode()).hexdigest()[:32]
        found[key] = dict(name=path.name, kind=kind, path=str(path), runId=run_id, id=sid, workspace=str(root))
        if answer:
            found[key].update(origin='link' if linked else 'artifact' if kind == 'result' else 'input',
                              entryId=answer['entryId'], auto=auto)
            if auto:
                found[key]['fingerprint'] = _fingerprint(info)
        seen.add(path)

    if question and question.get('source') != 'claude' and isinstance(question.get('files'), list):
        for path in question['files'][:reader.MAX_FILES]:
            add(path, 'input')
    latest = _latest_artifacts(artifacts)
    for row in latest.values():
        if (row and row.get('runId') == run_id and row.get('attribution') in ('tool', 'confirmed')
                and row.get('change') in ('created', 'modified') and not row.get('conflict')):
            add(row.get('path'), 'result', row.get('name'), artifact=row)
    for path in links:
        if path not in latest:
            add(str(path), 'result', str(path.relative_to(root)), linked=True)
    return found


def candidates(app, sid, run_id, question, snapshot=None, entry=None):
    """Return server-only descriptors. Expose only the opaque key, name and kind."""
    try:
        root, original, artifacts, answer = _source(app, sid, run_id, snapshot, entry)
        if not question or not original or any(question.get(key) != original.get(key)
                                              for key in ('role', 'runId', 'text', 'files')):
            original = None
        return _files(app, sid, run_id, root, original, artifacts, answer)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
        return {}


def excerpt(app, sid, candidate, snapshot=None):
    """Recheck provenance, folder approval and file identity around local extraction."""
    try:
        run_id = candidate['runId']
        root, question, artifacts, answer = _source(app, sid, run_id, snapshot, candidate.get('entryId'))
        if candidate not in _files(app, sid, run_id, root, question, artifacts, answer,
                                   only=Path(candidate['path'])).values():
            raise ValueError(_UNAVAILABLE)
        workspace_path(_local(root))
        if not app.workspace_preferences.approved(root):
            raise ValueError(_UNAVAILABLE)
        path = workspace_path(_local(Path(candidate['path'])))
        if path.resolve(strict=True) != path:
            raise ValueError(_UNAVAILABLE)
        copied = path.is_relative_to(app.attachment_store.root.absolute())
        if copied:
            app.attachment_store.owned_paths(sid, [str(path)])
        extension = path.suffix.lower()
        html = extension in _RESULT_TYPES
        stream, before = reader._open_checked(path, bookmark_html.MAX_BYTES if html else reader.validate_chat_file(path.name, 0))
        with stream:
            if before.st_nlink != 1 or candidate.get('auto') and candidate.get('fingerprint') != _fingerprint(before):
                raise ValueError(_UNAVAILABLE)
            if html:
                text, partial = bookmark_html.extract(stream, limit=reader.MAX_FILE_CHARS)
            else:
                text, partial, _ = (reader._office(stream, extension) if extension in reader.OFFICE_TYPES
                                    else reader._text(stream))
            reader._unchanged(path, stream, before)
        if copied:
            app.attachment_store.owned_paths(sid, [str(path)])
        if not text[:MAX_CHARS].strip() or not _current(app, sid, root) or not app.workspace_preferences.approved(root):
            raise ValueError(_UNAVAILABLE)
        if candidate.get('origin') in ('link', 'artifact'):
            # This stays server-side until explicitly added. The preview
            # contains only the beginning and a digest of the extracted text.
            return {'name': path.name, 'text': text, 'truncated': partial, 'deferred': True,
                    'digest': hashlib.sha256(text.encode('utf-8')).hexdigest()}
        return {'name': path.name, 'text': text[:MAX_CHARS], 'truncated': partial or len(text) > MAX_CHARS}
    except (OSError, ValueError, TypeError, LookupError, RuntimeError, EOFError, OverflowError,
            zipfile.BadZipFile, ET.ParseError, zlib.error):
        raise ValueError(_UNAVAILABLE) from None
