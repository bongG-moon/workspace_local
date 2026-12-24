"""Integrate persisted follow-ups with the app's existing trusted send path."""
from __future__ import annotations

# Calendar calculations live in schedule_time.
import ntpath
import threading
import time

from .work_queue import WorkQueue
from .schedule_time import first_run as scheduled_first_run
from .bridge import ControlRestoreRequired
from .completions import checked_command_token, route_command
from .drafts import StaleTableReference
from .idle_connections import (MAX_CONNECTIONS, connection_slot, ConnectionCapacityUnavailable,
                               trim_idle_connection)


class DispatchController:
    def __init__(self, app):
        self.app = app
        self.queue = WorkQueue(app.state)
        self.stopped = threading.Event()
        self.thread = None
        self.steering = {}
        self.error = None
        self._retention_pending = False
        self._retention_running = False
        self._dispatching_sessions = set()
        self._last_scheduled = None

    def require_deletable(self, sid):
        """Include preparations not yet represented by a durable queue claim."""
        with self.app.lock:
            if self.error or self.stopped.is_set() or self.thread is not None and not self.thread.is_alive():
                raise ValueError('대기와 예약 상태를 확인할 수 없어 업무를 삭제할 수 없습니다.')
            if sid in self.steering or sid in self._dispatching_sessions:
                raise ValueError('대기 요청을 처리하고 있습니다. 처리가 끝난 뒤 다시 시도해 주세요.')
            self.queue.require_deletable(sid)

    def delete_session(self, sid):
        # The archived ID cannot admit new work. Check again for an earlier
        # preparation, then let the queue serialize its own disk write.
        self.require_deletable(sid)
        self.queue.delete_session(sid)

    def request_retention(self):
        with self.app.lock:
            self._retention_pending = True

    def maintain_connections(self, *, background=False):
        with self.app.lock:
            if (self._retention_running or not self._retention_pending or
                    self.stopped.is_set() or self.error):
                return
            self._retention_running = True
        if background:
            try:
                threading.Thread(target=self._retain_connections, daemon=True,
                                 name='workspace-connection-retention').start()
            except Exception:
                with self.app.lock:
                    self._retention_running = False
                raise  # Pending was not consumed; a later pass can retry.
        else:
            self._retain_connections()

    def _retain_connections(self):
        try:
            with self.app.lock:
                if self.stopped.is_set() or self.error:
                    return
                # Consume before releasing the lock, preserving concurrent
                # signals. trim owns its usual operation/shutdown reservation.
                self._retention_pending = False
            if trim_idle_connection(self.app):
                self.request_retention()  # At most one child per dispatch tick.
        finally:
            with self.app.lock:
                self._retention_running = False

    @staticmethod
    def context(item):
        # Capture only choices made in this connection. None means inherit the
        # CLI's settings; never snapshot or rewrite a personal settings file.
        choices = item.get('_sessionControls', {})
        return {'workspace': item['workspace'], **{name: choices.get(name) for name in ('model', 'effort', 'permissionMode')}}

    def snapshot(self, sid):
        with self.app.lock:
            item = self.app.get(sid)
            result = self.queue.snapshot(sid)
            for row in result['queue']:
                row['state'] = row.get('state', row['status'])
            for row in result['schedules']:
                row['nextRunAt'] = row.get('nextRunAt', row.get('nextAt'))
                row['lastRun'] = row.get('lastRun', {'dueAt': row.get('lastDueAt'), 'status': row.get('lastStatus')})
            result['steer'] = {'supported': not self.app.demo, 'mode': 'interrupt_resume',
                               'reason': '현재 요청을 중지한 뒤 같은 대화에서 이어갑니다.'}
            result['warning'] = result.get('warning') or self.error
            reasons = {'stopped': '작업을 중지했습니다. 준비되면 이어 실행해 주세요.',
                       'table_source_changed': '인용한 표가 바뀌어 요청을 보내지 않았어요. 최신 행으로 수정한 뒤 이어 실행해 주세요.',
                       'error': '현재 작업을 확인한 뒤 이어 실행해 주세요.',
                       'restart': '앱을 다시 열었습니다. 업무 폴더와 대기·예약 내용을 확인한 뒤 이어 실행해 주세요.',
                       'settings_changed': '모델·Effort·승인 설정이 바뀌었습니다. 이어 실행하면 대기 요청과 활성 예약에 현재 선택한 설정을 사용합니다.',
                       'control_restore_required': '모델·Effort·승인 설정을 확인해 주세요. 요청은 아직 보내지 않았습니다. 설정을 고친 뒤 이어 실행하면 현재 선택한 설정을 사용합니다.',
                       'delivery_unknown': '전송 여부가 확실하지 않은 요청이 있습니다. 대화에서 결과를 확인한 뒤 대기 항목을 정리해 주세요.'}
            result['pauseReason'] = reasons.get(result.get('reason'), result.get('reason'))
            result['policy']['message'] = 'PC가 켜져 있고 앱이 실행 중일 때 동작합니다. 앱 재시작 후에는 내용을 확인하고 이어 실행해 주세요. 놓친 예약은 몰아서 실행하지 않습니다.'
            result['trusted'] = item.get('trusted') is True
            result['applyingId'] = self.steering.get(sid, {}).get('requestId')
            result['applyingPhase'] = self.steering.get(sid, {}).get('phase')
            return result

    def start(self):
        if self.thread is None and not self.stopped.is_set():
            self.thread = threading.Thread(target=self._run, daemon=True, name='workspace-dispatch')
            self.thread.start()

    def overview(self):
        """Read bounded schedule/navigation metadata without hydrating conversations.

        This view never ticks, claims, reconnects, trusts, or resumes a task.
        WorkQueue already caps persisted schedules at 100 and active requests at
        500; take one consistent snapshot instead of copying it for each task.
        """
        with self.app.lock:
            with self.queue.lock:
                state = self.queue.snapshot()
                holds = dict(self.queue.data['holds'])
            rows = []
            queued_by_schedule, queued_by_session = {}, {}
            for request in state['queue']:
                queued_by_session.setdefault(request['sessionId'], []).append(request)
                if request.get('scheduleId'):
                    queued_by_schedule[request['scheduleId']] = request
            counts = dict(total=0, active=0, paused=0, attention=0, completed=0)
            warning = state.get('warning') or self.error
            for schedule in state['schedules']:
                sid = schedule['sessionId']
                item = self.app.sessions.get(sid)
                if (item is None or item.get('_removingFromList') or
                        self.app.session_visibility.contains(sid)):
                    continue
                pending = queued_by_schedule.get(schedule['id'])
                session_queue = queued_by_session.get(sid, [])
                last = schedule.get('lastStatus')
                next_at = schedule.get('nextRunAt')
                paused = schedule['pausedByUser']
                consumed = not pending and next_at is None and not schedule['enabled']
                reason = ''
                if not paused and not consumed:
                    reason = self._overview_wait_reason(item, holds.get(sid), session_queue, warning)
                if pending and pending['status'] == 'needs_review':
                    category, label = 'attention', '전송 확인 필요'
                elif paused:
                    category, label = 'paused', '일시 정지'
                elif reason and (
                        warning or holds.get(sid) or not item.get('trusted') or item.get('_controlRestore') or
                        item.get('state') in {'error', 'stopped', 'approval', 'question'} or
                        item.get('requests') or item.get('choice') or
                        (item.get('verification') or {}).get('state') == 'needs-review' or
                        any(row['status'] == 'needs_review' for row in session_queue)):
                    category, label = 'attention', '확인 필요'
                elif last in {'missed', 'queue_full', 'needs_review', 'failed', 'error', 'stopped'} and not pending:
                    category, label = 'attention', '놓친 실행' if last == 'missed' else '확인 필요'
                elif consumed:
                    category, label = 'completed', '완료' if last == 'done' else '실행 종료'
                else:
                    category, label = 'active', {'queued': '실행 대기', 'dispatching': '전송 중',
                                                 'submitted': '실행 중'}.get(pending['status'] if pending else '', '예약 중')
                if pending and pending['status'] == 'needs_review':
                    reason = '전송 여부를 대화에서 확인해 주세요. 자동으로 다시 보내지 않습니다.'
                elif paused and pending and pending['status'] in {'dispatching', 'submitted'}:
                    reason = '다음 예약을 멈췄습니다. 이미 시작한 요청은 계속 진행됩니다.'
                elif pending and pending['status'] in {'dispatching', 'submitted'} and category == 'active':
                    reason = ''
                elif not reason and last == 'missed':
                    reason = '예약 시각을 놓쳤습니다. 지난 실행은 자동으로 다시 보내지 않습니다.'
                elif not reason and last == 'queue_full':
                    reason = '이어 할 일이 가득 차 실행하지 못했습니다. 대기 목록을 확인해 주세요.'
                text = ' '.join(str(schedule.get('text') or '').split())
                rows.append({
                    'id': schedule['id'], 'sessionId': sid,
                    'title': str(item.get('title') or '이름 없는 업무')[:180],
                    'workspaceLabel': ntpath.basename(str(item.get('workspace') or '').rstrip('/\\'))[:100],
                    'requestSummary': text[:119] + '…' if len(text) > 120 else text,
                    'attachmentCount': len(schedule.get('attachments') or []),
                    'kind': schedule['kind'], 'time': schedule.get('time'),
                    'weekdays': list(schedule.get('weekdays') or []), 'runAt': schedule['runAt'],
                    'dayOfMonth': schedule.get('dayOfMonth'), 'intervalMinutes': schedule.get('intervalMinutes'),
                    'startTime': schedule.get('startTime'), 'endTime': schedule.get('endTime'),
                    'nextRunAt': next_at, 'enabled': schedule['enabled'], 'pausedByUser': paused,
                    'category': category, 'statusLabel': label, 'waitReason': reason,
                    'lastRun': {'dueAt': schedule.get('lastDueAt'), 'status': last},
                    'lastControl': schedule.get('lastControl'),
                })
                counts['total'] += 1
                counts[category] += 1
            rows.sort(key=lambda row: (row['nextRunAt'] is None, row['nextRunAt'] or 0,
                                       row['title'].casefold(), row['id']))
            return {'revision': state['revision'], 'schedules': rows, 'counts': counts,
                    'warning': warning, 'policy': state['policy']}

    def _overview_wait_reason(self, item, hold, requests, warning):
        if warning:
            return warning
        if hold:
            return {'restart': '앱을 다시 열었습니다. 예약 관리에서 내용을 확인하고 이어 실행해 주세요.',
                    'stopped': '중지한 업무입니다. 예약 관리에서 이어 실행해 주세요.',
                    'error': '업무 상태를 확인한 뒤 이어 실행해 주세요.',
                    'settings_changed': '변경한 모델·Effort·승인 설정을 확인한 뒤 이어 실행해 주세요.',
                    'control_restore_required': '모델·Effort·승인 설정을 확인한 뒤 이어 실행해 주세요.',
                    'delivery_unknown': '전송 여부가 확실하지 않은 요청을 확인해 주세요.'}.get(hold, '예약 관리에서 업무 상태를 확인해 주세요.')
        if not item.get('trusted'):
            return '업무 폴더를 확인한 뒤 이어 실행해 주세요.'
        if item.get('_controlRestore'):
            return '모델·Effort·승인 설정을 확인해 주세요.'
        if any(row['status'] == 'needs_review' for row in requests):
            return '전송 여부가 확실하지 않은 요청을 확인해 주세요.'
        if item.get('state') in {'approval', 'question'} or item.get('requests') or item.get('choice'):
            return '현재 업무의 승인 또는 답변을 기다립니다.'
        if (item.get('verification') or {}).get('state') == 'needs-review':
            return '현재 업무의 결과 확인을 기다립니다.'
        if (item.get('_connecting') or item.get('_modelUpdating') or item.get('_permissionUpdating')
                or getattr(item.get('bridge'), '_control_active', False)):
            return '연결 또는 설정 변경이 끝나기를 기다립니다.'
        if item.get('state') in {'starting', 'running'}:
            return '현재 업무가 끝난 뒤 순서대로 실행합니다.'
        if item.get('state') in {'error', 'stopped'}:
            return '업무 상태를 확인한 뒤 이어 실행해 주세요.'
        if not self.app.connection_capacity_available(item):
            return '다른 업무가 사용 중인 Claude 연결이 비기를 기다립니다.'
        if requests:
            return '앞선 이어 할 일이 끝난 뒤 순서대로 실행합니다.'
        return ''

    def stop(self):
        self.stopped.set()

    def _run(self):
        while not self.stopped.wait(.5):
            try:
                self.pump(background=True)
                self.maintain_connections(background=True)
            except (ValueError, OSError, RuntimeError):
                # Storage errors stop automatic work, not the whole UI. No
                # failed/uncertain send is retried by this loop.
                self.error = '대기·예약 실행을 멈췄습니다. 해당 업무의 상태를 확인해 주세요.'

    def observe(self, sid, kind, data):
        if kind == 'result':
            self.request_retention()
        if kind in {'result', 'error'} or kind == 'status' and data.get('state') == 'stopped':
            with self.app.lock:
                # General chat has no follow-ups or schedules. A terminal turn
                # must not create a durable queue hold for an otherwise absent
                # queue, while connection retention still runs for both modes.
                if self.app.sessions.get(sid, {}).get('kind') == 'chat':
                    return
                try:
                    self.queue.observe(sid, kind, data)
                except (ValueError, OSError):
                    self.error = '대기·예약 기록을 저장하지 못해 자동 실행을 멈췄습니다.'

    def manual_stop(self, sid):
        with self.app.lock:
            self.steering.pop(sid, None)
            # Invalidate a claim before send() can reacquire the session lock.
            # A later ambiguous delivery is retained for review, never replayed.
            item = self.app.get(sid)
            item.pop('_dispatchClaim', None)
            if item.get('kind') == 'chat':
                return
            self.queue.pause(sid, 'stopped')

    def pump(self, *, background=False):
        if self.stopped.is_set() or self.error:
            return
        with self.app.lock:
            if self.app.upgrade.blocks_work():
                return
        self.queue.tick()
        with self.app.lock:
            # Most remembered tasks have no queued work. Scanning all of them
            # also repeats the connection-capacity scan for every task, making
            # an idle half-second tick quadratic in the conversation history.
            # Steering remains eligible while held so a completed interrupt
            # can resume its explicitly requested next direction.
            session_ids = tuple(dict.fromkeys((*self.queue.dispatch_candidates(), *self.steering)))
            last_scheduled = self._last_scheduled
        if background and last_scheduled in session_ids:
            offset = session_ids.index(last_scheduled) + 1
            session_ids = session_ids[offset:] + session_ids[:offset]
        launched = 0
        for sid in session_ids:
            with self.app.lock:
                if self.stopped.is_set() or self.error or self.app.upgrade.blocks_work():
                    return
                if sid in self._dispatching_sessions:
                    continue
                if (len(self._dispatching_sessions) >= MAX_CONNECTIONS or
                        background and launched >= MAX_CONNECTIONS):
                    break
                if background:
                    item = self.app.sessions.get(sid)
                    # Running/blocked tasks need no short-lived preparation
                    # worker. Steering still gets its normal transition checks.
                    if (item is None or item.get('_removingFromList') or
                            self.app.session_visibility.contains(sid) or
                            (sid not in self.steering and (
                                item.get('state') not in {'idle', 'done'} or
                                item.get('trusted') is not True or item.get('requests') or item.get('choice') or
                                (item.get('verification') or {}).get('state') == 'needs-review' or
                                any(item.get(key) for key in ('_observationPending',
                                    '_connecting', '_restarting', '_modelUpdating',
                                    '_permissionUpdating', '_stopAdmission', '_controlRestore')) or
                                getattr(item.get('bridge'), '_control_active', False)))):
                        continue
                self._dispatching_sessions.add(sid)
                self._last_scheduled = sid
                launched += 1
            if background:
                # Only admitted preparations get a thread, at most five and
                # one per task. No permanent pool or unbounded executor queue.
                try:
                    worker = threading.Thread(target=self._dispatch_worker, args=(sid,),
                                              daemon=True, name='workspace-dispatch-prepare')
                    worker.start()
                except Exception:
                    with self.app.lock:
                        self._dispatching_sessions.discard(sid)
                    raise
            else:
                try:
                    self._pump_session(sid)
                finally:
                    with self.app.lock:
                        self._dispatching_sessions.discard(sid)

    def _dispatch_worker(self, sid):
        try:
            self._pump_session(sid)
        except Exception:
            # Same storage/admission policy as the scheduler loop. Shutdown is
            # not a delivery failure and unclaimed requests remain durable.
            # Unexpected worker failures must also be visible, never silently
            # leave automatic execution enabled after an uncertain delivery.
            with self.app.lock:
                if not self.stopped.is_set():
                    self.error = '대기·예약 실행을 멈췄습니다. 해당 업무의 상태를 확인해 주세요.'
        finally:
            with self.app.lock:
                self._dispatching_sessions.discard(sid)

    def _pump_session(self, sid):
        if self.stopped.is_set() or self.error:
            return
        with self.app.operation():
            with self.app.lock:
                if self.stopped.is_set() or self.error or self.app.upgrade.blocks_work():
                    return
                # Queue eligibility needs only navigation/runtime metadata.
                # Hydrate the bounded UI mirror only when send actually runs.
                item = self.app.sessions.get(sid)
                if (item is None or item.get('_removingFromList') or
                        self.app.session_visibility.contains(sid)):
                    return
                if item.get('_observationPending') or item.get('_permissionUpdating') or getattr(item.get('bridge'), '_control_active', False):
                    return  # Keep queued work unclaimed until a settings ACK resolves.
                pending = self.steering.get(sid)
                if pending:
                    bridge = item.get('bridge')
                    if pending.get('phase') == 'waiting_activity':
                        # A newly written prompt is not necessarily admitted
                        # by Claude. Keep the selected row durable and wait
                        # for real turn activity instead of interrupting
                        # prompt-check repeatedly. The existing dispatch tick
                        # checks again; no worker waits or polls for activity.
                        if item['state'] in {'idle', 'done'}:
                            self.queue.resume(sid)
                            self.steering.pop(sid, None)
                            pending = None
                        elif item['state'] in {'error', 'stopped'} or bridge is None or bridge.closed:
                            self.steering.pop(sid, None)
                            self.queue.pause(sid, 'stopped')
                            return
                        else:
                            # The CLI may reload commands while we wait for
                            # the first activity of the turn being replaced.
                            try:
                                self._check_followup_command(item, pending['text'], interrupting=True,
                                                             has_attachments=pending['hasAttachments'])
                            except ValueError:
                                self.steering.pop(sid, None)
                                self.queue.pause(sid, 'error')
                                return
                            try:
                                if not self._try_followup_interrupt(bridge):
                                    return
                                pending.update(phase='interrupting', created=time.monotonic())
                            except (ValueError, OSError, RuntimeError):
                                self.steering.pop(sid, None)
                                self.queue.pause(sid, 'stopped')
                                return
                    if pending is None:
                        pass  # The original request completed naturally.
                    elif item['state'] == 'stopped' and (bridge is None or getattr(bridge, 'cleanup_complete', False) is True
                            or (getattr(bridge, 'stop_state', None) == 'stopped'
                                and not bridge.closed and not getattr(bridge, 'stopping', False))):
                        # Explicit "now" cancels the interrupted queued turn;
                        # it does not silently retry it alongside the new one.
                        queued = self.queue.snapshot(sid)['queue']
                        if pending.get('requestId') and not any(row['id'] == pending['requestId']
                                and row['status'] == 'queued' for row in queued):
                            self.steering.pop(sid, None)
                            self.queue.pause(sid, 'stopped')
                            return
                        for row in queued:
                            if (row['id'] in pending['interrupted'] and row['status'] == 'needs_review'
                                    and row.get('reason') == 'interrupted'):
                                self.queue.cancel(sid, row['id'])
                        self.queue.resume(sid)
                        item['state'] = 'idle'
                        self.steering.pop(sid, None)
                    elif time.monotonic() - pending['created'] > 30 or item['state'] == 'error':
                        self.steering.pop(sid, None)
                        self.queue.pause(sid, 'stopped')
                    else:
                        return
                # A claim also reserves a connection slot. Keep admission,
                # durable claim and reservation under the same app lock used
                # by ordinary connect/send, so other tasks cannot take it.
                if item.get('_stopAdmission') or self.app.stop_state(item) in {'stopping', 'failed'}:
                    return  # Do not claim or consume work during an unconfirmed stop.
            try:
                # Reclaim before the durable claim: a capacity race or a
                # failed cleanup must leave the request safely queued.
                with connection_slot(self.app, sid):
                    with self.app.lock:
                        if self.stopped.is_set() or self.error or self.app.upgrade.blocks_work():
                            return
                        if item.get('_idleReleasing') or item.get('_stopAdmission') or item.get('_observationPending'):
                            return
                        claim = self.queue.claim(sid, item, self.context(item))
                        if claim is not None:
                            item['_dispatchClaim'] = claim['id']
                    if claim is None:
                        return
                    try:
                        self.app.send(sid, claim['text'], claim['attachments'], _dispatch_claim=claim['id'])
                        with self.app.lock:
                            self.queue.dispatched(claim['id'], self.app.get(sid).get('lastRunId'))
                    except ControlRestoreRequired:
                        self.queue.defer_unsubmitted(claim['id'])
                    except StaleTableReference:
                        self.queue.failed(claim['id'], reason='table_source_changed')
                    except (ValueError, OSError, RuntimeError):
                        self.queue.failed(claim['id'])
                    except Exception:
                        self.queue.failed(claim['id'])
                        raise
                    finally:
                        with self.app.lock:
                            self.app.get(sid).pop('_dispatchClaim', None)
            except ConnectionCapacityUnavailable:
                return

    @staticmethod
    def first_run(schedule, now=None):
        return scheduled_first_run(schedule, time.time() if now is None else now)

    @staticmethod
    def _check_followup_command(item, text, *, interrupting=False, has_attachments=False):
        """Keep the user's spelling on disk. Resolve it again at actual send."""
        if not checked_command_token(text):
            return
        bridge = item.get('bridge')
        process = getattr(bridge, 'process', None)
        connection = {}
        if bridge is not None and not bridge.closed and (process is None or process.poll() is None):
            # A commands_changed event may still be waiting for the app lock.
            state = getattr(bridge, 'connection_state', None)
            current = state() if callable(state) else item.get('connection')
            if isinstance(current, dict) and current.get('connected') is not False:
                connection = current
        reported = connection.get('reported')
        # An offline queue can wait for the next connection. Interrupting
        # useful work requires positive support from the current connection.
        if interrupting or (isinstance(reported, dict) and reported.get('commands') is True
                            and isinstance(connection.get('slashCommands'), list)):
            route_command(text, connection, has_attachments=has_attachments)

    @staticmethod
    def _try_followup_interrupt(bridge):
        if getattr(bridge, 'interrupt_ready', True) is False:
            return False
        guarded = getattr(bridge, 'interrupt_when_ready', None)
        if callable(guarded):
            return guarded() is not False
        bridge.interrupt()  # Compatibility for alternate/injected bridges.
        return True

    def _interrupt_for_followup(self, sid, item, before, row):
        """Share the composer/list stop-confirm-resume path without resending."""
        self.steering[sid] = {'created': time.monotonic(), 'requestId': row['id'],
            'phase': 'interrupting',
            'interrupted': {entry['id'] for entry in before['queue']
                            if entry['status'] in {'dispatching', 'submitted'}}}
        bridge = item.get('bridge')
        try:
            if bridge is None or bridge.closed:
                raise ValueError('현재 연결을 확인할 수 없습니다. 대기 요청은 보존했습니다.')
            if not self._try_followup_interrupt(bridge):
                self.steering[sid].update(phase='waiting_activity', text=row['text'],
                                          hasAttachments=bool(row['attachments']))
        except (ValueError, OSError, RuntimeError):
            self.steering.pop(sid, None)
            self.queue.pause(sid, 'stopped')
            raise

    def _apply_queued_now(self, sid, item, data):
        identifier, revision, client_id = data.get('requestId'), data.get('editRevision'), data.get('clientRequestId')
        row, replayed = self.queue.apply_now(sid, identifier, revision, client_id)
        if replayed:
            return {'ok': True, 'alreadyApplied': True, **self.snapshot(sid)}
        self.app._check_stopping(item)
        if (item.get('_dispatchClaim') or item.get('_connecting') or item.get('_modelUpdating')
                or item.get('_permissionUpdating') or getattr(item.get('bridge'), '_control_active', False)):
            raise ValueError('연결 또는 설정을 준비하고 있습니다. 잠시 뒤 다시 실행해 주세요.')
        before = self.queue.snapshot(sid)
        if before.get('tableResumeRequired'):
            raise ValueError('표 인용을 수정한 요청이 있어요. 대기 목록에서 이어 실행을 눌러 주세요.')
        if self.error or before.get('warning'):
            raise ValueError(self.error or before['warning'])
        if any(entry['status'] == 'needs_review' for entry in before['queue']):
            raise ValueError('전송 여부를 확인할 요청이 있습니다. 대화와 대기 목록을 먼저 확인해 주세요.')
        if (item.get('_controlRestore') or (item.get('verification') or {}).get('state') == 'needs-review'
                or before['reason'] in {'settings_changed', 'control_restore_required'}
                or any(self.context(item).get(key) != value for key, value in row['context'].items())):
            raise ValueError('업무의 결과와 실행 설정을 확인한 뒤 이어 실행해 주세요. 대기 요청은 보존했습니다.')
        running = item['state'] in {'starting', 'running', 'approval', 'question'}
        bridge = item.get('bridge')
        if running:
            if self.app.demo:
                raise ValueError('체험 모드에서는 현재 요청이 끝난 뒤 실행해 주세요.')
            if bridge is None or bridge.closed:
                raise ValueError('현재 연결을 확인할 수 없습니다. 대기 요청은 보존했습니다.')
        elif item['state'] in {'error', 'stopped'}:
            soft_stopped = (bridge is not None and getattr(bridge, 'stop_state', None) == 'stopped'
                            and not bridge.closed and not getattr(bridge, 'stopping', False))
            if bridge and getattr(bridge, 'cleanup_complete', False) is not True and not soft_stopped:
                raise ValueError('이전 연결의 종료를 확인한 뒤 실행해 주세요. 대기 요청은 보존했습니다.')
        elif item['state'] not in {'idle', 'done'}:
            raise ValueError('현재 작업 상태를 확인한 뒤 실행해 주세요.')
        # Validate the saved request before changing its priority or stopping work.
        self._check_followup_command(item, row['text'], interrupting=running, has_attachments=bool(row['attachments']))
        self.app.validate_session_attachments(item, row['attachments'])
        self.queue.apply_now(sid, identifier, revision, client_id, commit=True)
        if running:
            self._interrupt_for_followup(sid, item, before, row)
        else:
            self.queue.resume(sid)
            item['state'] = 'idle'
        return {'ok': True, **self.snapshot(sid)}

    def action(self, sid, data):
        action = data.get('action')
        if action in {'enqueue', 'steer', 'update', 'schedule', 'schedule_update'}:
            self.app.validate_table_sources(sid, data.get('text'))
        elif action == 'apply_now':
            entry = next((row for row in self.queue.snapshot(sid)['queue']
                          if row['id'] == data.get('requestId')), None)
            if entry:
                self.app.validate_table_sources(sid, entry['text'])
        with self.app.lock:
            item = self.app.require_work(sid)
            if item.get('_restarting'):
                raise ValueError('Claude 연결을 재시작하고 있습니다. 끝난 뒤 대기·예약 내용을 변경해 주세요.')
            action, identifier = data.get('action'), data.get('requestId')
            if action in {'enqueue', 'steer', 'apply_now', 'update', 'schedule', 'schedule_update', 'resume', 'schedule_resume'}:
                if not item.get('trusted'):
                    raise ValueError('업무 폴더를 다시 확인한 뒤 대기·예약을 실행해 주세요.')
            if action == 'apply_now':
                return self._apply_queued_now(sid, item, data)
            if sid in self.steering:
                raise ValueError('선택한 대기 요청으로 전환하고 있습니다. 잠시 기다려 주세요.')
            if action in {'enqueue', 'steer', 'update', 'schedule', 'schedule_update'}:
                paths = self.app.validate_session_attachments(item, data.get('attachments', []))
                text, context = data.get('text'), self.context(item)
                interrupting = action == 'steer' and item['state'] in {'starting', 'running', 'approval', 'question'}
                self._check_followup_command(item, text, interrupting=interrupting, has_attachments=bool(paths))
            if action in {'enqueue', 'steer'}:
                if action == 'steer' and self.app.demo:
                    raise ValueError('체험 모드에서는 끝나고 이어서 보내기를 사용해 주세요.')
                if item.get('_dispatchClaim') or item.get('_connecting') or item.get('_modelUpdating') or item.get('_permissionUpdating') or action == 'steer' and item.get('_observationPending'):
                    raise ValueError('연결을 준비하고 있습니다. 잠시 뒤 다시 보내 주세요.')
                if action == 'steer' and sid in self.steering:
                    raise ValueError('앞서 보낸 요청으로 전환하고 있습니다. 잠시 기다려 주세요.')
                before = self.queue.snapshot(sid)
                if action == 'steer' and before.get('tableResumeRequired'):
                    raise ValueError('표 인용을 수정한 요청이 있어요. 대기 목록에서 이어 실행을 눌러 주세요.')
                client_id = data.get('clientRequestId')
                if client_id is not None and (not isinstance(client_id, str) or not client_id or len(client_id) > 150):
                    raise ValueError('요청 식별자를 확인해 주세요.')
                healthy = (item['state'] in {'idle', 'done', 'starting', 'running', 'approval', 'question'}
                           and not item.get('_stopAdmission') and not item.get('_controlRestore')
                           and (item.get('verification') or {}).get('state') != 'needs-review'
                           and self.app.stop_state(item) not in {'stopping', 'failed', 'stopped'})
                row = self.queue.enqueue(sid, text, paths, context,
                    client_id=action + ':' + client_id if client_id else None,
                    clear_inactive_hold=action == 'enqueue' and healthy)
                # ACK retry must not interrupt the next task a second time.
                existing = any(entry['id'] == row['id'] for entry in before['queue'])
                if action == 'steer' and not existing and row['status'] == 'queued':
                    pending = [entry['id'] for entry in self.queue.snapshot(sid)['queue'] if entry['status'] == 'queued']
                    self.queue.reorder(sid, [row['id'], *(key for key in pending if key != row['id'])])
                    if interrupting:
                        self._interrupt_for_followup(sid, item, before, row)
            elif action == 'update':
                self.queue.edit(sid, identifier, text, paths, context)
            elif action == 'cancel':
                self.queue.cancel(sid, identifier)
            elif action == 'reorder':
                self.queue.reorder(sid, data.get('order'))
            elif action == 'resume':
                self.app._check_stopping(item)
                # Explicit re-confirmation adopts only app-selected controls.
                current = self.queue.snapshot(sid)
                if any(row.get('reason') == 'table_source_changed' for row in current['queue']):
                    raise ValueError('최신 표에서 대기 요청의 행을 다시 선택하거나 해당 요청을 취소해 주세요.')
                if item.get('_controlRestore'):
                    raise ValueError('모델·Effort·승인 설정을 먼저 확인해 주세요. 대기 요청은 아직 보내지 않았습니다.')
                if current['reason'] in {'settings_changed', 'control_restore_required'}:
                    self.queue.confirm_context(sid, self.context(item))
                if item['state'] in {'error', 'stopped'}:
                    bridge = item.get('bridge')
                    restored = (current['reason'] == 'control_restore_required' and bridge is not None
                                and not bridge.closed and not getattr(bridge, 'stopping', False))
                    soft_stopped = (bridge is not None and getattr(bridge, 'stop_state', None) == 'stopped'
                                    and not bridge.closed and not getattr(bridge, 'stopping', False))
                    if bridge and getattr(bridge, 'cleanup_complete', False) is not True and not (restored or soft_stopped):
                        raise ValueError('이전 연결의 종료를 확인한 뒤 이어 실행해 주세요.')
                    item['state'] = 'idle'
                self.queue.resume(sid, reviewed_tables=True)
            elif action in {'schedule', 'schedule_update'}:
                schedule = data.get('schedule')
                if not isinstance(schedule, dict):
                    raise ValueError('예약 내용을 확인해 주세요.')
                values = dict(kind=schedule.get('kind'), run_at=self.first_run(schedule, self.queue.clock()), time=schedule.get('time'),
                              weekdays=schedule.get('weekdays'), context=context,
                              day_of_month=schedule.get('dayOfMonth'), interval_minutes=schedule.get('intervalMinutes'),
                              start_time=schedule.get('startTime'), end_time=schedule.get('endTime'))
                if action == 'schedule':
                    self.queue.add_schedule(sid, text, paths, **values, client_id=data.get('clientRequestId'))
                else:
                    self.queue.update_schedule(sid, identifier, text, paths, **values, enabled=schedule.get('enabled'))
            elif action == 'schedule_cancel':
                self.queue.cancel_schedule(sid, identifier)
            elif action in {'schedule_pause', 'schedule_resume'}:
                self.queue.set_schedule_enabled(sid, identifier, action == 'schedule_resume')
            else:
                raise ValueError('대기·예약 작업을 확인해 주세요.')
            self.request_retention()
            return {'ok': True, **self.snapshot(sid)}
