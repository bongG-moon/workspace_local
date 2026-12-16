"""Reconnect missing folders and honor only explicit, reviewed folder trust."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
from pathlib import Path
import stat
import time
import uuid

from .windows_paths import workspace_path

_ACTIVE = {'starting', 'running', 'question', 'approval', 'stopping'}
_TRANSITIONS = ('_connecting', '_restarting', '_modelUpdating', '_permissionUpdating',
               '_dispatchClaim', '_choiceAnswerClaim', '_observationPending', '_stopAdmission',
               '_idleReleasing', '_capacityReservation', '_resultReviews', '_runTimer',
               '_removingFromList', '_deleting')
_CONFIRMATION_SECONDS = 300


def _lexical(value):
    if (not isinstance(value, str) or not value or len(value) > 8192
            or any(ord(c) < 32 for c in value) or value.startswith(('\\\\', '//'))):
        raise ValueError('연결할 로컬 폴더의 전체 경로를 선택해 주세요.')
    path = Path(value)
    if (not path.is_absolute() or '..' in path.parts or path == Path(path.anchor)
            or any(':' in part or '*' in part or '?' in part for part in path.parts[1:])):
        raise ValueError('연결할 로컬 폴더의 전체 경로를 선택해 주세요.')
    return path


def normalize(value, workspace):
    """Fail closed on corrupt persisted recovery/trust metadata."""
    if (not isinstance(value, dict)
            or set(value) != {'previousWorkspace', 'workspace', 'requiresTrust', 'nativeSessionId'}
            or type(value.get('requiresTrust')) is not bool):
        raise ValueError('업무 폴더 복구 기록을 확인하지 못했습니다.')
    previous, current = _lexical(value['previousWorkspace']), _lexical(value['workspace'])
    if current != Path(workspace):
        raise ValueError('업무 폴더와 복구 기록의 위치가 다릅니다.')
    native = value['nativeSessionId']
    if native is not None and (not isinstance(native, str) or str(uuid.UUID(native)) != native):
        raise ValueError('복구할 Claude 대화의 식별자를 확인하지 못했습니다.')
    return dict(previousWorkspace=str(previous), workspace=str(current),
                requiresTrust=value['requiresTrust'], nativeSessionId=native)


def requires_trust(item):
    return 'workspaceRecovery' in item and normalize(item['workspaceRecovery'], item['workspace'])['requiresTrust']


def _private(app, path):
    state = app.state.absolute()
    if path == state or path.is_relative_to(state) or state.is_relative_to(path):
        raise ValueError('앱의 저장 공간이나 그 상위 폴더는 복구할 업무 위치로 사용할 수 없습니다.')


def _directory(app, value):
    path = _lexical(value)
    _private(app, path)
    workspace_path(path)
    if path.resolve(strict=True) != path or not path.is_dir():
        raise ValueError('연결된 경로가 아닌 실제 폴더를 선택해 주세요.')
    if app.demo and not path.is_relative_to(app.state.resolve(strict=True)):
        # Demo work normally lives below state; recovery must never expand it.
        raise ValueError('체험 모드에서는 업무 폴더를 복구하지 않습니다.')
    return path


def _background_reason(item):
    from .background_tasks import normalize_snapshot as normalize_background_tasks
    bridge = item.get('bridge')
    background = normalize_background_tasks(item.get('backgroundTaskState'),
                                            disconnected=bridge is None or getattr(bridge, 'closed', False))
    if background['limited'] or any(row['state'] in {'running', 'unknown'} for row in background['tasks']):
        return '백그라운드 작업이 진행 중이거나 종료 여부를 확인하지 못했습니다.'
    return ''


def _blocked(app, item, *, ignore_handoff=False):
    if app.history.warning:
        return app.history.warning
    if app.demo:
        return '체험 모드에서는 업무 폴더를 복구하지 않습니다.'
    if (item.get('state') in {'starting', 'running', 'question', 'approval', 'stopping'}
            or item.get('requests') or item.get('choice') or item.get('pendingRunId')
            or any(item.get(k) for k in ('_connecting', '_restarting', '_modelUpdating', '_permissionUpdating',
                '_dispatchClaim', '_choiceAnswerClaim', '_observationPending', '_stopAdmission', '_idleReleasing',
                '_capacityReservation', '_resultReviews', '_runTimer', '_removingFromList', '_deleting'))
            or item['id'] in app.dispatch.steering or (not ignore_handoff and item['id'] in app._handoff_jobs)):
        return '현재 요청과 확인 작업을 끝내거나 중지한 뒤 폴더를 다시 연결해 주세요.'
    bridge = item.get('bridge')
    if bridge is not None:
        if (not getattr(bridge, 'closed', False) or any(getattr(bridge, k, False)
                for k in ('busy', 'stopping', 'pending', 'tasks', 'has_background_tasks', '_control_active'))):
            return '설정에서 이 업무의 연결을 종료한 뒤 폴더를 다시 연결해 주세요. 대화 기록은 유지됩니다.'
        if (getattr(bridge, 'cleanup_complete', False) is not True
                or getattr(bridge, 'descendant_cleanup_uncertain', False) is True
                or getattr(bridge, 'process', None) is not None and bridge.process.poll() is None):
            return '이전 Claude 연결의 종료를 확인한 뒤 폴더를 다시 연결해 주세요.'
    background_reason = _background_reason(item)
    if background_reason:
        return background_reason
    pending = app.dispatch.queue.snapshot(item['id'])
    if pending.get('warning') or app.dispatch.error:
        return '대기 요청과 예약의 저장 상태를 확인한 뒤 폴더를 다시 연결해 주세요.'
    if (any(row['status'] in {'queued', 'dispatching', 'submitted', 'needs_review'} for row in pending['queue'])
            or any(row['enabled'] for row in pending['schedules'])):
        return '이 업무의 대기 요청을 정리하고 예약을 꺼 주세요. 기존 요청을 다른 폴더에서 자동 실행하지 않습니다.'
    if 'branch' in item:
        from .conversation_fork import normalize_branch
        branch = normalize_branch(item['branch'])
        if branch['status'] != 'active' or item.get('sessionId') != branch['childSessionId']:
            return '아직 시작하지 않은 분기는 원래 폴더를 복구한 뒤 이어가 주세요.'
    return ''


def _canonical(value):
    path = Path(value)
    if not path.is_absolute():
        raise ValueError('업무 폴더의 저장 위치를 확인하지 못했습니다.')
    return path.resolve(strict=False)


def _relation(target, other):
    if target == other:
        return 'same'
    if target.is_relative_to(other):
        return 'parent'
    if other.is_relative_to(target):
        return 'child'
    return None


def _usage_reason(app, item, *, queued=True):
    if (item.get('state') in _ACTIVE or item.get('requests') or item.get('choice') or item.get('pendingRunId')
            or any(item.get(key) for key in _TRANSITIONS)
            or item['id'] in app.dispatch.steering or item['id'] in app._handoff_jobs):
        return '요청이나 확인 작업이 진행 중입니다.'
    bridge = item.get('bridge')
    if bridge is not None:
        if (not getattr(bridge, 'closed', False) or any(getattr(bridge, key, False)
                for key in ('busy', 'stopping', 'pending', 'tasks', 'has_background_tasks', '_control_active'))):
            return 'Claude 연결이 열려 있습니다. 해당 업무의 연결을 종료해 주세요.'
        if (getattr(bridge, 'cleanup_complete', False) is not True
                or getattr(bridge, 'descendant_cleanup_uncertain', False)
                or getattr(bridge, 'process', None) is not None and bridge.process.poll() is None):
            return '이전 연결과 하위 작업의 종료를 확인하지 못했습니다.'
    # An index-only session omits background task detail. Inspect only this
    # related body, without loading it into the conversation LRU or retaining
    # historical text. Unknown tasks remain a reason to stop, not "finished".
    observed = item
    if item.get('_historyIndexOnly') and item.get('_historyUnloaded'):
        observed = dict(item)
        app.history.hydrate(observed)
        if _canonical(observed['workspace']) != _canonical(item['workspace']):
            return '저장된 업무 폴더 정보가 달라 사용 상태를 확인하지 못했습니다.'
        if observed.get('pendingRunId') or observed.get('choice'):
            return '저장된 요청이나 확인 작업의 종료 여부를 확인하지 못했습니다.'
    background_reason = _background_reason(observed)
    if background_reason:
        return background_reason
    if queued:
        pending = app.dispatch.queue.snapshot(item['id'])
        if pending.get('warning') or app.dispatch.error:
            return '대기 요청과 예약의 저장 상태를 확인하지 못했습니다.'
        if any(row['status'] in {'queued', 'dispatching', 'submitted', 'needs_review'} for row in pending['queue']):
            return '아직 정리하지 않은 대기 요청이 있습니다.'
        if any(row['enabled'] for row in pending['schedules']):
            return '활성 실행 예약이 있습니다. 예약을 꺼 주세요.'
    return ''


def _related(app, item, target, *, launch=False):
    rows = []
    for other in app.sessions.values():
        if other is item or other.get('kind', 'work') != 'work':
            continue
        if launch and 'workspaceRecovery' not in item and 'workspaceRecovery' not in other:
            continue
        relation = _relation(target, _canonical(other['workspace']))
        if relation is None:
            continue
        reason = _usage_reason(app, other)
        rows.append({'id': other['id'], 'title': str(other.get('title') or '다른 업무')[:100],
                     'relation': relation, 'state': str(other.get('state') or 'idle'),
                     'busy': bool(reason), 'reason': reason})
    return sorted(rows, key=lambda row: row['id'])


def ensure_launch_available(app, item):
    """App-lock admission guard, restricted to overlaps involving recovery.

    Rechecked just before connect/send reserves a session. Ordinary shared
    folders keep their existing behavior when neither task was recovered.
    This does not claim a filesystem lock against other apps or terminals.
    """
    if item.get('kind', 'work') != 'work':
        return
    rows = _related(app, item, _canonical(item['workspace']), launch=True)
    busy = next((row for row in rows if row['busy']), None)
    if busy:
        from .bridge import BridgeError
        raise BridgeError('workspace_in_use', '같거나 겹치는 폴더를 다른 업무가 사용하고 있습니다. '
                          + busy['title'] + ': ' + busy['reason'], '다른 업무의 실행과 연결 상태 확인')


def _destination(app, item, expected, action, destination):
    if action not in ('connect', 'recreate') or not isinstance(expected, str):
        raise ValueError('업무 폴더 복구 방법을 다시 선택해 주세요.')
    if item['workspace'] != expected:
        raise ValueError('업무 폴더가 이미 변경되었습니다. 현재 위치를 확인해 주세요.')
    available = status(app, item)
    if not available['canRecover']:
        raise ValueError(available['reason'] or '현재 업무 폴더를 사용할 수 있어 복구할 필요가 없습니다.')
    if action == 'recreate':
        if destination is not None or not available['canRecreate']:
            raise ValueError('상위 폴더를 확인하지 못해 원래 위치에 만들 수 없습니다. 다른 폴더를 선택해 주세요.')
        target = _lexical(expected)
    else:
        target = _directory(app, destination)
        if target == Path(expected):
            raise ValueError('이미 연결된 폴더입니다. 폴더 신뢰를 확인하거나 다른 폴더를 선택해 주세요.')
    return target


def _review(app, item, expected, action, target):
    from .workspace_preferences import identity
    related = _related(app, item, _canonical(target))
    busy = next((row for row in related if row['busy']), None)
    # Only existence/identity and the presence of files are inspected. In
    # particular, this never reads or copies .claude settings, rules or skills.
    if action == 'recreate':
        folder_identity = {'parent': identity(target.parent), 'leaf': target.name}
        existing = False
    else:
        folder_identity = identity(target)
        with os.scandir(target) as entries:
            existing = next(entries, None) is not None
        folder_identity['modified'] = target.stat().st_mtime_ns
    payload = {'sid': item['id'], 'expectedWorkspace': expected, 'action': action,
               'workspace': str(target), 'identity': folder_identity, 'related': related,
               'existing': existing, 'previousRecovery': item.get('workspaceRecovery')}
    digest = hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False,
                                      separators=(',', ':')).encode('utf-8')).hexdigest()
    reason = ('같거나 겹치는 폴더를 다른 업무가 사용하고 있습니다. ' + busy['title'] + ': ' + busy['reason']
              if busy else '다른 업무가 사용했던 폴더입니다. 기존 파일과 설정을 확인한 뒤 연결해 주세요.'
              if related else '기존 파일이 있는 폴더입니다. 파일과 설정을 확인한 뒤 연결해 주세요.'
              if existing else '앱에 등록된 다른 업무의 사용이 확인되지 않았습니다.')
    return {'workspace': str(target), 'action': action, 'canRecover': busy is None,
            'reason': reason, 'relatedSessions': related, 'hasExistingFiles': existing,
            'requiresConfirmation': bool(existing or related)}, digest


def _token(app, digest, issued=None):
    issued = int(time.time()) if issued is None else issued
    message = str(issued) + '.' + digest
    signature = hmac.new(app.token.encode('utf-8'), ('workspace-recovery:' + message).encode(), hashlib.sha256).hexdigest()
    return message + '.' + signature


def _confirmed(app, token, digest):
    if not isinstance(token, str) or len(token) > 200:
        return False
    try:
        issued, claimed, signature = token.split('.')
        issued = int(issued)
        return (0 <= time.time() - issued <= _CONFIRMATION_SECONDS and claimed == digest
                and hmac.compare_digest(token, _token(app, digest, issued)))
    except (ValueError, TypeError):
        return False


def check_destination(app, sid, expected, action, destination=None):
    with app.lock:
        app._require_running()
        item = app.require_work(sid)
        target = _destination(app, item, expected, action, destination)
        review, digest = _review(app, item, expected, action, target)
        if review['canRecover']:
            review['confirmationToken'] = _token(app, digest)
        return review


def status(app, item):
    old = item['workspace']
    reason, state = '', 'available'
    try:
        path = _lexical(old)
        _private(app, path)
        workspace_path(path)
        info = path.stat()
        if not stat.S_ISDIR(info.st_mode) or path.resolve(strict=True) != path:
            raise ValueError('원래 업무 위치가 실제 폴더가 아닙니다. 다른 폴더를 선택해 주세요.')
    except FileNotFoundError:
        state, reason = 'missing', '업무 폴더가 없어 다른 폴더에 연결하거나 원래 위치에 빈 폴더를 만들 수 있어요.'
    except (OSError, ValueError, RuntimeError) as exc:
        state, reason = 'unavailable', '업무 폴더에 접근할 수 없습니다. 위치와 접근 권한을 확인하거나 다른 폴더를 선택해 주세요.'
    blocked = _blocked(app, item)
    pending_trust = bool(requires_trust(item))
    # An untrusted recovery may be corrected before it starts a new connection.
    allowed = (state == 'missing' or state == 'available' and pending_trust) and not blocked
    recreate = False
    if state == 'missing' and allowed:
        try:
            path = _lexical(old)
            _private(app, path)
            workspace_path(path)
            parent = path.parent
            if parent.resolve(strict=True) == parent and parent.is_dir():
                if os.name == 'nt':
                    import ctypes
                    drive = ctypes.windll.kernel32.GetDriveTypeW(str(parent.anchor))
                    recreate = drive == 3  # Fixed local drive only; never recreate a missing mount.
                else:
                    recreate = True
        except (OSError, ValueError, RuntimeError):
            pass
    return {'workspace': old, 'status': state, 'canRecover': allowed, 'pendingTrust': pending_trust,
            'canRecreate': recreate, 'reason': blocked or reason}


_CLEAR = ('connection', '_allowBypass', '_sessionControls', '_idleRestoreControls', '_inheritPermissionMode',
          '_controlRestore', '_needsControlRestore', '_idleReleased', '_idleReleaseFailed', '_replacementOffer',
          '_controlBaselines', '_pendingControlRestore', '_controlRestoreIssues', '_displayError', '_displayFailure', '_missingResumeId',
          'modelOverride', 'permissionModeOverride', 'permissionDefaultNotice', 'permissionPreferenceNotice',
          '_artifactSnapshot', 'artifactObservation', 'observedChanges', 'contextUsage', '_choiceSourceKey',
          '_pendingWorkTitleRun')


def recover(app, sid, expected, action, destination=None, confirmation_token=None, *, trusted=False):
    if type(trusted) is not bool:
        raise ValueError('업무 폴더 신뢰 여부를 다시 확인해 주세요.')
    if action not in ('connect', 'recreate') or not isinstance(expected, str):
        raise ValueError('업무 폴더 복구 방법을 다시 선택해 주세요.')
    # Keep the app-owned approval and mode snapshot stable across the recovery
    # transaction. No Claude project configuration is written here.
    with app.lock, app.workspace_preferences.lock:
        app._require_running()
        item = app.require_work(sid)
        target = _destination(app, item, expected, action, destination)
        review, digest = _review(app, item, expected, action, target)
        if not review['canRecover']:
            raise ValueError(review['reason'])
        if (trusted or review['requiresConfirmation'] or confirmation_token is not None) and not _confirmed(app, confirmation_token, digest):
            raise ValueError('연결할 폴더의 사용 상태와 기존 파일을 다시 확인한 뒤 연결해 주세요.')
        app._check_import_context(item)
        if 'branch' in item:
            from .conversation_fork import normalize_branch
            from .bridge import runtime_context
            branch = normalize_branch(item['branch'])
            if not app.command or Path(runtime_context(app.command)['configRoot']).resolve() != Path(branch['configRoot']).resolve():
                raise ValueError('분기한 원래 Claude 실행 환경에서 폴더를 다시 연결해 주세요.')
        created = False
        native = item.get('sessionId')
        previous = dict(item)
        previous_preferences = app.workspace_preferences.data
        note = normalize(dict(previousWorkspace=expected, workspace=str(target), requiresTrust=True,
                              nativeSessionId=native), str(target))
        if action == 'recreate':
            path = target
            workspace_path(path)
            # Only the final leaf, never recursive creation or an existing replacement.
            path.mkdir(exist_ok=False)
            created = True
            target = _directory(app, str(path))
        try:
            item.update(workspace=str(target), trusted=False, bridge=None, state='idle', workspaceRecovery=note)
            item['messages'] = [dict(message, workspaceDetached=True) for message in item['messages']]
            for key in _CLEAR:
                item.pop(key, None)
            # Explicitly start the next connection in ordinary permission mode.
            item['_sessionControls'] = {'permissionMode': 'default'}
            item['_requireResumeIdentity'] = bool(native)
            # Exact-file grants refer to the previous folder identity, even if
            # its spelling was recreated. Revocation never removes user files.
            app.result_file_access.discard(sid)
            if trusted:
                # Reuse ordinary trust semantics, including the default-mode
                # reset and persisted requiresTrust flag. Never connect/send.
                app._approve_workspace(item)
            else:
                app.save(sid)
        except (OSError, ValueError):
            item.clear(); item.update(previous)
            if trusted and app.workspace_preferences.data != previous_preferences:
                try:
                    app.workspace_preferences._save(previous_preferences)
                except (OSError, ValueError):
                    # Do not retain new in-memory grants after failed storage.
                    app.workspace_preferences.data = previous_preferences
            try:
                app.save(sid)  # Restore body too if the index write failed after it committed.
            except (OSError, ValueError):
                pass
            if created:
                raise ValueError('폴더는 만들었지만 업무 연결을 저장하지 못했습니다. 대화와 기존 연결 정보는 유지했고 새 폴더는 삭제하지 않았습니다.') from None
            raise
        app._external_sync_probe_cache.pop(sid, None)
        app.completion_discovery.invalidate(expected)
        app.completion_discovery.invalidate(str(target))
        app.project_previews.close_owner(sid)
        # Do not rewrite old attachment/artifact paths, native transcripts or file comparisons.
        message = ('원래 위치에 빈 폴더를 만들었습니다. 삭제된 파일이 복원된 것은 아닙니다. '
                   if created else '업무를 선택한 폴더에 연결했습니다. 기존 파일은 이동하지 않았습니다. ')
        message += ('대화 기록을 유지하고 폴더 신뢰를 확인했습니다. 작성한 요청을 직접 보내 주세요.'
                    if trusted else '대화 기록은 유지됩니다. 폴더의 설정 실행에 동의한 뒤 계속할 수 있어요.')
        app.emit(sid, 'workspace_recovered', {'workspace': str(target), 'trusted': item['trusted']})
        return {'ok': True, 'session': app.public(item), 'message': message}
