"""One dedicated WebView2 window, owned by this server through private pipes."""
from __future__ import annotations

from collections import deque
import json
import os
from pathlib import Path
import queue
import re
import subprocess
import threading
import time
import unicodedata

from .ui_health import NATIVE_EVENTS, native_failure_fields
from .attention import DEFAULT_REQUEST_SUMMARY, clean_summary
from .input_compatibility import environment_override, input_environment


class DesktopError(OSError):
    def __init__(self, code=47, *, diagnostic=None):
        self.code = code if code in (46, 47) else 47
        self.diagnostic = native_failure_fields(diagnostic or {})
        message = ('WebView2 Runtime을 찾지 못했습니다. PC의 실행 조건을 확인해 주세요.' if self.code == 46
                   else '전용 앱 창을 준비하지 못했습니다. 화면 표시 호환성, 앱 파일 또는 WebView2 실행 환경을 확인해 주세요.')
        if self.code == 47 and self.diagnostic.get('stage') == 'controller_creation':
            message = 'WebView2 화면을 만들지 못했습니다. 화면 표시(DPI) 호환성이나 WebView2 실행 상태를 확인해 주세요.'
        if self.diagnostic.get('hresultHex'):
            message += ' 진단: ' + self.diagnostic['hresultHex']
        super().__init__(message)


def desktop_executable():
    root = Path(__file__).resolve().parents[1]
    bundled = root / 'desktop/Workspace.Desktop.exe'
    if bundled.is_file():
        return bundled.resolve()
    # Explicit source checkout build, never a different installation or PATH.
    return (root / 'build/desktop-host/Workspace.Desktop.exe').resolve()


def desktop_environment(profile, source=None):
    """Bind only this host's WebView data to its app-owned profile."""
    # WebView2 environment variables can override CreateAsync's profile argument.
    # Windows names are case-insensitive; do not retain a second spelling or
    # change the parent environment, runtime selection, or other WebView options.
    source = os.environ if source is None else source
    child = {key: value for key, value in source.items()
             if key.upper() != 'WEBVIEW2_USER_DATA_FOLDER'}
    child['WEBVIEW2_USER_DATA_FOLDER'] = str(profile)
    return child


class DesktopHost:
    def __init__(self, notifier, url, state, *, background=False, on_close=None, popen=subprocess.Popen,
                 on_event=None, admin_api_bridge=False, appearance='light', host_input_processing=None):
        if not isinstance(appearance, str) or appearance not in {'light', 'dark', 'system'}:
            raise ValueError('Invalid appearance')
        if host_input_processing is not None and type(host_input_processing) is not bool:
            raise ValueError('Invalid host input processing choice')
        self.notifier, self.url = notifier, url
        self.profile = str((Path(state).resolve() / 'webview2').resolve())
        self.background, self.on_close, self.popen = background, on_close, popen
        self.lock = threading.RLock()
        self._shutdown_delivery_lock = threading.Lock()
        self._shutdown_delivery = None
        self.process = None
        self.admin_api_bridge = admin_api_bridge
        # A process-local trial switch still takes precedence over the app-owned
        # startup choice. Saving a preference cannot mutate this controller.
        override = environment_override()
        self.host_input_processing = (override if override is not None else
                                      host_input_processing if host_input_processing is not None else False)
        self._input_evidence = None
        self.on_input_stalled = None
        self._stall_reported = False
        # Only an acknowledged, verified replacement may publish new evidence.
        self._input_evidence_invalidated = False
        self.appearance = appearance
        self.reader = None
        self.responses = queue.Queue(maxsize=32)
        self.closed = False
        self.sequence = 0
        self.presentation = {'mode': 'desktop', 'engine': 'WebView2'}
        self.last_event = None
        self.on_event = on_event
        self.window_handle = None
        self._diagnostic_condition = threading.Condition()
        self._diagnostic_rows = deque(maxlen=64)
        self._diagnostic_worker = None
        self._diagnostics_closed = False
        # The reader must never wait for the command lock while the caller waits
        # for its acknowledgement. Only one visible card/callback is retained.
        self.notification_lock = threading.Lock()
        self._notification_capable = False
        self._notification = None

    @property
    def notification_available(self):
        with self.notification_lock:
            return bool(not self.closed and self._notification_capable
                        and self.process is not None and self.process.poll() is None
                        and self.reader is not None and self.reader.is_alive())

    def input_compatibility_state(self):
        # Do not wait on open()'s command lock from an HTTP/bootstrap request.
        # Publish one immutable evidence object only after ready was validated.
        process, reader, evidence = self.process, self.reader, self._input_evidence
        if (self._input_evidence_invalidated or self.closed or process is None or reader is None or not reader.is_alive()
                or process.poll() is not None or not evidence or evidence['pid'] != process.pid
                or self.process is not process):
            return {'ready': False, 'applied': None, 'profileVerified': None, 'environment': {}}
        return {'ready': True, 'applied': evidence['applied'],
                'profileVerified': evidence['profileVerified'], 'environment': dict(evidence['environment'])}

    def _clear_notification(self, process):
        with self.notification_lock:
            if self._notification and self._notification[0] is process:
                self._notification = None
            if self.process is process:
                self._notification_capable = False

    def _notification_event(self, process, event):
        with self.notification_lock:
            pending = self._notification
            if (self.closed or process is not self.process or not pending
                    or pending[0] is not process or event.get('notificationId') != pending[1]):
                return
            self._notification = None
        if event.get('type') == 'notification_opened':
            def opened():
                # A delayed click from a retired host must not reopen the app.
                if self.closed or self.process is not process:
                    return
                try:
                    pending[2]()
                except Exception:
                    pass  # Notification navigation must not stop IPC delivery.
            threading.Thread(target=opened, name='workspace-notification-open', daemon=True).start()

    def _diagnostic(self, process, event):
        if (self.on_event and process is self.process and isinstance(event, dict)
                and isinstance(event.get('type'), str) and event['type'] in NATIVE_EVENTS):
            try:
                row = {**{key: event[key] for key in ('type', 'hwnd', 'runtime', 'code') if key in event},
                       **native_failure_fields(event),
                       'pid': process.pid,
                       **({'hwnd': self.window_handle} if self.window_handle else {})}
                with self._diagnostic_condition:
                    if self._diagnostics_closed:
                        return
                    # Retain only the latest bounded history during slow storage.
                    # The IPC reader and command caller never execute callbacks.
                    self._diagnostic_rows.append(row)
                    if self._diagnostic_worker is None:
                        worker = threading.Thread(target=self._deliver_diagnostics,
                            name='workspace-desktop-diagnostics', daemon=True)
                        worker.start()
                        self._diagnostic_worker = worker
                    self._diagnostic_condition.notify()
            except Exception:
                pass

    def _deliver_diagnostics(self):
        while True:
            with self._diagnostic_condition:
                while not self._diagnostic_rows and not self._diagnostics_closed:
                    self._diagnostic_condition.wait()
                if self._diagnostics_closed:
                    return
                row = self._diagnostic_rows.popleft()
            try:
                if self.on_event:
                    self.on_event(row)
            except Exception:
                pass  # Diagnostics must never stop command acknowledgements.

    def _stop_diagnostics(self):
        with self._diagnostic_condition:
            self._diagnostics_closed = True
            self._diagnostic_rows.clear()
            self._diagnostic_condition.notify_all()
        # A filesystem call cannot be cancelled safely. One in-flight daemon
        # callback may finish later; shutdown never waits on diagnostic storage.

    def _read(self, process, responses):
        try:
            while True:
                line = process.stdout.readline(16385)
                if not line or len(line) > 16384:
                    break
                event = json.loads(line)
                if not isinstance(event, dict):
                    break
                kind = event.get('type')
                # Queue technical diagnostics before waking open(): an error
                # makes the caller dispose the host immediately.
                if process is self.process:
                    if kind in {'process_failed', 'navigation_failed', 'error'}:
                        self._input_evidence_invalidated = True
                        self._input_evidence = None
                    self.last_event = kind
                    self._diagnostic(process, event)
                if kind in {'ready', 'ack', 'error'}:
                    responses.put_nowait(event)
                elif kind in {'notification_opened', 'notification_dismissed'}:
                    self._notification_event(process, event)
                elif (kind == 'input_stalled' and process is self.process and self.on_input_stalled
                      and not self._stall_reported and not self.closed):
                    self._stall_reported = True
                    threading.Thread(target=self.on_input_stalled, name='workspace-input-recovery', daemon=True).start()
                elif kind == 'close_requested' and self.on_close and not self.closed:
                    threading.Thread(target=self.on_close, name='workspace-desktop-close', daemon=True).start()
        except (OSError, ValueError, queue.Full):
            pass
        finally:
            if process is self.process:
                self._input_evidence = None
            self._diagnostic(process, {'type': 'exited'})
            self._clear_notification(process)
            try:
                responses.put_nowait({'type': 'exited'})
            except queue.Full:
                pass

    def _write(self, value):
        self.process.stdin.write(json.dumps(value, ensure_ascii=True) + '\n')
        self.process.stdin.flush()

    def _command(self, command, **payload):
        self.sequence += 1
        sequence = self.sequence
        self._write({**payload, 'command': command, 'id': sequence})
        deadline = time.monotonic() + (25 if command == 'recover_input' else 5)
        while time.monotonic() < deadline:
            event = self.responses.get(timeout=max(.01, deadline - time.monotonic()))
            if event.get('type') == 'exited':
                raise DesktopError()
            if event.get('type') == 'ack' and event.get('id') == sequence:
                if event.get('ok') is not True:
                    raise DesktopError()
                return event
        raise DesktopError()

    def watch_input(self):
        # Opening a dialog must never queue behind a long recovery or shutdown.
        if self._stall_reported or not self.lock.acquire(blocking=False):
            return False
        try:
            if not self.input_compatibility_state()['ready']:
                return False
            return self._command('watch_input').get('watching') is True
        except (OSError, ValueError, queue.Empty):
            return False
        finally:
            self.lock.release()

    def recover_input(self, target, expected_pid, *, automatic=False):
        if type(target) is not bool or not self.lock.acquire(blocking=False):
            return False
        try:
            process = self.process
            if (not process or process.pid != expected_pid or
                    self.input_compatibility_state().get('profileVerified') is not True):
                return False
            try:
                event = self._command('recover_input', hostInputProcessing=target, automatic=automatic)
            except (OSError, ValueError, queue.Empty):
                self._input_evidence = None
                return False
            if event.get('replaced') is not True:
                return False
            if (process is not self.process or process.poll() is not None or self._input_evidence_invalidated
                    or event.get('hostInputProcessing') is not target or event.get('userDataFolderVerified') is not True
                    or event.get('pid') != expected_pid or event.get('runtime') != self.presentation.get('runtime')):
                self._input_evidence = None
                return False
            self.host_input_processing = target
            self.presentation['inputRouting'] = 'host' if target else 'default'
            self._input_evidence = {'pid': expected_pid, 'applied': target, 'profileVerified': True,
                                    'environment': input_environment(event.get('inputEnvironment'))}
            return True
        finally:
            self.lock.release()

    def confirm_shutdown(self, confirmation_id):
        """Show the app's quit dialog; True acknowledges display, never consent."""
        if not isinstance(confirmation_id, str) or not re.fullmatch(r'[0-9a-f]{32}', confirmation_id):
            return False
        with self.lock:
            # A missing/unready window must never imply approval or start a new
            # host. The server retains its work and discards this challenge.
            if (self.closed or self.process is None or self.process.poll() is not None
                    or self.reader is None or not self.reader.is_alive()):
                return False
            try:
                reply = self._command('confirm_shutdown', confirmationId=confirmation_id)
                return reply.get('confirmationShown') is True
            except (OSError, ValueError, queue.Empty):
                return False

    def shutdown_after_confirmation(self, confirmation_id, *, timeout=5):
        """Request draft-safe shutdown after native consent, never force close.

        A pipe flush or another host command can outlive its ACK timeout. Keep
        at most one delivery worker so the tray caller can still report failure.
        The server must revoke the one-use confirmation on False; a command
        that was already written can arrive late and must not authorize exit.
        """
        if not isinstance(confirmation_id, str) or not re.fullmatch(r'[0-9a-f]{32}', confirmation_id):
            return False
        finished, cancelled = threading.Event(), threading.Event()
        result = []
        def deliver():
            try:
                with self.lock:
                    if (cancelled.is_set() or self.closed or self.process is None
                            or self.process.poll() is not None or self.reader is None
                            or not self.reader.is_alive()):
                        return
                    reply = self._command('shutdown_after_confirmation', confirmationId=confirmation_id)
                    result.append(reply.get('shutdownRequested') is True)
            except (OSError, ValueError, queue.Empty):
                pass
            finally:
                finished.set()
        with self._shutdown_delivery_lock:
            if self._shutdown_delivery is not None and self._shutdown_delivery.is_alive():
                return False
            worker = threading.Thread(target=deliver, name='workspace-desktop-shutdown', daemon=True)
            self._shutdown_delivery = worker
            worker.start()
        if not finished.wait(timeout):
            cancelled.set()
            return False
        return bool(result and result[0] is True)

    def set_appearance(self, theme):
        """Update the owned host only; an unopened/retired host is never started."""
        if not isinstance(theme, str) or theme not in {'light', 'dark', 'system'}:
            raise ValueError('Invalid appearance')
        with self.lock:
            self.appearance = theme
            if (self.closed or self.process is None or self.process.poll() is not None
                    or self.reader is None or not self.reader.is_alive()):
                return False
            try:
                return self._command('theme', theme=theme).get('theme') == theme
            except (OSError, ValueError, queue.Empty):
                return False

    def notify(self, *, title, message, kind, notification_id, on_click, summary='', background_state=''):
        """Offer a card: 'busy' is deferred; None alone permits tray fallback."""
        if (not isinstance(notification_id, str) or not re.fullmatch(r'[0-9a-f]{64}', notification_id)
                or not isinstance(kind, str) or kind not in {'completed', 'attention', 'error'}
                or not isinstance(title, str) or not isinstance(message, str) or not callable(on_click)
                or not isinstance(background_state, str)
                or background_state and {'completed': 'completed', 'error': 'error', 'cancelled': 'error'}.get(background_state) != kind):
            return False
        def clean(value, limit):
            return ''.join(' ' if unicodedata.category(char).startswith('C') else char
                           for char in value).strip()[:limit]
        with self.lock:
            if not self.notification_available:
                return None
            process = self.process
            pending = (process, notification_id, on_click)
            with self.notification_lock:
                if self._notification is not None:
                    return 'busy'
                self._notification = pending
            try:
                reply = self._command('notify', notificationId=notification_id, kind=kind,
                                      title=clean(title, 100), message=clean(message, 255),
                                      summary=clean_summary(summary, '백그라운드 작업') if background_state else
                                      clean_summary(summary, DEFAULT_REQUEST_SUMMARY) if kind == 'attention' else '',
                                      **({'backgroundState': background_state} if background_state else {}))
                accepted = reply.get('notificationAccepted') is True
                reason = reply.get('notificationReason')
            except (OSError, ValueError, queue.Empty):
                # The card may already be visible after an acknowledgement was
                # lost. Do not cause a second Windows balloon in that case.
                accepted = False
                reason = None
            if not accepted:
                with self.notification_lock:
                    if self._notification is pending:
                        self._notification = None
                if reason == 'unavailable':
                    return None  # The native host confirms no card was shown.
                if reason == 'busy':
                    return 'busy'
            return accepted

    def open(self):
        with self.lock:
            if self.closed:
                raise DesktopError()
            if self.process is not None and self.process.poll() is None:
                try:
                    self._command('activate')
                    self._diagnostic(self.process, {'type': 'activated'})
                    return {'ok': True, 'action': 'activated', **self.presentation}
                except (OSError, ValueError, queue.Empty) as exc:
                    # A live but unresponsive window must not create a duplicate.
                    raise DesktopError() from exc
            self._dispose()
            executable = desktop_executable()
            if os.name != 'nt' or not executable.is_file():
                raise DesktopError()
            try:
                self.responses = queue.Queue(maxsize=32)
                self.process = self.popen([str(executable)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL, text=True, encoding='utf-8', bufsize=1,
                    creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0), cwd=str(executable.parent),
                    env=desktop_environment(self.profile))
                self.reader = threading.Thread(target=self._read, args=(self.process, self.responses),
                                               name='workspace-desktop-events', daemon=True)
                self.reader.start()
                self._write({'url': self.url, 'profile': self.profile, 'background': self.background,
                             'adminApiBridge': self.admin_api_bridge, 'theme': self.appearance,
                             'hostInputProcessing': self.host_input_processing})
                ready = self.responses.get(timeout=30)
                if ready.get('type') != 'ready' or ready.get('pid') != self.process.pid:
                    raise DesktopError(ready.get('code', 47), diagnostic=ready)
                applied = ready.get('hostInputProcessing', False)
                if type(applied) is not bool:
                    raise DesktopError()
                environment = input_environment(ready.get('inputEnvironment'))
                if applied != self.host_input_processing or ready.get('inputRoutingFallback') is not None:
                    # Comparisons are strict. Older hosts may omit the field only
                    # on the default route; no fallback is requested or accepted.
                    raise DesktopError()
                if 'userDataFolderVerified' in ready and ready['userDataFolderVerified'] is not True:
                    # A legacy host may omit this evidence. Never turn omission,
                    # a string or a numeric value into a verified profile claim.
                    raise DesktopError()
                hwnd = ready.get('hwnd')
                if not isinstance(hwnd, int) or hwnd <= 0:
                    raise DesktopError()
                if not self.notifier.bind_owned(hwnd, self.process.pid, apply_theme=False):
                    raise DesktopError()
                self.window_handle = hwnd
                self.presentation['runtime'] = str(ready.get('runtime', ''))[:100]
                self.presentation['inputRouting'] = 'host' if applied else 'default'
                self.presentation['userDataFolderVerified'] = ready.get('userDataFolderVerified')
                # Facts are optional for legacy hosts. A mismatched loaded
                # Runtime cannot authorize a new persistent input selection.
                if environment['runtimeVersion'] != ready.get('runtime'):
                    environment['runtimeVersion'] = None
                self._input_evidence = None if self._input_evidence_invalidated else {
                    'pid': self.process.pid,
                    # Legacy omission is startup-compatible, not proof of a
                    # particular current route for the preference UI.
                    'applied': ready.get('hostInputProcessing'),
                    'profileVerified': ready.get('userDataFolderVerified'),
                    'environment': environment,
                }
                with self.notification_lock:
                    self._notification_capable = ready.get('notificationCards') is True
                return {'ok': True, 'action': 'opened', **self.presentation}
            except (OSError, ValueError, queue.Empty) as exc:
                self._dispose()
                if isinstance(exc, DesktopError):
                    raise
                raise DesktopError() from exc

    def _dispose(self):
        self._input_evidence = None
        process, reader = self.process, self.reader
        with self.notification_lock:
            self._notification_capable = False
            self._notification = None
        self.process, self.reader = None, None
        self.window_handle = None
        if process is not None:
            try:
                if process.poll() is None:
                    process.stdin.write('{"command":"close","id":0}\n')
                    process.stdin.flush()
            except (OSError, ValueError):
                pass
            try:
                process.stdin.close()  # EOF closes this host when the server exits.
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.terminate()  # Only the exact owned subprocess, no PID search.
                process.wait(timeout=5)
            except (OSError, ValueError):
                pass
            if reader is not None and reader is not threading.current_thread():
                reader.join(timeout=2)
            process.stdout.close()

    def close(self):
        with self.lock:
            self.closed = True
            try:
                self._dispose()
            finally:
                self._stop_diagnostics()
