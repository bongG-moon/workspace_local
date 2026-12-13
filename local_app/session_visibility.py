"""App-owned task visibility; never changes conversation or workspace files."""
import json
from pathlib import Path
import uuid

from .history import HistoryStore, MAX_ARCHIVED_SESSIONS, read, safe


class SessionVisibility:
    def __init__(self, state):
        self.path = Path(state) / 'session-visibility.json'
        self.hidden = set()
        self.pending = set()
        self.warning = None
        try:
            if safe(self.path).exists():
                value = read(self.path, 1024 * 1024)
                ids = value.get('hiddenIds') if isinstance(value, dict) else None
                if (not isinstance(value, dict) or value.get('schemaVersion') != 1
                        or not isinstance(ids, list) or len(ids) > MAX_ARCHIVED_SESSIONS
                        or any(not isinstance(sid, str) or str(uuid.UUID(sid)) != sid for sid in ids)
                        or len(set(ids)) != len(ids)):
                    raise ValueError('Invalid task visibility')
                self.hidden = set(ids)
                # A confirmed deletion stays hidden until every owned store
                # has been cleaned, even across a crash before the index write.
                pending = value.get('pendingDeletionIds', [])
                if (not isinstance(pending, list) or len(pending) > len(ids)
                        or any(not isinstance(sid, str) or sid not in self.hidden for sid in pending)
                        or len(set(pending)) != len(pending)):
                    raise ValueError('Invalid pending task deletion')
                self.pending = set(pending)
        except (OSError, ValueError, TypeError, AttributeError, RecursionError):
            self.warning = '업무 목록 표시 기록을 읽지 못해 원본을 보존했습니다. 목록 삭제는 잠시 사용할 수 없습니다.'

    def contains(self, sid):
        return sid in self.hidden

    def set_hidden(self, sid, hidden):
        if self.warning:
            raise ValueError(self.warning)
        if not isinstance(sid, str) or str(uuid.UUID(sid)) != sid or type(hidden) is not bool:
            raise ValueError('목록에서 변경할 업무를 확인해 주세요.')
        if sid in self.pending:
            raise ValueError('완전 삭제 중인 업무는 복원할 수 없어요.')
        changed = self.hidden | {sid} if hidden else self.hidden - {sid}
        if len(changed) > MAX_ARCHIVED_SESSIONS:
            raise ValueError('업무 목록 표시 기록의 보관 한도에 도달했습니다.')
        if changed == self.hidden:
            return
        self._persist(changed, self.pending)

    def begin_delete(self, sid):
        if self.warning or sid not in self.hidden or sid in self.pending:
            raise ValueError(self.warning or '삭제할 보관 업무를 다시 확인해 주세요.')
        self._persist(self.hidden, self.pending | {sid})

    def finish_delete(self, sid):
        if self.warning or sid not in self.pending:
            raise ValueError(self.warning or '삭제할 보관 업무를 다시 확인해 주세요.')
        self._persist(self.hidden - {sid}, self.pending - {sid})

    def _persist(self, hidden, pending):
        value = {'schemaVersion': 1, 'hiddenIds': sorted(hidden)}
        if pending:
            value['pendingDeletionIds'] = sorted(pending)
        HistoryStore(self.path.parent)._write(self.path, json.dumps(value).encode('ascii'))
        self.hidden, self.pending = hidden, pending
