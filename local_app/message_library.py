"""On-demand lookups in AX display history, and local answer references."""
from __future__ import annotations

import hashlib
import json
import re
import secrets
import threading
import time
import uuid

from .history import HistoryStore, entry_id, last_activity_at, read, safe


MAX_MARKS = 5000
PAGE_SIZE = 20
SCAN_LIMIT = 20
SCAN_SECONDS = .15


def _valid_pair(sid, entry):
    return (isinstance(sid, str) and str(uuid.UUID(sid)) == sid
            and isinstance(entry, str) and re.fullmatch('[0-9a-f]{32}', entry))


def _snippet(text, query):
    at = text.lower().find(query) if query else 0
    if at < 0:
        return None
    start = max(0, at - 42)
    end = start + 230
    return ('…' if start else '') + ' '.join(text[start:end].split()) + ('…' if end < len(text) else '')


def _body(app, sid):
    """Snapshot immutable display fields or read one *detached* cold body.

    A missing/invalid body must not make the whole history store read-only.
    Never call app.get, touch the user's workspace or open a CLI transcript.
    """
    with app.lock:
        item = app._session_entry_locked(sid)
        if item.get('_historyUnloaded'):
            meta = {'id': sid, 'kind': item.get('kind', 'work'),
                    'runtimeProfile': item.get('runtimeProfile', 'work')}
        else:
            rows = [message.copy() for message in item['messages'][-150:]]
            start = len(item['messages']) - len(rows)
            meta = None
    if meta is not None:
        return app.history.read_body(meta)['messages']
    for index, row in enumerate(rows, start):
        row['entryId'] = entry_id(sid, index, row)
        row['text'] = row['text'][:100000]
    return rows


class MessageLibrary:
    """One bounded search continuation, no background scan or response cache."""

    def __init__(self, state):
        self.path = state / 'answer-bookmarks.json'
        self._writer = threading.Lock()
        self._reader = threading.Lock()
        self._continuation = None
        self._marks = {}
        self.warning = None
        try:
            if safe(self.path).exists():
                value = read(self.path, 1024 * 1024)
                if (not isinstance(value, dict) or value.get('schemaVersion') != 1
                        or not isinstance(value.get('entries'), list) or len(value['entries']) > MAX_MARKS):
                    raise ValueError
                marks = {}
                for row in value['entries']:
                    if not isinstance(row, list) or len(row) != 3:
                        raise ValueError
                    sid, entry, at = row
                    if (not _valid_pair(sid, entry) or (sid, entry) in marks
                            or type(at) not in (float, int) or not 0 < at < 1e12):
                        raise ValueError
                    marks[sid, entry] = at
                self._marks = marks
        except (OSError, ValueError, TypeError, RecursionError):
            self.warning = '책갈피 정보를 읽지 못해 원본을 보존했습니다. 책갈피를 변경할 수 없어요.'

    def _save(self, marks):
        value = {'schemaVersion': 1, 'entries': [[sid, entry, at] for (sid, entry), at in marks.items()]}
        try:
            HistoryStore(self.path.parent)._write(self.path, json.dumps(value).encode('ascii'))
        except (OSError, ValueError) as exc:
            raise ValueError('책갈피 변경을 저장하지 못했습니다. 다시 시도해 주세요.') from exc
        # Publish only after the atomic replace. Rendering never waits for disk.
        self._marks = marks

    def delete_session(self, sid):
        with self._writer:
            if self.warning:
                raise ValueError(self.warning)
            if any(owner == sid for owner, _ in self._marks):
                self._save({key: at for key, at in self._marks.items() if key[0] != sid})

    def public_messages(self, sid, messages):
        marks = self._marks
        result = []
        for index, message in enumerate(messages):
            key = entry_id(sid, index, message)
            marked = (sid, key) in marks
            if (not marked and message.get('entryId') == key and '_syncContentHash' not in message
                    and '_handoffPromptDigest' not in message and '_nativeUuid' not in message):
                result.append(message)
                continue
            clean = {k: v for k, v in message.items() if k not in ('_syncContentHash', '_handoffPromptDigest', '_nativeUuid')}
            clean['entryId'] = key
            if marked:
                clean['bookmarked'] = True
            result.append(clean)
        return result

    def change(self, app, data):
        sid, entry, enabled = data.get('id'), data.get('entryId'), data.get('bookmarked')
        if (set(data) != {'id', 'entryId', 'bookmarked'} or not _valid_pair(sid, entry)
                or type(enabled) is not bool):
            raise ValueError('책갈피를 변경할 답변을 확인해 주세요.')
        if self.warning:
            raise ValueError(self.warning)
        with self._writer:
            # Removal must work even after the original answer aged out.
            if enabled:
                match = [m for m in _body(app, sid) if m['entryId'] == entry]
                if len(match) != 1 or match[0]['role'] != 'assistant' or not match[0]['text'].strip():
                    raise ValueError('원래 답변의 위치를 확인하지 못했습니다. 대화를 다시 확인해 주세요.')
            with app.lock:
                app._session_entry_locked(sid)
            key = (sid, entry)
            if enabled != (key in self._marks):
                marks = self._marks.copy()
                if enabled:
                    if len(marks) >= MAX_MARKS:
                        raise ValueError('책갈피는 최대 5,000개까지 저장할 수 있어요.')
                    marks[key] = time.time()
                else:
                    del marks[key]
                self._save(marks)
        return {'id': sid, 'entryId': entry, 'bookmarked': enabled}

    def _plan(self, app, kind, saved):
        with app.lock:
            visible = {item['id']: last_activity_at(item) for item in app.visible_sessions()
                       if item.get('kind', 'work') == kind and not item.get('_removingFromList')}
        if saved:
            return [(sid, entry) for (sid, entry), _ in sorted(
                self._marks.items(), key=lambda pair: pair[1], reverse=True) if sid in visible]
        return [(sid, None) for sid in sorted(visible, key=visible.get, reverse=True)]

    def page(self, app, data, *, saved=False, disconnected=None):
        query, kind, cursor = data.get('query', ''), data.get('kind'), data.get('cursor')
        if (set(data) - {'kind', 'query', 'cursor'} or kind not in ('chat', 'work')
                or not isinstance(query, str) or len(query) > 160 or not saved and not query.strip()
                or cursor is not None and not isinstance(cursor, str)):
            raise ValueError('대화와 검색어를 확인해 주세요. 검색어는 160자까지 입력할 수 있어요.')
        if saved and self.warning:
            raise ValueError(self.warning)
        query = query.strip().lower()
        scope = (saved, kind, hashlib.sha256(query.encode()).digest())
        if not self._reader.acquire(timeout=.35):
            raise ValueError('이전 검색을 마무리하고 있어요. 잠시 후 다시 시도해 주세요.')
        try:
            if cursor is None:
                token = secrets.token_hex(16)
                plan = self._plan(app, kind, saved)
                page = 0
                offsets = [(0, None)]
                self._continuation = (scope, token, plan, offsets)
            else:
                match = re.fullmatch(r'([a-f0-9]{32})\.([0-9]{1,5})', cursor)
                if (not match or not self._continuation or self._continuation[:2] != (scope, match[1])
                        or int(match[2]) >= len(self._continuation[3])):
                    raise ValueError('검색이 만료됐어요. 처음부터 다시 찾아 주세요.')
                page = int(match[2])
            return self._scan(app, query, page, disconnected)
        finally:
            self._reader.release()

    def _scan(self, app, query, page, disconnected):
        # Keep only references in the continuation, never queries, snippets,
        # open files, or a mirror of all conversation bodies.
        (saved, kind, _), token, plan, offsets = self._continuation
        start, before = offsets[page]
        deadline = time.monotonic() + SCAN_SECONDS
        hits, skipped, position = [], 0, start
        cached_sid, messages = None, []
        while position < min(len(plan), start + SCAN_LIMIT) and len(hits) < PAGE_SIZE:
            if disconnected and disconnected(0):
                return None
            if position > start and time.monotonic() >= deadline:
                break
            sid, target = plan[position]
            position += 1
            previous, before = before, None
            if saved and (sid, target) not in self._marks:
                continue
            if cached_sid != sid:
                cached_sid, messages = None, []
                try:
                    messages = _body(app, sid)
                    cached_sid = sid
                except (ValueError, OSError, KeyError, TypeError, AttributeError, RecursionError):
                    skipped += 1
                    continue
            with app.lock:
                try:
                    item = app._session_entry_locked(sid)
                except ValueError:
                    continue
                if item.get('kind', 'work') != kind:
                    continue
                title, updated = item['title'], last_activity_at(item)
            before = self._collect(hits, messages, sid, title, updated, query, previous, target)
            if before:
                position -= 1
        # Recheck earlier hits too: another request may have just archived a
        # session while a later file was being read outside the application lock.
        with app.lock:
            hits = [hit for hit in hits if app._event_current(hit['id'])
                    and not app.sessions[hit['id']].get('_removingFromList')]
        # Replaying a previous page replaces its following offsets. Do not
        # accumulate state across repeats or cache snippets for back navigation.
        offsets[page + 1:] = [(position, before)] if position < len(plan) else []
        return {'items': hits, 'pageCursor': f'{token}.{page}',
                'cursor': f'{token}.{page+1}' if position < len(plan) else None, 'skipped': skipped}

    def _collect(self, hits, messages, sid, title, updated, query, previous, target):
        missing = False
        if target:
            match = next((m for m in messages if m['entryId'] == target and m['role'] == 'assistant'), None)
            missing = match is None
            messages = [match or {'entryId': target, 'text': '', 'role': 'assistant'}]
        # Resume by the exact message identity, never by a stale offset.
        end = len(messages) if previous is None else next(
            (i for i, m in enumerate(messages) if m['entryId'] == previous), 0)
        for index in range(end - 1, -1, -1):
            row = messages[index]
            snippet = _snippet(row['text'], query)
            if snippet is None and target and query in title.lower():
                snippet = _snippet(row['text'], '')
            if snippet is None:
                continue
            key = row['entryId']
            at = self._marks.get((sid, key))
            if target and at is None:
                continue
            hits.append({'id': sid, 'title': title, 'entryId': key, 'role': row['role'],
                         'snippet': snippet, 'createdAt': row.get('createdAt'), 'updated': updated,
                         'bookmarked': at is not None, 'bookmarkedAt': at, 'missing': missing})
            if len(hits) == PAGE_SIZE:
                return key if index else None
