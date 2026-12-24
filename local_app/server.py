"""Loopback-only UI server. All operational endpoints require a per-run capability."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from copy import deepcopy
import hmac
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import re
import unicodedata
from pathlib import Path
import secrets
import select
import socket
import subprocess
import threading
import time
from urllib.parse import parse_qs, unquote, urlsplit
import uuid
import webbrowser

from .bridge import BridgeError, ClaudeSession, CONTROL_TIMEOUT, ControlRestoreRequired, HIDDEN, probe_cli, probe_discovered_cli, resolve_cli, runtime_context
from .claude_inventory import ClaudeInventory
from .context_usage import models_match, normalize_snapshot as context_snapshot, usage_snapshot
from .claude_shell import CHOICES as SHELL_CHOICES, ShellPreference, checked_paths, installed_shell, selected_command
from .claude_shell import check_model_response, runtime_key
from .history import HistoryStore, current_compaction, MAX_ARTIFACTS, MAX_SESSIONS, MAX_STORED_SESSIONS, last_activity_at, normalize_result_receipt, normalize_run_timing, retain_run_timings, safe
from .event_recovery import display_streams, needs_recovery, reset_display, snapshot_recovery, track_display_event, trim_events
from .workspace_preferences import WorkspacePreferences
from . import workspace_recovery
from .conversation_fork import public_branch
from .build_identity import BUILD_ID
from .session_order import SessionOrder
from .session_groups import SessionGroups, GroupRevisionConflict
from .session_visibility import SessionVisibility
from .artifacts import Snapshot, available_artifacts, changes, linked, snapshot, list_materials, workspace_write_name
from .file_preview import MAX_TABLE_BYTES, build_preview, source_preview_allowed
from .file_diff import FileDiffStore
from .result_file_access import ResultFileAccessStore
from .work_titles import WorkTitles
from .capabilities import catalog
from .completions import (CompletionDiscovery, REFERENCE_FILE_TYPES, command_aliases,
                          checked_command_token, excluded_command, route_command, workspace_commands)
from .picker_protocol import read_result as read_picker_result
from .picker_channel import private_picker_directory
from .windows_paths import desktop_folder, workspace_path, DESKTOP_UNAVAILABLE
from .windows_process import powershell_path
from .owned_process import run_owned, CancelledError
from .extensions import ExtensionHost, ExtensionError, UI_CSP
from .attention import AttentionNotifier, snapshot as attention_snapshot
from .background_tasks import normalize_snapshot as normalize_background_tasks
from .attachments import AttachmentStore, UploadReader, MAX_UPLOAD, attachment_policy
from .drafts import DraftStore, StaleTableReference, MAX_REQUEST as MAX_DRAFT_REQUEST
from .app_dispatch import DispatchController
from .progress_log import ProgressStore
from .idle_connections import MAX_CONNECTIONS, with_connection_slot, occupies_slot
from .plain_chat import ChatSpaces, CHAT_PROFILE
from .chat_attachments import prepare_chat_content, chat_attachment_policy, validate_chat_file

ASSETS = Path(__file__).parent / "web"
SAFE_FILES = REFERENCE_FILE_TYPES
MAX_BODY = 256 * 1024
WORKSPACE_VERSION = "0.23.56"
from .execution_mode import EXECUTION_MODE_PROTOCOL
MANUAL_FILENAME = "WORKSPACE_USER_GUIDE.html"
STORY_FILENAME = "AX_WORKSPACE_STORY.html"
MANUAL_CSP = (
    "default-src 'none'; script-src 'none'; style-src 'unsafe-inline'; font-src data:; "
    "img-src 'none'; connect-src 'none'; object-src 'none'; base-uri 'none'; "
    "frame-ancestors 'none'; form-action 'none'"
)
# Closed URL aliases only: legacy documents need not exist on disk.
MANUAL_ALIASES = {
    '/manual/Company-Agent-사용자-안내서.html': '',
    '/manual/handbook': '#handbook',
    '/manual/onboarding': '#onboarding',
    '/manual/usage': '#usage',
    '/manual/commands': '#commands',
    '/manual/Company-Agent-Guide.html': '',
    '/manual/Company-Agent-Handbook.html': '#handbook',
    '/manual/Company-Agent-Onboarding.html': '#onboarding',
    '/manual/Claude-Code-필수-사용법.html': '#commands',
    '/manual/First-Work.html': '#onboarding',
    '/manual/first-work.html': '#onboarding',
}


def workspace_window_handle():
    """Capture only the foreground Workspace window at the user's picker click.

    A background Python process is not a suitable native dialog owner. Do not
    search for or activate arbitrary browser windows if the user has switched.
    HWND is pointer-sized, including on 64-bit Windows.
    """
    if os.name != "nt":
        return 0
    try:
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.GetForegroundWindow.argtypes = []
        user32.GetForegroundWindow.restype = wintypes.HWND
        user32.IsWindowVisible.argtypes = [wintypes.HWND]
        user32.IsWindowVisible.restype = wintypes.BOOL
        user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        user32.GetWindowTextW.restype = ctypes.c_int
        handle = user32.GetForegroundWindow()
        if not handle or not user32.IsWindowVisible(handle):
            return 0
        title = ctypes.create_unicode_buffer(512)
        if not user32.GetWindowTextW(handle, title, len(title)):
            return 0
        if not title.value.startswith(("AX Workspace", "Company Workspace")):
            return 0
        return int(handle)
    except (OSError, AttributeError, ValueError):
        return 0


def folder(value):
    path = Path(value).expanduser().resolve(strict=True)
    if not path.is_dir():
        raise ValueError("작업 폴더를 선택해 주세요.")
    return path


def workspace_folder(item):
    """A saved canonical root must not silently follow a replacement junction."""
    path = Path(item['workspace']).absolute()
    try:
        if path.resolve(strict=True) != path or any(linked(part) for part in (path, *path.parents)):
            raise ValueError('업무 폴더의 실제 위치가 바뀌었습니다. 새 업무에서 폴더를 다시 선택해 주세요.')
        return folder(path)
    except FileNotFoundError as exc:
        raise BridgeError('workspace_missing', '업무 폴더를 찾을 수 없습니다. 다른 폴더를 연결하거나 원래 위치에 빈 폴더를 만들 수 있습니다.',
                          '업무 폴더 다시 연결') from exc
    except OSError as exc:
        raise ValueError('업무 폴더를 찾을 수 없습니다. 폴더 위치와 접근 권한을 확인해 주세요.') from exc


SHUTDOWN_DRAIN_TIMEOUT = 5.0


class ExternalResultAccessRequired(ValueError):
    code = 'external_result_confirmation_required'

    def __init__(self, result_file):
        super().__init__('작업 폴더 밖의 결과 파일입니다. 이 업무에서 열 파일을 확인해 주세요.')
        self.result_file = result_file


def reply_file_run(item, root, path):
    """Find a displayed assistant file link, never infer that the model wrote it.

    This only makes an exact file eligible for a user confirmation. Code,
    user messages and arbitrary paths cannot silently expand file access.
    """
    budget = 500_000
    inline = re.compile(r'(`+)([^\n]*?)\1|(!?)\[([^\[\]\n]{0,4096})\]\((<[^>\n]{1,4096}>|[^)\n]{1,4096})\)')
    for message in reversed(item.get('messages', [])[-150:]):
        if not isinstance(message, dict) or message.get('role') != 'assistant':
            continue
        source = message.get('text')
        if not isinstance(source, str) or budget <= 0:
            continue
        source = source[:min(100_000, budget)]
        budget -= len(source)
        fence = None
        for line in source.splitlines():
            marker = re.match(r'^\s*(`{3,}|~{3,})(.*)$', line)
            if fence:
                if re.fullmatch(r'\s*' + re.escape(fence[0]) + '{' + str(len(fence)) + r',}\s*', line):
                    fence = None
                continue
            if marker:
                fence = marker.group(1)
                continue
            if len(line) > 12_000:
                continue
            for match in inline.finditer(line):
                raw = match.group(5)
                if raw is None:
                    continue
                raw = raw.strip()
                if raw.startswith('<') and raw.endswith('>'):
                    raw = raw[1:-1].strip()
                if (not raw or len(raw) > 4096 or raw.replace('\\', '/').startswith('//')
                        or re.match(r'^[a-zA-Z][a-zA-Z0-9+.-]*:', raw) and not re.match(r'^[a-zA-Z]:[\\/]', raw)):
                    continue
                candidate = Path(raw)
                if '..' in candidate.parts:
                    continue
                if not candidate.is_absolute():
                    candidate = root / candidate
                if candidate == path:
                    run_id = message.get('runId')
                    return (run_id if isinstance(run_id, str) and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}', run_id)
                            else 'reply-' + hashlib.sha256(source.encode('utf-8')).hexdigest()[:32])
    return None


class LocalApp:
    def __init__(self, state: Path, command=None, info=None, demo=False, *, managed_workspace_root=None, execution_mode='normal'):
        state = state.absolute()
        self.state = state
        self.state.mkdir(parents=True, exist_ok=True)
        from .appearance import Appearance
        from .layout_preferences import LayoutPreferences
        from .input_compatibility import InputCompatibility
        from .managed_launcher import entry_details
        self.appearance = Appearance(state)
        self.layout_preferences = LayoutPreferences(state)
        self.input_compatibility = InputCompatibility(state)
        self._input_recovery_lock = threading.Lock()
        self._auto_input_attempted = False
        self.extensions = ExtensionHost(state)
        from .extension_tasks import ExtensionTasks
        self.extension_tasks = ExtensionTasks(self)
        from .llm_usage import UsageService
        self.llm_usage = UsageService(demo=demo or os.environ.get("LLMOPS_DEMO") == "1")
        self.launcher_details = entry_details(WORKSPACE_VERSION)
        self.token = secrets.token_urlsafe(32)
        from .ui_health import UiHealthLog
        self.ui_health = UiHealthLog(state, WORKSPACE_VERSION)
        self.lock = threading.RLock()
        from .history_read_window import HistoryReadWindow
        self._history_reads = HistoryReadWindow()
        from .project_preview import ProjectPreviewManager
        self.project_previews = ProjectPreviewManager()
        self._external_sync_probe_cache = {}
        from .execution_mode import checked_mode
        self.execution_mode = checked_mode(execution_mode)
        self._execution_peer = None
        self._execution_peer_lock = threading.Lock()
        self._lifecycle = threading.Condition()
        self._active_operations = 0
        self._active_observations = 0
        self._shell_check_running = False
        self._shell_response_probe = None
        self._shutdown_state = 'running'
        self._shutdown_issues = []
        self._close_lock = threading.Lock()
        self._quit_confirmation = None
        self._native_quit_lock = threading.Lock()
        self.sessions = {}
        self.command, self.info, self.demo = command, info or {}, demo
        self._injected_command = command is not None
        self.notifier = AttentionNotifier(enabled=not demo and not self._injected_command)
        self.tray = None
        self._open_window_callback = None
        self._desktop_window = None
        self._navigation = None
        self._viewed_session = None
        self._viewed_until = 0
        self.attachment_store = AttachmentStore(state)
        self.chat_spaces = ChatSpaces(state)
        self._chat_io = {}
        self.drafts = DraftStore(state)
        self.work_titles = WorkTitles(self.pending_work_title, self.apply_work_title)
        self.file_diffs = FileDiffStore(state / 'file-changes')
        self.result_file_access = ResultFileAccessStore(state / 'result-file-access')
        self.progress_logs = ProgressStore(state / 'progress')
        self.error = None
        self.launch_diagnostic = None
        self.workspace_location_error = None
        self.managed_workspace_root = None
        self.default_workspace = None
        if managed_workspace_root is not None or demo:
            # Tests and demo never create a task on the interactive Desktop.
            self.managed_workspace_root = Path(managed_workspace_root or self.state / 'workspaces').absolute()
            self.default_workspace = self.state.absolute()
        else:
            try:
                self.default_workspace = desktop_folder()
                self.managed_workspace_root = self.default_workspace / 'Company Workspace'
            except ValueError:
                self.workspace_location_error = DESKTOP_UNAVAILABLE
        self._isolated_workspace_root = managed_workspace_root is not None or demo
        self.reconnect_lock = threading.Lock()
        self.dialog_lock = threading.Lock()
        self._picker_cancel = threading.Event()
        self._handoff_jobs = {}
        self._side_question = None
        self._answer_branch_previews = {}
        self._recovery_handoff_previews = {}
        self._recovery_handoff_cancelled = {}
        self.shell_preference = ShellPreference(state)
        self._npm_profile_hint = {}
        config_dir = self.shell_preference.config_dir if command is None and not demo else ''
        self.inventory_client = ClaudeInventory(config=config_dir or None)
        if command is None and not demo:
            try:
                paths = self._saved_shell_paths()
                if self.shell_preference.choice == 'default' and not paths:
                    self.command = resolve_cli()
                    self.command, self.info = probe_discovered_cli(self.command, profile_hint=self._npm_profile_hint)
                else:
                    self.command, self.info, _ = self._probe_shell(self.shell_preference.choice, **paths)
                    self.inventory_client = ClaudeInventory(config=runtime_context(self.command)['configRoot'])
            except (ValueError, OSError, subprocess.SubprocessError) as exc:
                self.error = str(exc)
                self.launch_diagnostic = getattr(exc, 'diagnostic', None)
        self.completion_discovery = CompletionDiscovery(self.inventory_client)
        self._load()
        from .customizations import Customizations
        self.customizations = Customizations(self.inventory_client.config, self.command or [], self.info)
        self.dispatch = DispatchController(self)
        from .desktop_notifications import DesktopNotifications
        self.desktop = DesktopNotifications(state, notify=self._notify_desktop,
            is_foreground=self._viewing_task, on_open=self.open_task)
        # Only an explicit --no-browser launch may omit a screen draft ACK.
        # A test/browser client with no native host is not proof of no drafts.
        self._upgrade_headless = False
        from .upgrade_handoff import UpgradeHandoff
        self.upgrade = UpgradeHandoff(self, WORKSPACE_VERSION)
        from .app_updates import UpdateManager
        from .release_history import HistoryManager
        from .update_source import load_source
        bundle_root = Path(__file__).resolve().parents[1]
        from .registration import RegistrationManager
        self.registration = RegistrationManager(state, WORKSPACE_VERSION, application_root=bundle_root,
                                                demo=demo or self._injected_command)
        update_source = load_source(bundle_root)
        self.app_updates = UpdateManager(state, WORKSPACE_VERSION,
            demo=demo or self._injected_command, installer=self._install_app_update,
            handoff_status=lambda: self.upgrade.status(),
            source=update_source)
        self.release_history = HistoryManager(state, WORKSPACE_VERSION, bundle_root=bundle_root,
            source=update_source, demo=demo or self._injected_command)
        self.update_warning = None
        self.retry_chat_cleanup()
        self.retry_archived_cleanup()

    def _install_app_update(self, version, package_bytes, sha256, *, cancel=None, launcher_bytes=None):
        from .update_install import stage_and_launch
        # Shutdown closes admission before an updater can launch a successor.
        # The new launcher uses the existing cooperative draft/work handoff.
        with self.operation(upgrade_change=True):
            return stage_and_launch(self.state, WORKSPACE_VERSION, version,
                package_bytes, sha256, demo=self.demo,
                no_browser=self._upgrade_headless, cancel=cancel, launcher_bytes=launcher_bytes)

    def configure_appearance(self, theme):
        result = self.appearance.configure(theme)
        window = self._desktop_window
        result["nativeApplied"] = window.set_appearance(result["theme"]) if window else True
        return result

    def registration_ready(self, *, updated=False):
        # Readiness and verified update promotion own this one-time event.
        # Bootstrap, window focus and regular status reads never trigger it.
        self.registration.startup_ready(updated=updated, installer=_installed_launcher())

    def _notify_desktop(self, payload, on_click):
        if self._desktop_window is not None:
            result = self._desktop_window.notify(title=payload['title'], message=payload['message'],
                kind=payload['kind'], notification_id=payload['id'], on_click=on_click,
                summary=payload.get('summary', ''),
                **({'background_state': payload['backgroundState']} if payload.get('backgroundState') else {}))
            # A busy or suppressed card must not escape through a second channel.
            # None means this host cannot offer cards (e.g. an older native host).
            if result is not None:
                return 'busy' if result == 'busy' else result is True
        return bool(self.tray and self.tray.notify(title=payload['title'],
            message=payload['message'] if payload.get('backgroundState') else payload.get('summary') or payload['message'],
            on_click=on_click))

    def _viewing_task(self, sid):
        return (self._viewed_session == sid and time.monotonic() < self._viewed_until
                and self.notifier.is_foreground())

    def _publish_notification(self, sid, title, kind, identity, *, summary='', background_state=''):
        try:
            self.desktop.publish(sid, title, kind, identity, summary=summary,
                **({'background_state': background_state} if background_state else {}))
        except (ValueError, OSError):
            # A desktop delivery problem must not interrupt the CLI reader or
            # turn a completed request into a transport failure.
            pass

    def open_task(self, sid):
        with self.lock:
            self.get(sid)
            self._navigation = {'id': secrets.token_hex(16), 'sessionId': sid}
        if self._open_window_callback:
            self._open_window_callback()

    def import_sessions(self, session_id=None, *, command=None):
        command = self.command if command is None else command
        if self.demo or not command:
            raise ValueError('기존 Claude Code 연결을 먼저 확인해 주세요.')
        from .session_import import SessionImporter
        root = Path(runtime_context(command)['configRoot']).resolve()
        reader = SessionImporter(root)
        return reader.load(session_id) if session_id else reader.discover()

    def import_session(self, session_id):
        from .session_import import session_uuid
        session_id = session_uuid(session_id)
        command = self.command
        record = self.import_sessions(session_id, command=command)
        config_root = str(Path(runtime_context(command)['configRoot']).resolve())
        with self.lock:
            for item in self.sessions.values():
                if (item.get('sessionId') == record['sessionId'] and item['workspace'] == record['workspace']
                        and os.path.normcase(item.get('importedConfigRoot', config_root)) == os.path.normcase(config_root)):
                    if item.get('_removingFromList'):
                        raise ValueError('업무 목록을 정리하고 있습니다. 잠시 뒤 다시 불러와 주세요.')
                    restored = self.session_visibility.contains(item['id'])
                    if restored:
                        response = self.restore_session(item['id'])
                        return response | {'existing': True}
                    return {'ok': True, 'existing': True, 'restored': restored, 'session': self.public(item)}
            if self.history.warning:
                raise ValueError(self.history.warning)
            self._check_session_capacity()
            sid = record['id']
            if sid in self.sessions or sid in self.session_visibility.pending:
                raise ValueError('같은 세션의 업무 기록이 이미 존재합니다. 기존 업무를 확인해 주세요.')
            item = {key: record[key] for key in ('id', 'sessionId', 'title', 'workspace', 'created', 'updated')}
            item['messages'] = [dict(row, entryId=secrets.token_hex(16)) for row in record['messages']]
            item['lastActivityAt'] = time.time()
            if Path(item['workspace']).absolute().is_relative_to(self.chat_spaces.root):
                raise ValueError('앱이 관리하는 일반 대화는 일반 대화 목록에서 이어 주세요. 업무로 가져오지 않습니다.')
            item['title'] = self.unique_title(item['title'][:100])
            item.update(titleSource='imported', titleRevision=0)
            workspace_folder(item)
            item.update(pinned=False, trusted=self.workspace_preferences.approved(item['workspace']), state='idle', seq=0, events=[], requests={},
                        bridge=None, attachments=[], artifacts=[], lastRunId=None, modelOverride=None,
                        importedConfigRoot=config_root)
            reset_display(item)
            self.sessions[sid] = item
            try:
                self.save(sid)
            except (OSError, ValueError):
                self.sessions.pop(sid, None)
                raise
            return {'ok': True, 'existing': False, 'session': self.public(item), 'warnings': record.get('warnings', [])}

    def _session_command(self, item):
        bridge = item.get('bridge')
        if bridge is not None and not bridge.closed and isinstance(getattr(bridge, 'command', None), list):
            return bridge.command
        return self.command

    def _session_metadata(self, item):
        bridge = item.get('bridge') if item else None
        if bridge is not None and not bridge.closed:
            pinned = getattr(bridge, '_workspace_metadata', None)
            if isinstance(pinned, tuple):
                return pinned
        return self.inventory_client, self.completion_discovery, self.customizations

    def invalidate_completion_settings(self):
        with self.lock:
            caches = {self._session_metadata(item)[1] for item in self.sessions.values() if item.get('bridge')}
            caches.add(self.completion_discovery)
        for cache in caches:
            cache.clear()

    def _check_import_context(self, item, *, reuse=False):
        expected = item.get('importedConfigRoot') or (item.get('handoff') or {}).get('configRoot')
        if expected:
            command = self._session_command(item) if reuse else self.command
            current = str(Path(runtime_context(command)['configRoot']).resolve()) if command else ''
            if os.path.normcase(current) != os.path.normcase(expected):
                raise ValueError('이 대화를 가져온 Claude 설정 위치가 현재 연결과 다릅니다. 원래 환경으로 앱을 다시 열어 주세요.')

    def import_session_updates(self, sid, *, probe=False):
        """Append verified external messages without changing the CLI transcript.

        File discovery and parsing run outside the shared app lock. The exact
        task is reserved throughout, including while an idle owned bridge is
        safely retired, so a concurrent app turn cannot reuse stale context.
        """
        from .session_import import SessionImporter, SessionImportError, session_uuid
        from .session_reconcile import new_messages
        from .idle_connections import _prepare_release, _finish_release
        marker = secrets.token_hex(16)
        release_owner = object()
        deferred_probe = {'available': False, 'deferred': True}
        with self.lock:
            self._require_running()
            item = self.get(sid)
            if self.demo or not self.command:
                raise ValueError('기존 Claude Code 연결을 먼저 확인해 주세요.')
            if self.history.warning:
                raise ValueError(self.history.warning)
            self._check_import_context(item, reuse=True)
            read_command = self._session_command(item)
            native_id = session_uuid(item.get('sessionId'))
            if item.get('kind') == 'chat':
                self.chat_spaces.validate(sid, item['workspace'])
            workspace = workspace_folder(item)
            bridge = item.get('bridge')
            if (item.get('state') in {'starting', 'running', 'stopping', 'approval', 'question'}
                    or any(item.get(key) for key in ('requests', 'choice', '_connecting', '_restarting',
                        '_modelUpdating', '_permissionUpdating', '_dispatchClaim', '_choiceAnswerClaim',
                        '_stopAdmission', '_idleReleasing', '_observationPending', '_chatPreparing', '_capacityReservation'))
                    or sid in self.dispatch.steering
                    or any(getattr(bridge, key, False) for key in ('busy', 'stopping', 'pending', 'tasks',
                        '_control_active', '_control_waiters', '_permission_pending', 'descendant_cleanup_uncertain'))):
                if probe:
                    return deferred_probe
                raise ValueError('이 대화의 진행 중인 작업과 연결 변경을 마친 뒤 불러와 주세요.')
            if bridge is not None and getattr(bridge, 'closed', False) and getattr(bridge, 'cleanup_complete', False) is not True:
                raise ValueError('이전 Claude 연결의 종료를 확인한 뒤 불러와 주세요.')
            if bridge is not None and not bridge.closed and getattr(bridge, 'session_id', None) != native_id:
                raise ValueError('현재 Claude 연결과 저장된 대화가 달라 불러오지 않았어요. 연결 상태를 확인해 주세요.')
            original = deepcopy(item['messages'])
            if not probe:
                item['_restarting'] = marker
                item['_connecting'] = True
            revision = (item.get('updated'), item.get('seq'), len(original), native_id, str(workspace))
            probe_state, probe_workspace = item.get('state'), item.get('workspace')
            probe_run = item.get('lastRunId')

        def probe_response(available, sample):
            # The existing read-only reconciliation already checked the exact session,
            # workspace and tail. Never launch a child or guess a window from a model name.
            result = {'available': available}
            branch_root = (item.get('branch') or {}).get('configRoot')
            if (available or not sample or sample.session != native_id or item.get('kind') != 'work'
                    or probe_state not in ('idle', 'done') or not probe_run or item.get('lastRunId') != probe_run
                    or item.get('pendingRunId') or current_compaction(item) or item.get('_contextInvalidated')
                    or self._context_pending(item) or item.get('_historyUnloaded')
                    or not original or original[-1].get('runId') != probe_run
                    or original[-1].get('role') != 'assistant' or original[-1].get('backgroundReply')
                    or original[-1].get('workspaceDetached') or not item.get('trusted')
                    or branch_root and os.path.normcase(str(root)) != os.path.normcase(branch_root)):
                return result
            model = (item.get('connection') or {}).get('model') or item.get('modelOverride')
            if model and not models_match(model, sample.model):
                return result
            snapshot = usage_snapshot(sample.used, sample.window)
            if snapshot and not context_snapshot(item.get('contextUsage')):
                item['contextUsage'] = snapshot
            if snapshot and snapshot == item.get('contextUsage'):
                result.update(contextUsage=snapshot, sessionId=native_id, lastRunId=probe_run)
            return result

        def unchanged_probe():
            # Caller holds app.lock. Both cached and freshly read results need
            # the same admission and identity check. An ordinary app turn or
            # queue handoff invalidates this optional read, not the conversation.
            current = self.sessions.get(sid)
            return not (current is not item or current.get('sessionId') != native_id
                    or current.get('messages') != original or current.get('state') != probe_state
                    or current.get('updated') != revision[0] or current.get('seq') != revision[1]
                    or current.get('workspace') != probe_workspace or current.get('bridge') is not bridge
                    or current.get('state') in {'starting', 'running', 'stopping', 'approval', 'question'}
                    or any(current.get(key) for key in ('requests', 'choice', '_connecting', '_restarting',
                        '_modelUpdating', '_permissionUpdating', '_dispatchClaim', '_choiceAnswerClaim',
                        '_stopAdmission', '_idleReleasing', '_observationPending', '_chatPreparing', '_capacityReservation'))
                    or sid in self.dispatch.steering
                    or any(getattr(bridge, key, False) for key in ('busy', 'stopping', 'pending', 'tasks',
                        '_control_active', '_control_waiters', '_permission_pending', 'descendant_cleanup_uncertain')))
        try:
            root = Path(runtime_context(read_command)['configRoot']).resolve()
            reader = SessionImporter(root)
            if probe:
                paths, truncated = reader._paths(time.monotonic() + reader.seconds, native_id)
                if truncated:
                    raise ValueError('Claude 대화 기록이 확인 범위를 넘었어요. 원본 Claude Code에서 확인해 주세요.')
                if not paths:
                    raise ValueError('이 대화의 Claude 기록을 찾지 못했어요. 같은 사용자와 Claude 설정으로 열었는지 확인해 주세요.')
                if len(paths) != 1:
                    raise ValueError('같은 Claude 세션 기록이 여러 위치에 있어 확인을 중단했어요. 원본 Claude Code에서 확인해 주세요.')
                path, info = paths[0]
                fingerprint = (str(root), str(path), info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, revision)
                with self.lock:
                    cached = self._external_sync_probe_cache.get(sid)
                    if cached and cached[0] == fingerprint:
                        if not unchanged_probe():
                            return deferred_probe
                        return probe_response(cached[1], cached[2])
            legacy_resolved = {}
            legacy_total_bytes = 0
            legacy_deadline = None

            def resolve_legacy_attachment(row):
                # Older app versions did not store a content fingerprint.
                # Reconstruct only from this chat's unchanged uploaded copies,
                # never from the original user file or another conversation.
                nonlocal legacy_total_bytes, legacy_deadline
                if item.get('kind') != 'chat':
                    return None
                key = id(row)
                if key in legacy_resolved:
                    return legacy_resolved[key][0]
                if legacy_deadline is None:
                    legacy_deadline = time.monotonic() + 5
                if len(legacy_resolved) >= 20 or time.monotonic() >= legacy_deadline:
                    raise ValueError('이전 첨부 확인 범위를 넘었어요. 기존 대화는 유지됩니다.')
                files = row.get('files')
                if not isinstance(files, list) or not files or len(files) > 12:
                    return None
                try:
                    owned = self.attachment_store.owned_paths(sid, files)
                    sizes = sum(safe(Path(path)).stat().st_size for path in owned)
                    if len(owned) != len(files) or sizes < 0 or legacy_total_bytes + sizes > 32 * 1024 * 1024:
                        raise ValueError('이전 첨부 확인 범위를 넘었어요. 기존 대화는 유지됩니다.')
                    legacy_total_bytes += sizes
                    blocks, notices = prepare_chat_content(row['text'], owned,
                        self.chat_spaces.path(sid) / 'cache', use_cache=False)
                    self.attachment_store.owned_paths(sid, owned)
                    if time.monotonic() >= legacy_deadline:
                        raise ValueError('이전 첨부 확인 시간이 초과됐어요. 기존 대화는 유지됩니다.')
                    clean = lambda values: [{key: str(value.get(key, ''))[:1000] for key in ('name', 'status', 'message')}
                                            for value in values]
                    if clean(notices) != clean(row.get('attachmentReads') or []):
                        raise ValueError('기존 첨부 내용을 정확히 확인하지 못해 불러오지 않았어요.')
                    from .session_reconcile import content_fingerprint
                    value = content_fingerprint(blocks)
                    if time.monotonic() >= legacy_deadline:
                        raise ValueError('이전 첨부 확인 시간이 초과됐어요. 기존 대화는 유지됩니다.')
                    legacy_resolved[key] = (value, owned)
                    return value
                except (OSError, TypeError, KeyError, UnicodeError) as exc:
                    raise ValueError('이 대화의 기존 첨부 사본을 확인하지 못했어요. 기존 내용은 유지됩니다.') from exc

            def read_updates():
                record = reader.load(native_id, sync=True)
                if record.get('_syncIncomplete'):
                    raise ValueError('Claude 기록의 전체 연결 순서를 확인하지 못했어요. 기존 대화는 유지됩니다.')
                if record['sessionId'] != native_id:
                    raise ValueError('Claude 기록의 세션 또는 작업 폴더가 현재 대화와 달라 불러오지 않았어요.')
                expected_workspace = os.path.normcase(str(workspace.resolve()))
                last_workspace = os.path.normcase(str(Path(record['workspace']).resolve()))
                if last_workspace == expected_workspace and not record.get('workspaceAvailable'):
                    raise ValueError('원래 작업 폴더를 확인하지 못해 불러오지 않았어요.')
                source_anchor = None
                if last_workspace != expected_workspace:
                    # A terminal can resume this same native session from a
                    # different folder. Its latest cwd alone is not the original
                    # identity: require a *matched* app message from the app's
                    # workspace in the verified parent chain before importing.
                    anchor_cache = {}
                    def source_anchor(row):
                        candidate = row.get('_syncCwd')
                        if not isinstance(candidate, str) or not candidate or len(candidate) > 8192:
                            return False
                        if any(ord(ch) < 32 or 0xd800 <= ord(ch) <= 0xdfff for ch in candidate):
                            return False
                        if candidate.startswith(('\\\\', '//')):
                            return False
                        if candidate in anchor_cache:
                            return anchor_cache[candidate]
                        try:
                            path = Path(candidate)
                            valid = path.is_absolute() and os.path.normcase(str(path.resolve())) == expected_workspace
                        except (OSError, RuntimeError, ValueError):
                            valid = False
                        anchor_cache[candidate] = valid
                        return valid
                additions = new_messages(original, record['messages'], legacy_resolver=resolve_legacy_attachment,
                                         source_anchor=source_anchor)
                if source_anchor is not None:
                    record.pop('_syncContextSample', None)
                    # Availability describes the external terminal's last cwd,
                    # not the independently validated original app workspace.
                    record['warnings'] = [warning for warning in record.get('warnings', [])
                        if warning != '원래 작업 폴더가 없거나 사용할 수 없습니다. 폴더를 복구한 뒤 이어가 주세요.']
                    if additions:
                        record['warnings'].append('다른 폴더에서 이어 쓴 대화입니다. 앱의 업무 폴더는 그대로 유지됩니다.')
                path, expected = record['_sourceIdentity']
                info = safe(path).stat()
                if (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns) != expected:
                    raise SessionImportError('changed', 'Claude 기록이 변경 중입니다. 작업을 마친 뒤 다시 불러와 주세요.')
                return record, additions

            record, additions = read_updates()
            if probe:
                with self.lock:
                    if not unchanged_probe():
                        return deferred_probe
                    if len(self._external_sync_probe_cache) >= 100:
                        self._external_sync_probe_cache.clear()
                    sample = record.get('_syncContextSample') if not additions and not record.get('truncated') else None
                    self._external_sync_probe_cache[sid] = (fingerprint, bool(additions), sample)
                    return probe_response(bool(additions), sample)
            if additions and bridge is not None and not bridge.closed:
                with self.lock:
                    if self.get(sid) is not item or item.get('_restarting') != marker or item.get('bridge') is not bridge:
                        raise ValueError('대화 연결이 바뀌어 불러오기를 중단했어요. 다시 시도해 주세요.')
                    old, resumable = _prepare_release(self, item, release_owner)
                if not _finish_release(self, item, old, resumable):
                    raise ValueError('기존 Claude 연결을 안전하게 정리하지 못해 불러오지 않았어요.')
                # Closing the owned CLI can itself finish writing its record.
                # Re-read its final stable snapshot before merging anything.
                record, additions = read_updates()
            if len(original) + len(additions) > 150 or sum(len(row.get('text', '')) + sum(len(p) for p in row.get('files', [])) for row in original + additions) > 500000:
                raise ValueError('화면에 보관할 수 있는 대화 범위를 넘어 기존 기록을 유지했어요. 원본 Claude에서 확인해 주세요.')
            for _, owned in legacy_resolved.values():
                # Recheck original upload identity just before committing.
                self.attachment_store.owned_paths(sid, owned)
            with self.lock:
                self._require_running()
                if (self.get(sid) is not item or item.get('_restarting') != marker or item.get('sessionId') != native_id
                        or item['messages'] != original or workspace_folder(item) != workspace):
                    raise ValueError('대화가 변경되어 불러오기를 중단했어요. 다시 시도해 주세요.')
                if additions:
                    if ('workspaceRecovery' in item
                            or any(message.get('workspaceDetached') is True for message in original)):
                        # External native records may mix old and new cwd values.
                        # Reconciliation proves conversation identity, not that a
                        # relative file link belongs to the currently selected root.
                        additions = [dict(message, workspaceDetached=True) for message in additions]
                    previous_updated = item['updated']
                    previous_activity = last_activity_at(item)
                    previous_context = item.pop('contextUsage', None)
                    previous_pending = item.pop('_contextPending', None)
                    previous_compaction = item.pop('contextCompaction', None)
                    for index, row in enumerate(original):
                        if id(row) in legacy_resolved:
                            item['messages'][index]['_syncContentHash'] = legacy_resolved[id(row)][0]
                    item['messages'].extend(dict(row, entryId=secrets.token_hex(16)) for row in additions)
                    item['updated'] = time.time()
                    item['lastActivityAt'] = item['updated']
                    try:
                        self.save(sid)
                    except (OSError, ValueError):
                        item['messages'] = original
                        item['updated'] = previous_updated
                        item['lastActivityAt'] = previous_activity
                        if previous_context is not None:
                            item['contextUsage'] = previous_context
                        if previous_pending is not None:
                            item['_contextPending'] = previous_pending
                        if previous_compaction is not None:
                            item['contextCompaction'] = previous_compaction
                        raise
                # Release the per-task admission reservation before exposing
                # the result; its returned connection status must not remain
                # stuck in a fictitious restart after this request finishes.
                item.pop('_restarting', None)
                item['_connecting'] = False
                if additions:
                    self.emit(sid, 'history_synced', {'added': len(additions)})
                return {'ok': True, 'session': self.public(item), 'added': len(additions),
                        'warnings': record.get('warnings', [])}
        except (OSError, ValueError) as exc:
            if probe:
                with self.lock:
                    # The CLI may finish its JSONL write after a turn result, or
                    # the next queued turn may start before this read completes.
                    # Do not cache a negative result or label either as an
                    # external-tool failure. A later selection can check again.
                    if not unchanged_probe() or isinstance(exc, SessionImportError) and exc.code == 'changed':
                        return deferred_probe
            raise
        finally:
            with self.lock:
                if self.sessions.get(sid) is item:
                    if item.get('_idleReleasing') is release_owner:
                        item.pop('_idleReleasing', None)
                    if item.get('_restarting') == marker:
                        item.pop('_restarting', None)
                        item['_connecting'] = False

    def _load(self):
        self.workspace_preferences = WorkspacePreferences(self.state)
        self.history = HistoryStore(self.state)
        from .message_library import MessageLibrary
        self.message_library = MessageLibrary(self.state)
        self._history_access = {}
        approvals = {}
        for item in self.history.load(lazy=True):
            if item.get('kind') != 'chat' and item['workspace'] not in approvals:
                approvals[item['workspace']] = self.workspace_preferences.approved(item['workspace'])
            item.update(bridge=None, requests={}, events=[], seq=0,
                        trusted=item.get('kind') == 'chat' or approvals[item['workspace']], state='idle')
            if workspace_recovery.requires_trust(item):
                item['trusted'] = False
            item['backgroundTaskState'] = normalize_background_tasks(item.get('backgroundTaskState'), disconnected=True)
            reset_display(item)
            if item.get('kind') != 'chat':
                remembered = ({'permissionMode': 'default'} if workspace_recovery.requires_trust(item)
                              else self.workspace_preferences.mode(item))
                if remembered.get('inherit'):
                    item['_inheritPermissionMode'] = True
                elif remembered:
                    item['_sessionControls'] = remembered
            self.sessions[item['id']] = item
        self.session_order = SessionOrder(self.state)
        self.session_visibility = SessionVisibility(self.state)
        self.session_groups = SessionGroups(self.state)
        from .history_writer import ProgressHistoryWriter
        self._progress_history = ProgressHistoryWriter(
            self._progress_history_snapshot, self.history.save_progress, self._progress_history_completed)

    def _progress_history_snapshot(self, sid, token):
        from .history import row
        with self.lock:
            item = self.sessions.get(sid)
            if (not self._progress_history.current(sid, token) or item is None
                    or item.get('_historyUnloaded')):
                return None
            return row(item)

    def _progress_history_completed(self, sid, token, written, error):
        with self.lock:
            item = self.sessions.get(sid)
            if item is not None and self._progress_history.current(sid, token):
                item['_historySaved'] = bool(written and error is None)

    def _save_progress_history(self, sid):
        # A first save/migration must establish the index synchronously. Later
        # tool/execution changes affect only the bounded display body.
        if self.history.migrate or sid not in self.history.index_entries:
            self.save(sid)
            return
        self.sessions[sid]['_historySaved'] = False
        if not self._progress_history.defer(sid):
            self.save(sid)

    def save(self, sid=None):
        with self.lock:
            migrated = self.history.migrate
            self._progress_history.invalidate(None if migrated else sid)
            for item in self.sessions.values():
                if (migrated or sid is None or item['id'] == sid) and not item.get('_historyUnloaded'):
                    # A failed (or partially successful) write must never make a
                    # newer in-memory result eligible for replacement by old disk data.
                    item['_historySaved'] = False
            try:
                # Keep app.lock and the original transaction/rollback order.
                # Only loaded, committed *other* tasks may be read while this
                # transaction waits for disk. Closing the window drains readers
                # before any subsequent mutation or rollback can run.
                touches = {}
                try:
                    with self._history_reads.writing(sid,
                            enabled=not migrated and sid is not None) as touches:
                        self.history.save(self.sessions.values(), sid)
                finally:
                    self._history_access.update(touches)
            except (OSError, ValueError):
                # Invalidating an older background save must not discard the
                # only retry marker when its synchronous replacement fails.
                self._progress_history.failed_save(item['id'] for item in self.sessions.values()
                    if (migrated or sid is None or item['id'] == sid) and not item.get('_historyUnloaded'))
                raise
            if not self.history.warning:
                self._progress_history.saved(None if migrated else sid)
                for item in self.sessions.values():
                    if (migrated or sid is None or item['id'] == sid) and not item.get('_historyUnloaded'):
                        item['_historySaved'] = True

    def _session_entry_locked(self, sid, *, internal=False):
        """Validate access without loading the conversation or changing its LRU position."""
        if sid not in self.sessions:
            raise ValueError("대화를 찾을 수 없습니다.")
        item = self.sessions[sid]
        if not internal and (item.get('_deleting') or sid in self.chat_spaces.pending):
            raise ValueError('삭제 중인 대화입니다. 전용 파일 정리가 끝날 때까지 기다려 주세요.')
        if not internal and item.get('_removingFromList'):
            raise ValueError('업무 목록을 정리하고 있습니다. 잠시 기다려 주세요.')
        if not internal and self.session_visibility.contains(sid):
            raise ValueError('보관한 업무입니다. 설정의 보관한 업무에서 목록으로 복원할 수 있어요.')
        return item

    def get(self, sid, *, _internal=False):
        with self.lock:
            item = self._session_entry_locked(sid, internal=_internal)
            self.history.hydrate(item)
            if workspace_recovery.requires_trust(item):
                item['trusted'] = False
            self._history_access[sid] = time.monotonic()
            # Active CLI work is never evicted. Dormant UI mirrors use an LRU of
            # eight conversations; full Claude transcripts remain CLI-owned.
            loaded = [row for row in self.sessions.values() if not row.get('_historyUnloaded')]
            for old in sorted(loaded, key=lambda row: self._history_access.get(row['id'], 0)):
                if len(loaded) <= 8:
                    break
                bridge = old.get('bridge')
                if (old['id'] == sid or not old.get('_historySaved')
                        or any(old.get(key) for key in ('_connecting', '_modelUpdating', '_permissionUpdating', '_dispatchClaim', '_choiceAnswerClaim', '_observationPending'))
                        or old.get('requests')
                        or old.get('state') in {'starting', 'running', 'question', 'approval'}
                        or bridge and (not bridge.closed or getattr(bridge, 'cleanup_complete', False) is not True)
                        or self.history.migrate or self.history.warning):
                    continue
                old.pop('_displayStreams', None)
                self.history.compact(old)
                loaded.remove(old)
            return item

    @contextmanager
    def _history_read_access(self, sid):
        # The ordinary uncontended path stays immediate. A timed acquire covers
        # a save opening its window just after a reader misses admission.
        while True:
            if self.lock.acquire(blocking=False):
                break
            if self._history_reads.acquire(sid):
                try:
                    yield True
                finally:
                    self._history_reads.release()
                return
            if self.lock.acquire(timeout=.01):
                break
        try:
            yield False
        finally:
            self.lock.release()

    def _leased_session(self, sid):
        """Caller owns a read lease, not app.lock. Never hydrate or perform I/O."""
        item = self._session_entry_locked(sid)
        if item.get('_historyUnloaded') or not item.get('_historySaved'):
            return None
        return item

    def session_response(self, sid):
        with self._history_read_access(sid) as leased:
            if not leased:
                return self._public_snapshot(self.get(sid), include_streams=True)
            item = self._leased_session(sid)
            progress = self.progress_logs.cached_metadata(sid) if item is not None else None
            if progress is not None and self._history_reads.touch(sid):
                return json.dumps(self._public_snapshot(item, progress=progress, include_streams=True),
                                  ensure_ascii=False).encode('utf-8')
        # Cold/unloaded views retain the original hydration, LRU and storage path.
        with self.lock:
            return self._public_snapshot(self.get(sid), include_streams=True)

    def poll_events(self, sid, after, *, timeout=20, wait_for_disconnect=None, _encoded=False):
        deadline = time.monotonic() + timeout
        while True:
            fallback = False
            with (self._history_read_access(sid) if _encoded else self.lock) as leased:
                leased = bool(_encoded and leased)
                # The cursor and buffered events survive history eviction.
                item = self._leased_session(sid) if leased else self._session_entry_locked(sid)
                if item is None or leased and needs_recovery(item, after):
                    fallback = True
                elif needs_recovery(item, after):
                    return {"events": [], "state": item["state"], "seq": item["seq"],
                            "recovery": snapshot_recovery(item, self.public(item), after)}
                remaining = deadline - time.monotonic()
                if not fallback and (item["seq"] != after or remaining <= 0):
                    events = [row for row in item["events"] if row["seq"] > after]
                    response = {"events": events if leased else deepcopy(events), "state": item["state"], "seq": item["seq"]}
                    # Complete the copy before releasing the lease. The ordinary
                    # path keeps HTTP JSON encoding outside the global lock.
                    return json.dumps(response, ensure_ascii=False).encode('utf-8') if leased else response
            if fallback:
                # Release the lease before waiting for app.lock or recovering.
                return self.poll_events(sid, after, timeout=max(0, remaining),
                    wait_for_disconnect=wait_for_disconnect)
            # Preserve the delivery cadence and release the lock while this view waits.
            interval = min(.15, remaining)
            if wait_for_disconnect is None:
                time.sleep(interval)
            elif wait_for_disconnect(interval):
                return None

    def public(self, item):
        with self.lock:
            return self._public(item)

    def read_result(self, sid, revision):
        """Acknowledge only the final result the client actually displayed."""
        if not isinstance(sid, str) or type(revision) is not int or not 0 < revision <= 9007199254740991:
            raise ValueError('확인한 결과 정보를 다시 확인해 주세요.')
        with self.lock:
            item = self.get(sid)
            receipt = normalize_result_receipt(item.get('resultReceipt'))
            if receipt is None or revision > receipt['revision']:
                raise ValueError('표시된 결과가 변경되었습니다. 업무를 다시 열어 확인해 주세요.')
            if revision > receipt['seenRevision']:
                if self.history.warning:
                    raise ValueError(self.history.warning)
                updated = dict(receipt, seenRevision=revision)
                item['resultReceipt'] = updated
                try:
                    # The body and index use the same atomic history writer.
                    # Invalidate any deferred snapshot before this transition,
                    # otherwise a stale tool-progress save could restore unread.
                    self.save(sid)
                except (OSError, ValueError):
                    item['resultReceipt'] = receipt
                    raise
                receipt = updated
            return {'id': sid, 'resultReceipt': dict(receipt)}

    def stop_background_task(self, sid, generation, task_id, token):
        if not all(isinstance(value, str) and 0 < len(value) <= 160 for value in (sid, generation, task_id, token)):
            raise ValueError('중지할 작업 정보를 다시 확인해 주세요.')
        with self.lock:
            item = self._session_entry_locked(sid)
            bridge, session_id = item.get('bridge'), item.get('sessionId')
            state = self._background_public(item)
            if (state['backgroundTasksGeneration'] != generation
                    or not any(row['taskId'] == task_id and row.get('stopToken') == token
                               for row in state['backgroundTasks'])):
                raise ValueError('중지할 작업을 확인하지 못했습니다. 현재 작업 목록을 확인해 주세요.')
        # Never hold the app lock across a control request. The native reader
        # needs it to deliver the terminal event, which can precede the ACK.
        bridge.stop_background_task(session_id, generation, task_id, token)
        with self.lock:
            return {'id': sid, **self._background_public(self._session_entry_locked(sid))}

    def read_background_results(self, sid, receipt_ids):
        """Acknowledge only the exact background cards the client displayed."""
        if (not isinstance(sid, str) or not isinstance(receipt_ids, list)
                or not 1 <= len(receipt_ids) <= 80
                or any(not isinstance(value, str) or not re.fullmatch(r'[0-9a-f]{64}', value)
                       for value in receipt_ids)
                or len(set(receipt_ids)) != len(receipt_ids)):
            raise ValueError('확인한 백그라운드 결과 정보를 다시 확인해 주세요.')
        with self.lock:
            item = self.get(sid)
            previous = normalize_background_tasks(item.get('backgroundTaskState'))
            retained = {row['completionReceipt']['id']: row['completionReceipt']
                        for row in previous['tasks'] if 'completionReceipt' in row}
            requested = set(receipt_ids)
            if not requested.issubset(retained):
                raise ValueError('표시된 백그라운드 결과가 변경되었습니다. 업무를 다시 열어 확인해 주세요.')
            if any(not retained[key]['seen'] for key in requested):
                if self.history.warning:
                    raise ValueError(self.history.warning)
                updated = deepcopy(previous)
                for row in updated['tasks']:
                    receipt = row.get('completionReceipt')
                    if receipt and receipt['id'] in requested:
                        receipt['seen'] = True
                updated['revision'] += 1
                item['backgroundTaskState'] = updated
                try:
                    # Invalidate pending progress writes before saving the read
                    # state, so a late native snapshot cannot restore unread.
                    self.save(sid)
                except (OSError, ValueError):
                    item['backgroundTaskState'] = previous
                    try:
                        # The body may have committed before an index failure.
                        # Restore that same task's persisted read state as well;
                        # a repeated storage failure retains the retry marker.
                        self.save(sid)
                    except (OSError, ValueError):
                        pass
                    raise
            return {'id': sid, **self._background_public(item)}

    def claim_context_notice(self, sid, *, critical=None, run_id=None):
        """Show each level once until the native context is cleared or compressed."""
        with self.lock:
            self._require_running()
            item = self.require_work(sid)
            shown = item.get('contextNoticeShown') is True
            if item.get('contextCriticalNoticeShown') is True:
                return {'show': False, 'contextNoticeShown': True, 'contextCriticalNoticeShown': True}
            declined = {'show': False, 'contextNoticeShown': shown}
            usage = context_snapshot(item.get('contextUsage'))
            if (not usage or item.get('state') not in {'idle', 'done'} or item.get('choice')
                    or item.get('requests') or item.get('_runTimer') or item.get('pendingRunId')):
                return declined
            used, limit = usage['usedTokens'], usage.get('modelWindowTokens', usage['windowTokens'])
            # Compare the raw ratio. Rounding to 90% can be premature. A late
            # claim for an older run or a different level must not mark this one.
            high = used * 100 >= limit * 90
            if (used * 100 <= limit * 60 or (shown and not high)
                    or (critical is not None and (critical != high or run_id != item.get('lastRunId')))):
                return declined
            if self.history.warning:
                raise ValueError(self.history.warning)
            item['contextNoticeShown'] = True
            if high:
                item['contextCriticalNoticeShown'] = True
            try:
                self.save(sid)
            except (OSError, ValueError):
                if not shown:
                    item.pop('contextNoticeShown', None)
                item.pop('contextCriticalNoticeShown', None)
                raise
            return {'show': True, 'contextNoticeShown': True,
                    **({'contextCriticalNoticeShown': True} if high else {})}

    def require_work(self, sid):
        item = self.get(sid)
        if item.get('kind', 'work') != 'work':
            raise ValueError('이 기능은 업무 모드에서 사용할 수 있어요. 일반 대화의 실행 범위는 변경되지 않습니다.')
        return item

    def chat_runtime_options(self, item):
        if item.get('kind', 'work') != 'chat':
            return {}
        if item.get('runtimeProfile') != CHAT_PROFILE:
            raise ValueError('일반 대화 실행 범위를 확인하지 못했습니다.')
        self.chat_spaces.validate(item['id'], item['workspace'])
        return {'runtime_profile': CHAT_PROFILE}

    def _validate_remembered_trust(self, item):
        if workspace_recovery.requires_trust(item):
            item['trusted'] = False
        if item.get('kind') != 'chat' and item.get('trusted'):
            if not self.workspace_preferences.approved(item['workspace']):
                item['trusted'] = False

    def trust_workspace(self, sid):
        with self.lock:
            item = self.require_work(sid)
            workspace_folder(item)
            self._approve_workspace(item)

    def _approve_workspace(self, item):
        if workspace_recovery.requires_trust(item) and self.history.warning:
            raise ValueError(self.history.warning)
        self.workspace_preferences.approve(item['workspace'])
        if workspace_recovery.requires_trust(item):
            # A changed folder cannot inherit an earlier Bypass or native mode.
            self.workspace_preferences.remember_mode(item, 'default')
            previous = item['workspaceRecovery']
            item['workspaceRecovery'] = dict(previous, requiresTrust=False)
            try:
                self.save(item['id'])
            except (OSError, ValueError):
                item['workspaceRecovery'] = previous
                item['trusted'] = False
                try:
                    self.save(item['id'])
                except (OSError, ValueError):
                    pass
                raise
        item['trusted'] = True

    def workspace_status(self, sid):
        from . import recovery_handoff
        with self.lock:
            item = self.require_work(sid)
            state = workspace_recovery.status(self, item) | recovery_handoff.availability(self, item)
            if item.get('_missingResumeId') and item['_missingResumeId'] == item.get('sessionId'):
                state['missingResume'] = True
                if item.get('_connecting') or item.get('_capacityReservation') or item.get('_observationPending'):
                    state['pendingCleanup'] = True
            return state

    def preview_recovery_handoff(self, sid, *, refresh=False, request_id=None):
        from . import recovery_handoff
        return recovery_handoff.preview(self, sid, refresh=refresh, request_id=request_id)

    def cancel_recovery_handoff(self, sid, request_id):
        from . import recovery_handoff
        return recovery_handoff.cancel_preview(self, sid, request_id)

    def commit_recovery_handoff(self, sid, confirmation_token):
        from . import recovery_handoff
        return recovery_handoff.commit(self, sid, confirmation_token)

    def check_workspace_recovery(self, sid, expected_workspace, action, workspace=None):
        return workspace_recovery.check_destination(self, sid, expected_workspace, action, workspace)

    def recover_workspace(self, sid, expected_workspace, action, workspace=None, confirmation_token=None, *, trusted=False):
        return workspace_recovery.recover(self, sid, expected_workspace, action, workspace, confirmation_token, trusted=trusted)

    def _needs_default_permission(self, item):
        from .permission_contract import help_permission_modes
        bridge = item.get('bridge')
        return (item.get('kind') != 'chat' and 'permissionMode' not in item.get('_sessionControls', {})
                and 'permissionMode' not in item.get('_idleRestoreControls', {})
                and not item.get('_inheritPermissionMode')
                and not (bridge is not None and not bridge.closed
                         and getattr(bridge, '_workspaceAutoDefaultChecked', False))
                and 'auto' in help_permission_modes(self.info.get('help', '')))

    def _apply_default_permission(self, item, bridge):
        if not self._needs_default_permission(item) or getattr(bridge, '_workspaceAutoDefaultChecked', False):
            return
        state = bridge.model_state()
        available = [row.get('value') for row in state.get('availablePermissionModes', [])]
        if 'auto' not in available or not state.get('capabilities', {}).get('setPermissionMode'):
            bridge._workspaceAutoDefaultChecked = True
            item['permissionDefaultNotice'] = '현재 Claude 연결이 Auto를 지원하지 않아 기존 승인 모드를 사용합니다.'
            return
        bridge._workspace_default_permission_pending = True
        try:
            if state.get('permissionMode') != 'auto':
                state = bridge.set_permission_mode('auto')
            bridge._workspaceAutoDefaultChecked = True
            self._default_permission_notice(item, state)
        except BridgeError as exc:
            if exc.code not in {'permission_mode_invalid', 'permission_mode_rejected', 'permission_mode_unavailable'}:
                raise
            bridge._workspaceAutoDefaultChecked = True
            item['permissionDefaultNotice'] = '현재 Claude 연결이 Auto를 허용하지 않아 기존 승인 모드를 사용합니다.'
        finally:
            # A late ACK must remain distinguishable from an explicit user
            # selection, including after this call has timed out.
            if not bridge.model_state().get('permissionModeChangePending'):
                bridge._workspace_default_permission_pending = False

    @staticmethod
    def _default_permission_notice(item, state):
        if state.get('permissionMode') == 'auto':
            item.pop('permissionDefaultNotice', None)
        else:
            item['permissionDefaultNotice'] = '현재 Claude 연결이 Auto 대신 보고한 승인 모드를 사용합니다.'

    @contextmanager
    def chat_io(self, sid):
        """Track admitted file I/O so neither work nor chat cleanup can race it."""
        event = threading.Event()
        with self.lock:
            item = self.get(sid)
            self._chat_io.setdefault(sid, set()).add(event)
        try:
            yield item
        finally:
            with self.lock:
                self._chat_io.get(sid, set()).discard(event)
                if not self._chat_io.get(sid):
                    self._chat_io.pop(sid, None)
                event.set()

    def _cleanup_chat(self, sid):
        # All paths derive from validated IDs and owned stores, not request paths.
        self.attachment_store.delete_session(sid)
        self.drafts.delete_session(sid)
        self.message_library.delete_session(sid)
        self.desktop.delete_session(sid)
        with self.progress_logs.lock:
            for suffix in ('.sqlite3', '.sqlite3-wal', '.sqlite3-shm', '.sqlite3-journal'):
                safe(self.state / 'progress' / (sid + suffix)).unlink(missing_ok=True)
            self.progress_logs.forget(sid)
        safe(self.state / 'history-sessions' / (sid + '.json')).unlink(missing_ok=True)
        self.chat_spaces.remove_space(sid)
        self.chat_spaces.finish_delete(sid)

    def retry_chat_cleanup(self):
        if self.chat_spaces.warning or self.history.warning:
            return
        # A startup retry has no watcher/poll and never hydrates unrelated bodies.
        deadline = time.monotonic() + .5
        for sid in list(self.chat_spaces.pending)[:20]:
            if time.monotonic() > deadline:
                break
            try:
                with self.lock:
                    self.sessions.pop(sid, None)
                    self.save(sid)
                self._cleanup_chat(sid)
            except (OSError, ValueError):
                continue

    def delete_chat(self, sid, confirmed=False):
        if confirmed is not True:
            raise ValueError('대화와 첨부 사본 삭제 안내를 확인해 주세요.')
        with self.lock:
            if sid in self.chat_spaces.pending:
                item = None
            else:
                item = self.get(sid)
                if item.get('kind') != 'chat':
                    raise ValueError('업무는 목록에서 보관한 다음 보관한 업무에서 삭제해 주세요.')
                if self.history.warning or self.chat_spaces.warning:
                    raise ValueError(self.history.warning or self.chat_spaces.warning)
                self.chat_spaces.validate(sid, item['workspace'])
                if any(item.get(key) for key in ('_connecting', '_restarting', '_modelUpdating', '_permissionUpdating', '_idleReleasing', '_capacityReservation', '_observationPending')):
                    raise ValueError('연결 변경이 끝난 뒤 대화를 삭제해 주세요.')
                item['_deleting'] = True
            inflight = list(self._chat_io.get(sid, ()))
        try:
            deadline = time.monotonic() + 10
            for event in inflight:
                if not event.wait(max(0, deadline - time.monotonic())):
                    raise ValueError('첨부 파일 처리를 마무리 중이에요. 잠시 후 삭제를 다시 시도해 주세요.')
            if item is not None:
                bridge = item.get('bridge')
                if bridge and (bridge.close() is not True or getattr(bridge, 'cleanup_complete', False) is not True):
                    raise ValueError('현재 대화의 연결 종료를 확인하지 못해 삭제를 보류했어요. 다시 시도해 주세요.')
                with self.lock:
                    self.chat_spaces.begin_delete(sid, item['workspace'])
                    self.sessions.pop(sid, None)
                    self._history_access.pop(sid, None)
                    if self._viewed_session == sid:
                        self._viewed_session = None
                    if self._navigation and self._navigation.get('sessionId') == sid:
                        self._navigation = None
                    self.save(sid)
            try:
                self._cleanup_chat(sid)
                return {'ok': True, 'deletedId': sid, 'cleanupPending': False}
            except (OSError, ValueError):
                return {'ok': True, 'deletedId': sid, 'cleanupPending': True,
                        'message': '대화는 삭제했으며 일부 파일 정리는 보류 중이에요. 다음 앱 실행 때 다시 정리합니다. 원본 파일은 유지됩니다.'}
        finally:
            if item is not None:
                with self.lock:
                    item.pop('_deleting', None)

    @staticmethod
    def stop_state(item):
        bridge = item.get('bridge')
        if getattr(bridge, '_probe_only', False) is True and not bridge.cleanup_complete:
            # Retained for shutdown only. A failed close must never promote a
            # probe with a silent event sink to a reusable work connection.
            return 'failed'
        state = getattr(bridge, 'stop_state', None)
        if state == 'stopped' and (item.get('state') == 'stopping'
                or (item.get('_observationPending') or {}).get('phase') == 'finish'):
            # Native stop acknowledgement precedes the app's file/result
            # commit. Keep stop admission closed until that terminal publishes.
            return 'stopping'
        if state in {'stopping', 'failed', 'stopped'}:
            return state
        # Older injected bridges still expose the original admission signals.
        if getattr(bridge, 'stopping', False) is True:
            return 'stopped' if getattr(bridge, 'cleanup_complete', False) is True else 'stopping'
        return None

    def _check_stopping(self, item, *, allow_stop_admission=False):
        if item.get('_observationPending'):
            raise BridgeError('file_observation_pending',
                '이 요청의 파일 변경을 확인하고 있습니다. 잠시 후 이어서 실행해 주세요.',
                '파일 확인이 끝난 뒤 이어서 실행')
        if item.get('_idleReleasing') or (item.get('_capacityReservation') and item['_capacityReservation'] != threading.get_ident()):
            raise ValueError('업무 연결을 준비하고 있습니다. 잠시 후 다시 시도해 주세요.')
        state = self.stop_state(item)
        if state == 'failed':
            raise BridgeError('stop_cleanup_unverified',
                '이전 작업의 중지를 확인하지 못했습니다. 입력 내용은 보내지 않았습니다.',
                '중지 상태 확인 또는 중지 다시 시도')
        if (state == 'stopping' or item['id'] in self.dispatch.steering
                or item.get('_stopAdmission') and not allow_stop_admission):
            raise BridgeError('stop_in_progress',
                '현재 작업을 중지하고 있습니다. 중지가 끝난 뒤 이어서 보내 주세요.',
                '중지 완료 후 같은 대화에서 이어서 보내기')

    @staticmethod
    def _run_started_at(item):
        """Display clock for the accepted request, never a view or control operation."""
        value = item.get('runStartedAt')
        if (item.get('lastRunId') and item.get('state') in {'starting', 'running', 'approval', 'question', 'stopping'}
                and not item.get('_connecting') and not item.get('_modelUpdating')
                and (item.get('_observationPending') or {}).get('phase') != 'start'
                and type(value) in (int, float) and 0 < value < 1e12):
            return value
        return None

    @staticmethod
    def _finish_run_timing(item, kind, data, terminal_clock=None):
        """Finish only the accepted request, once, with its own terminal frame."""
        timer = item.get('_runTimer')
        run_id = item.get('lastRunId')
        if (not timer or timer['runId'] != run_id
                or data.get('runId') not in (None, run_id)
                or item.get('_connecting') or item.get('_modelUpdating')
                or (item.get('_observationPending') or {}).get('phase') == 'start'):
            return None
        finished_at, finished_clock = terminal_clock or (time.time(), time.monotonic())
        status = 'done' if kind == 'result' else 'error' if kind == 'error' else 'stopped'
        timing = normalize_run_timing({'runId': run_id, 'startedAt': timer['startedAt'],
            'finishedAt': finished_at, 'durationMs': max(0, round((finished_clock - timer['monotonic']) * 1000)),
            'status': status}, run_id)
        item.pop('_runTimer', None)
        if timing is None:
            return None
        messages = [message for message in item.get('messages', []) if message.get('runId') == run_id]
        # Usually the user message owns this record. If the bounded transcript
        # already trimmed it, keep one copy on the remaining last reply instead.
        owner = next((message for message in messages if message['role'] == 'user'), messages[-1] if messages else None)
        if owner is not None:
            owner['runTiming'] = timing
        return timing

    def _public(self, item):
        item = self.get(item['id'])
        return self._public_snapshot(item)

    @staticmethod
    def _background_public(item):
        from .background_tasks import completion_identity, completion_unread, normalize_unread_counts
        bridge = item.get('bridge')
        state = normalize_background_tasks(item.get('backgroundTaskState'),
            disconnected=bridge is None or getattr(bridge, 'closed', False) is True)
        metadata_only = bool(item.get('_historyUnloaded') and item.get('_historyIndexOnly'))
        counts = normalize_unread_counts(item.get('backgroundUnread')) if metadata_only else completion_unread(state)
        generation = state['connectionGeneration']
        if (generation and not metadata_only and item.get('kind') == 'work' and item.get('trusted') is True
                and not any(item.get(key) for key in ('_restarting', '_connecting', '_idleReleasing', '_stopAdmission'))
                and callable(getattr(bridge, 'supports_background_stop', None))
                and bridge.supports_background_stop(item.get('sessionId'), generation) is True):
            for row in state['tasks']:
                if (row['connectionGeneration'] == generation and row['state'] == 'running'
                        and row['type'] == 'local_bash' and not row.get('stopStatus')):
                    row['stopToken'] = completion_identity(row)
        return {'backgroundTasks': state['tasks'], 'backgroundTasksRevision': state['revision'],
                'agentTasks': state.get('agents', []),
                'backgroundTasksGeneration': state['connectionGeneration'],
                'backgroundTasksLimited': state['limited'],
                'backgroundTasksMetadataOnly': metadata_only, 'backgroundUnread': counts}

    def _public_snapshot(self, item, *, progress=None, include_streams=False):
        # Project an already-hydrated item. Unlike public(), this does not touch
        # the conversation LRU. Leased reads supply cached progress metadata so
        # this projection never enters a disk path or waits for app.lock.
        compaction = current_compaction(item)
        result = {key: item.get(key) for key in ("id", "title", "workspace", "created", "updated", "pinned", "messages", "state", "trusted", "sessionId", "seq", "lastRunId", "modelOverride", "permissionModeOverride", "permissionDefaultNotice", "permissionPreferenceNotice", "choice", "verification", "branch") } | {
            'kind': item.get('kind', 'work'), 'runtimeProfile': item.get('runtimeProfile', 'work'),
            'lastActivityAt': last_activity_at(item),
            **({'displayError': item['_displayError'], 'displayFailure': item['_displayFailure']}
               if item.get('_displayError') and item.get('_displayFailure') and item.get('state') == 'error' else {}),
            'resultReceipt': normalize_result_receipt(item.get('resultReceipt')),
            'contextUsage': context_snapshot(item.get('contextUsage'), live=(
                item.get('kind') == 'work' and item.get('trusted') is True and
                item.get('bridge') is not None and not getattr(item.get('bridge'), 'closed', False))),
            'contextPending': self._context_pending(item),
            **({'contextCompacted': True} if compaction else {}),
            **({'contextAutoCompacted': True} if compaction and compaction.get('auto') else {}),
            'pendingRunId': item.get('pendingRunId'),
            'contextNoticeShown': item.get('contextNoticeShown') is True,
            'contextCriticalNoticeShown': item.get('contextCriticalNoticeShown') is True,
            **({'handoff': {key: item['handoff'][key] for key in ('sourceTaskId', 'sourceTitle', 'summary', 'source', 'summaryMethod', 'sourceEntryId') if key in item['handoff']}}
               if item.get('handoff') else {}),
            'runStartedAt': self._run_started_at(item),
            **self._work_title_metadata(item),
            'permissionDefaultNotice': item.get('permissionDefaultNotice') or '',
            'permissionPreferenceNotice': item.get('permissionPreferenceNotice') or '',
            'attachmentReads': item.get('attachmentReads', []),
            'imported': bool(item.get('importedConfigRoot')),
            "artifacts": list(item.get("artifacts", [])),
            "observedChanges": list(item.get("observedChanges", [])),
            "executions": list(item.get("executions", [])),
            "toolActivity": list(item.get("toolActivity", [])),
            **self._background_public(item),
            "progress": self.progress_logs.metadata(item['id']) if progress is None else progress,
            "runActivity": (item.get('runActivity') if item.get('state') in {'starting', 'running', 'approval', 'question'}
                            and not item.get('_connecting') and not item.get('_modelUpdating')
                            and (item.get('runActivity') or {}).get('runId') == item.get('lastRunId') else None),
            "requests": list(item.get("requests", {}).values())}
        result['messages'] = self.message_library.public_messages(item['id'], item['messages'])
        if result.get('branch'):
            result['branch'] = public_branch(result['branch'])
        # The view resumes polling after this exact seq. Return the unfinished
        # prefix under the same read lock/lease, never in metadata or history.
        if (include_streams and item.get('_displayStreams')
                and item.get('state') in {'starting', 'running', 'approval', 'question', 'stopping'}):
            streams = [part for part in display_streams(item)
                       if not part['runId'] or part['runId'] == item.get('lastRunId')]
            if streams:
                result['streams'] = streams
        connection = dict(item['connection']) if isinstance(item.get('connection'), dict) else None
        bridge = item.get('bridge')
        result['stopState'] = self.stop_state(item)
        result['connectionStopped'] = (result['stopState'] != 'stopping'
            and (bridge is None or getattr(bridge, 'cleanup_complete', False) is True))
        result['cleanupRetryable'] = getattr(bridge, 'cleanup_retryable', False) is True
        if result['stopState'] == 'stopping':
            result['state'] = 'stopping'
        live = bool(bridge and not bridge.closed)
        if connection is not None:
            if live and callable(getattr(bridge, 'model_state', None)):
                current = bridge.model_state()
                if isinstance(current, dict):
                    connection.update(current)
            capabilities = dict(connection.get('capabilities') or {})
            if live and isinstance(getattr(bridge, 'capabilities', None), dict):
                capabilities.update(bridge.capabilities)
            if not live:
                capabilities['setModel'] = False
                capabilities['setPermissionMode'] = False
                capabilities['setPermissionModeWhileRunning'] = False
                capabilities['setEffort'] = False
                connection['modelOverride'] = None
                connection['permissionModeOverride'] = None
                connection['effortOverride'] = None
            connection.update(capabilities=capabilities, connected=live, controlRestore=item.get('_controlRestore'),
                              restarting=bool(item.get('_restarting')), idleReleased=bool(item.get('_idleReleased')) and not live)
        if not live:
            result['modelOverride'] = None
            result['permissionModeOverride'] = None
        result['connection'] = connection
        return result

    def input_compatibility_state(self):
        window = self._desktop_window
        snapshot = getattr(window, 'input_compatibility_state', None)
        return snapshot() if callable(snapshot) else None

    def input_recovery_identity(self):
        window = self._desktop_window
        state = self.input_compatibility_state()
        if (self.demo or not window or not state.get('ready') or not state.get('profileVerified')
                or not window.process or self._shutdown_state != 'running'):
            raise ValueError('실행 중인 전용 앱 창을 확인할 수 없어요.')
        return {'application': 'company-workspace', 'workspaceVersion': WORKSPACE_VERSION,
                'demo': False, 'launchId': self.ui_health.launch_id, 'hostPid': window.process.pid}

    def recover_input(self, *, automatic=False):
        # No lock used by conversation traffic or draft writes may span the
        # WebView acknowledgement. Recovery never starts or stops a CLI.
        if not self._input_recovery_lock.acquire(blocking=False):
            raise ValueError('이미 화면을 복구하고 있어요.')
        try:
            with self.operation(upgrade_change=True):
                identity = self.input_recovery_identity()
                window = self._desktop_window
                if automatic:
                    if self._auto_input_attempted:
                        raise ValueError('이번 실행에서 이미 자동 복구를 시도했어요.')
                    self._auto_input_attempted = True
                target = self.input_compatibility.recovery_enabled()
                if not window.recover_input(target, identity['hostPid'], automatic=automatic):
                    raise ValueError('화면을 안전하게 바꿀 수 없어 기존 창을 유지했어요. 입력이나 파일 추가가 끝난 뒤 다시 시도해 주세요.')
                try:
                    self.input_compatibility.mark_recovered(target)
                except (OSError, ValueError):
                    return {'ok': True, 'applied': target, 'saved': False}
                return {'ok': True, 'applied': target}
        finally:
            self._input_recovery_lock.release()

    def input_compatibility_snapshot(self):
        return self.input_compatibility.snapshot(self.input_compatibility_state())

    def configure_input_compatibility(self, value):
        return self.input_compatibility.configure(value, self.input_compatibility_state())

    def bootstrap(self):
        extension_catalog = self.extensions.snapshot()
        with self.lock:
            sessions = self.session_order.ordered(self.visible_sessions())
            order = self.session_order.snapshot()
            order['ids'] = [sid for sid in order['ids'] if not self.session_visibility.contains(sid)]
            return {"application": "company-workspace", "version": self.info.get("version"), "error": self.error, "demo": self.demo,
                    **({'launchDiagnostic': self.launch_diagnostic} if self.error and self.launch_diagnostic else {}),
                    "workspaceVersion": WORKSPACE_VERSION, "buildIdentity": BUILD_ID, "appRoot": str(Path(__file__).resolve().parents[1]), "historyWarning": self.history.warning or (
                        '일부 진행 기록을 아직 저장하지 못했습니다. 현재 대화는 유지되며 다음 저장 시 다시 확인합니다.'
                        if self._progress_history.failed() else None),
                    "visibilityWarning": self.session_visibility.warning,
                    "runtime": runtime_context(self.command) if self.command and not self.demo else None,
                    "sessions": [{key: item.get(key) for key in ("id", "title", "workspace", "created", "updated", "pinned", "state")} |
                                 self._background_public(item) |
                                 {'lastActivityAt': last_activity_at(item)} |
                                 self._work_title_metadata(item) |
                                 {'kind': item.get('kind', 'work'), 'resultReceipt': normalize_result_receipt(item.get('resultReceipt'))} |
                                 {"connectionState": 'live' if item.get('bridge') and not item['bridge'].closed else 'last-seen' if item.get('connection') else 'unavailable'} |
                                 {"artifactCount": item.get('_artifactCount', 0) if item.get('_historyUnloaded') else len(item.get('artifacts', [])),
                                  "historyDetailsPending": bool(item.get('_historyMetadataPending'))} for item in sessions],
                    "sessionOrder": order,
                    "sessionGroups": self.session_groups.snapshot(),
                    "attachmentPolicy": attachment_policy(),
                    "chatAttachmentPolicy": chat_attachment_policy(),
                    "chatCleanup": self.chat_spaces.snapshot(),
                    "managedWorkspaceRoot": str(self.managed_workspace_root) if self.managed_workspace_root is not None else None,
                    "defaultWorkspace": str(self.default_workspace) if self.default_workspace is not None else '',
                    "workspaceLocationError": self.workspace_location_error,
                    "windowTitle": self.notifier.window_title,
                    "window": self.window_state(),
                    "extensionImportProtocol": 1, "extensionImport": self.extensions.pending_import(),
                    "upgradeProtocol": 1, "upgradeRestore": self.upgrade.restore,
                    "upgradeWarning": self.upgrade.warning,
                    "appearance": self.appearance.snapshot(),
                    "layout": self.layout_preferences.snapshot(),
                    "inputCompatibility": self.input_compatibility_snapshot(),
                    "extensions": extension_catalog['extensions'],
                    "extensionWarnings": extension_catalog['warnings'],
                    "launcher": self.launcher_details,
                    "executionMode": self.execution_mode,
                    "executionModeProtocol": EXECUTION_MODE_PROTOCOL,
                    "appUpdate": self.app_updates.snapshot(),
                    "appRegistration": self.registration.snapshot(),
                    "appUpdateWarning": self.update_warning,
                    **self.shutdown_status()}

    def draft_snapshot(self):
        """Keep saved archives on disk while excluding them from UI autosaves."""
        with self.lock:
            result = self.drafts.snapshot()
            archived = []
            for row in result['entries']:
                sid = row['id']
                item = self.sessions.get(sid)
                if (item is not None and item.get('kind', 'work') == 'work'
                        and self.session_visibility.contains(sid)
                        and not item.get('_deleting') and not item.get('_removingFromList')
                        and sid not in self.chat_spaces.pending):
                    archived.append(sid)
            return {**result, 'archivedIds': archived}

    def save_draft(self, data):
        """Ignore late archived autosaves; only active work needs draft storage."""
        with self.lock:
            payload = data
            skip_archived = False
            for key in ('id', 'selectedId'):
                value = data.get(key)
                if value in ('home', 'home:chat', 'home:work'):
                    continue
                item = self.sessions.get(value) if isinstance(value, str) else None
                archived_work = (item is not None and item.get('kind', 'work') == 'work'
                    and self.session_visibility.contains(value)
                    and not item.get('_deleting') and not item.get('_removingFromList')
                    and value not in self.chat_spaces.pending)
                if archived_work:
                    # A queued autosave may arrive after the task was hidden.
                    # Use index metadata only, without reopening its history.
                    if key == 'id':
                        skip_archived = True
                    if key == 'selectedId':
                        payload = {**data, 'selectedId': 'home:work'}
                else:
                    self._session_entry_locked(value)
            if skip_archived:
                # Do not touch draft contents, attachments or the database:
                # archived work must not hold up a request, exit or update.
                # Existing drafts remain available after explicit restoration.
                return {'id': data['id'], 'revision': 0,
                        'skipped': True, 'reason': 'archived_work'}
            item = self.sessions.get(data.get('id'), {})
            for name in ('draft', 'stash'):
                entry = data.get(name)
                paths = entry.get('attachments', []) if isinstance(entry, dict) else []
                for path in paths if isinstance(paths, list) else []:
                    owner = self.attachment_store.owner(path)
                    if owner and (owner in self.chat_spaces.pending or self.sessions.get(owner, {}).get('kind') == 'chat') and owner != item.get('id'):
                        raise ValueError('다른 일반 대화의 첨부 사본을 사용할 수 없어요.')
            return self.drafts.update(payload)

    def attachment_references(self):
        """Caller holds app.lock. Do not hydrate old conversation bodies."""
        from .bookmark_references import copy_paths
        paths = self.drafts.reference_paths()
        for item in self.sessions.values():
            paths.update(item.get('attachments', []))
            for message in item.get('messages', []):
                paths.update(message.get('files', []))
        with self.dispatch.queue.lock:
            if self.dispatch.queue.warning:
                raise ValueError('예약 기록을 확인하지 못해 첨부 정리를 보류했어요. 기존 파일은 유지됩니다.')
            for kind in ('queue', 'schedules'):
                for row in self.dispatch.queue.data[kind]:
                    paths.update(row.get('attachments', []))
                    paths.update(copy_paths(row.get('text')))
        for state in (self.upgrade.restore, self.upgrade.pending):
            if state:
                for kind in ('drafts', 'stashes'):
                    for row in (state.get('snapshot') or {}).get(kind, []):
                        paths.update(row.get('attachments', []))
                        paths.update(copy_paths(row.get('text')))
        if self.upgrade.warning:
            raise ValueError('이전 초안 보관을 확인하지 못해 첨부 정리를 보류했어요.')
        return paths

    def window_state(self):
        available = self.tray is not None and self.tray.available is True
        return {**self.ui_health.startup_snapshot(),
                'traySupported': available, 'hideSupported': available and self.notifier.native_state['supported'],
                'reopenSupported': self._open_window_callback is not None,
                'mode': 'desktop' if self._desktop_window is not None else 'headless',
                'engine': 'WebView2' if self._desktop_window is not None else None,
                'closeBehavior': 'background' if available else 'quit' if self._desktop_window is not None else 'browser'}

    def hide_window(self):
        if not self.window_state()['hideSupported']:
            return {'hidden': False, 'supported': False, 'message': '트레이 연결을 확인하지 못했습니다. 현재 창에서 계속 사용해 주세요.'}
        self.notifier.bind()
        hidden = self.notifier.set_visible(False)
        return {'hidden': hidden, 'supported': True,
                'message': '트레이에서 계속 실행합니다.' if hidden else '앱 창을 확인하지 못했습니다. 창의 X를 눌러 닫아도 업무는 계속됩니다.'}

    def update_tray(self):
        if self.tray is not None:
            self.tray.update(running=sum(item['state'] in {'starting', 'running'} or
                             any(task['state'] == 'running' for task in self._background_public(item)['backgroundTasks'])
                             for item in self.visible_sessions()),
                             waiting=attention_snapshot(self.visible_sessions())['total'])

    def attention(self):
        with self.lock:
            from .desktop_notifications import notification_id
            visible = self.visible_sessions()
            pending = attention_snapshot(visible)
            for item in pending['items']:
                item['notificationId'] = notification_id(item['sessionId'], 'attention', item['id'])
            return {**pending,
                    'sessions': [{'id': row['id'], 'kind': row.get('kind', 'work'), 'state': row['state'], 'seq': row.get('seq', 0),
                                  'lastActivityAt': last_activity_at(row),
                                  'resultReceipt': normalize_result_receipt(row.get('resultReceipt')),
                                  **self._background_public(row),
                                  **self._work_title_metadata(row)} for row in visible],
                    'pendingHistoryCount': sum(bool(item.get('_historyMetadataPending')) for item in visible),
                    'native': self.notifier.native_state, 'windowTitle': self.notifier.window_title,
                    'windowTheme': self.notifier.theme_state, 'desktop': {
                        **self.desktop.snapshot(archived=self.session_visibility.hidden if self.sessions else ()),
                        'nativeAvailable': bool((self._desktop_window and self._desktop_window.notification_available)
                                                or (self.tray and self.tray.available))},
                    'navigation': self._navigation,
                    'extensionImport': self.extensions.pending_import(),
                    'upgrade': self.upgrade.status()['upgrade'] if hasattr(self, 'upgrade') else None}

    def shutdown_status(self):
        with self._lifecycle:
            return {'closing': self._shutdown_state != 'running',
                    'closed': self._shutdown_state == 'closed',
                    'shutdownState': self._shutdown_state,
                    'shutdownIssues': [dict(issue) for issue in self._shutdown_issues]}

    def _require_running(self):
        # Called under self.lock, matching operation() admission order.
        with self._lifecycle:
            if self._shutdown_state != 'running':
                raise AppClosing('앱을 종료하고 있습니다. 새 작업은 시작하지 않았습니다.')

    def _quit_activity(self):
        active = []
        for item in self.sessions.values():
            bridge = item.get('bridge')
            pending = getattr(bridge, 'pending', None)
            if (item.get('state') in {'starting', 'running', 'stopping', 'approval', 'question'}
                    or item.get('requests') or item.get('choice')
                    or any(item.get(key) for key in ('_connecting', '_modelUpdating', '_permissionUpdating', '_restarting',
                                                     '_stopAdmission', '_dispatchClaim', '_choiceAnswerClaim', '_observationPending'))
                    or getattr(bridge, 'busy', False) is True
                    or getattr(bridge, 'has_background_tasks', False) is True
                    or getattr(bridge, 'stopping', False) is True and self.stop_state(item) == 'stopping'
                    or isinstance(pending, dict) and bool(pending)
                    or item['id'] in self.dispatch.steering):
                active.append(item['id'])
        return {'activeTaskCount': len(active), 'activeOperationCount': self._active_operations}

    def begin_quit_confirmation(self, *, replace=False):
        with self.lock:
            current = self._quit_confirmation
            if not replace and current and current['expires'] > time.monotonic():
                return current['id']
            identifier = secrets.token_hex(16)
            self._quit_confirmation = {'id': identifier, 'expires': time.monotonic() + 300,
                'resolved': threading.Event(), 'completed': threading.Event(),
                'confirmed': None, 'result': None}
            return identifier

    def discard_quit_confirmation(self, identifier):
        with self.lock:
            if self._quit_confirmation and self._quit_confirmation['id'] == identifier:
                self._quit_confirmation = None
                return True
            return False

    def resolve_quit_confirmation(self, identifier, confirmed):
        if type(confirmed) is not bool:
            raise ValueError('종료 확인 여부를 확인해 주세요.')
        with self.lock:
            current = self._quit_confirmation
            if (not isinstance(identifier, str) or not re.fullmatch(r'[0-9a-f]{32}', identifier)
                    or not current or current['id'] != identifier or current['expires'] <= time.monotonic()):
                raise BridgeError('quit_confirmation_expired',
                    '종료 확인 요청이 만료되었습니다. 앱 종료를 다시 선택해 주세요.', '앱 종료 다시 선택')
            self._quit_confirmation = None
            current['confirmed'] = confirmed
            current['resolved'].set()
        try:
            result = (self.request_quit(confirmed=True) if confirmed else
                      {'ok': True, 'cancelled': True, **self.shutdown_status()})
            current['result'] = result
            return result
        finally:
            current['completed'].set()

    def request_quit(self, *, confirmed=False):
        if type(confirmed) is not bool:
            raise ValueError('종료 확인 여부를 확인해 주세요.')
        # Activity check and admission close share the operation() lock order.
        # A cancelled confirmation must leave every service and queue intact.
        with self.lock:
            with self._lifecycle:
                if self._shutdown_state == 'running' and not confirmed:
                    activity = self._quit_activity()
                    if activity['activeTaskCount'] or activity['activeOperationCount']:
                        return {'ok': False, 'code': 'quit_confirmation_required', 'confirmationRequired': True,
                            'message': '작업 중인 내용이 있습니다. 그래도 종료하시겠습니까?',
                            **activity, **self.shutdown_status()}
                if self._shutdown_state in {'running', 'failed'}:
                    self._shutdown_state = 'closing'
        succeeded = self.close(force=True)
        return {'ok': succeeded, **self.shutdown_status(), **({} if succeeded else {
            'error': '앱에서 시작한 작업의 종료를 확인하지 못했습니다. 현재 상태를 확인한 뒤 종료를 다시 시도해 주세요.'})}

    @contextmanager
    def operation(self, *, upgrade_change=False):
        """Admit mutations before shutdown; drain accepted requests before close.

        The lifecycle condition is separate from the session lock so bootstrap
        remains available while a CLI connection is being stopped.
        """
        # Match the handoff commit barrier's lock order. Never retain either
        # lock while executing a request or waiting for CLI/process cleanup.
        with self.lock:
            with self._lifecycle:
                if self._shutdown_state != 'running':
                    raise AppClosing('앱을 종료하고 있습니다. 종료가 끝난 뒤 실행 아이콘으로 다시 열어 주세요.')
                if upgrade_change and self.upgrade.blocks_work():
                    raise AppClosing('작업 중지 후 업데이트를 준비하고 있습니다. 전환을 취소하면 다시 작업할 수 있어요.')
                self._active_operations += 1
                if upgrade_change:
                    self.upgrade.invalidate()
        try:
            yield
        finally:
            with self._lifecycle:
                self._active_operations -= 1
                self._lifecycle.notify_all()

    @staticmethod
    def clean_title(value):
        if not isinstance(value, str) or not value.strip() or len(value.strip()) > 100 or any(ord(c) < 32 for c in value):
            raise ValueError('업무 이름을 줄바꿈 없이 1~100자로 입력해 주세요.')
        return value.strip()

    def unique_title(self, value, exclude=None):
        """Caller holds the session lock; display names never change folder paths."""
        value = self.clean_title(value)
        key = lambda title: unicodedata.normalize('NFC', title).casefold()
        used = {key(row['title']) for row in self.visible_sessions() if row['id'] != exclude}
        if key(value) not in used:
            return value
        numbered = re.search(r' \(([2-9]|[1-9][0-9]+)\)$', value)
        base = value[:numbered.start()] if numbered else value
        start = int(numbered[1]) + 1 if numbered else 2
        for number in range(start, start + MAX_SESSIONS + 1):
            suffix = f' ({number})'
            candidate = base[:100-len(suffix)].rstrip() + suffix
            if key(candidate) not in used:
                return candidate
        raise ValueError('업무 이름을 구분할 수 없습니다. 다른 이름을 입력해 주세요.')

    @staticmethod
    def _work_title_metadata(item):
        if item.get('kind', 'work') != 'work':
            return {}
        return {'title': item['title'], 'titleRevision': item.get('titleRevision', 0)}

    def pending_work_title(self, sid, run_id):
        with self.lock:
            item = self.sessions.get(sid)
            return bool(run_id and self._shutdown_state == 'running' and self._event_current(sid) and not item.get('_removingFromList')
                        and item.get('kind', 'work') == 'work' and item.get('titleSource') == 'default'
                        and item.get('titleRevision') == 0 and item.get('_pendingWorkTitleRun') == run_id)

    def apply_work_title(self, sid, run_id, candidate):
        """Apply a model proposal once, only to the originating work's first request."""
        if not isinstance(candidate, str) or not candidate.isprintable():
            return False
        try:
            candidate = self.clean_title(candidate)
        except ValueError:
            return False
        with self.lock:
            if self.history.warning or not self.pending_work_title(sid, run_id):
                return False
            item = self.get(sid)
            self._save_session_details(item, title=candidate, source='generated')
            return True

    def create(self, workspace='', trusted=False, *, managed=False, title=None, managed_root=None, kind='work'):
        if kind not in {'work', 'chat'}:
            raise ValueError('일반 대화 또는 업무를 선택해 주세요.')
        if kind == 'chat':
            if workspace or managed_root is not None or managed:
                raise ValueError('일반 대화의 저장 공간은 앱이 관리합니다. 작업 폴더를 지정하지 마세요.')
            with self.lock:
                self._check_session_capacity()
                sid = str(uuid.uuid4())
                root = self.chat_spaces.create(sid)
                now = time.time()
                item = {'id': sid, 'kind': 'chat', 'runtimeProfile': CHAT_PROFILE,
                        'workspace': str(root), 'title': self.unique_title(self.clean_title(title) if title else '새 대화'),
                        'created': now, 'updated': now, 'lastActivityAt': now, 'pinned': False, 'messages': [], 'state': 'idle',
                        'seq': 0, 'events': [], 'requests': {}, 'sessionId': None, 'bridge': None,
                        'trusted': True, 'attachments': [], 'artifacts': [], 'lastRunId': None, 'modelOverride': None}
                self.sessions[sid] = item
                try:
                    self.save(sid)
                except (OSError, ValueError):
                    self.sessions.pop(sid, None)
                    self.chat_spaces.begin_delete(sid, str(root))
                    raise
                return self.public(item)
        if trusted is not True:
            raise ValueError("이 폴더의 Claude 설정·후크·MCP 실행에 동의해 주세요.")
        if type(managed) is not bool:
            raise ValueError('새 업무 폴더 사용 여부를 확인해 주세요.')
        if managed_root is not None and (not managed or not isinstance(managed_root, str) or not managed_root
                                         or not Path(managed_root).is_absolute() or '..' in Path(managed_root).parts):
            raise ValueError('새 업무를 만들 저장 폴더를 선택해 주세요.')
        title_source = 'manual' if title is not None else 'default'
        title = self.clean_title(title) if title is not None else '새 업무'
        with self.lock:
            self._check_session_capacity()
            title = self.unique_title(title)
            sid = str(uuid.uuid4())
            if managed:
                # The displayed title is never interpreted as a filesystem path.
                if managed_root is not None:
                    base = folder(workspace_path(Path(managed_root)))
                    if self.demo and not base.is_relative_to(self.state.resolve(strict=True)):
                        raise ValueError('체험 모드에서는 체험용 저장 위치 안에만 새 업무를 만들 수 있습니다.')
                else:
                    if self.managed_workspace_root is None:
                        raise ValueError(self.workspace_location_error or DESKTOP_UNAVAILABLE)
                    base = workspace_path(self.managed_workspace_root.absolute())
                    if self._isolated_workspace_root:
                        base.mkdir(parents=True, exist_ok=True)
                    else:
                        # A disconnected/removed Desktop must not be silently recreated.
                        folder(self.default_workspace)
                        base.mkdir(exist_ok=True)
                base = workspace_path(base.resolve(strict=True))
                if base.is_relative_to(self.chat_spaces.root):
                    raise ValueError('일반 대화 전용 공간은 업무 폴더로 사용할 수 없습니다.')
                root = workspace_path(base / (time.strftime('%Y-%m-%d') + '-' + sid[:8]))
                if root.parent != base:
                    raise ValueError('새 업무 폴더 위치를 확인하지 못했습니다.')
                root.mkdir(exist_ok=False)
                root = root.resolve(strict=True)
            else:
                root = folder(workspace)
                if root.is_relative_to(self.chat_spaces.root):
                    raise ValueError('일반 대화 전용 공간은 업무 폴더로 사용할 수 없습니다.')
            now = time.time()
            item = {"id": sid, "kind": "work", "runtimeProfile": "work", "workspace": str(root), "title": title, "titleSource": title_source, "titleRevision": 0, "created": now, "updated": now, "lastActivityAt": now, "pinned": False,
                    "messages": [], "state": "idle", "seq": 0, "events": [], "requests": {},
                    "sessionId": None, "bridge": None, "trusted": True, "attachments": [], "artifacts": [], "lastRunId": None,
                    "modelOverride": None}
            self.workspace_preferences.approve(item["workspace"])
            self.sessions[sid] = item
            self.save(sid)
        return self.public(item)

    def update_session(self, sid, data):
        if not {'title', 'pinned'} & data.keys():
            raise ValueError('변경할 업무 이름 또는 고정 여부를 선택해 주세요.')
        title = self.clean_title(data['title']) if 'title' in data else None
        if 'pinned' in data and type(data['pinned']) is not bool:
            raise ValueError('업무 고정 여부를 확인해 주세요.')
        with self.lock:
            item = self.get(sid)
            if self.history.warning:
                raise ValueError(self.history.warning)
            self._save_session_details(item, title=title, pinned=data.get('pinned'), source='manual')
            return self.public(item)

    def _save_session_details(self, item, *, title, source, pinned=None):
        # Caller holds the session lock across ownership check, write and notification.
        sid = item['id']
        keys = ('title', 'pinned', 'updated', 'titleSource', 'titleRevision', 'lastActivityAt')
        previous = {key: item[key] for key in keys if key in item}
        # Freeze legacy fallback before a name/pin update changes `updated`.
        item['lastActivityAt'] = last_activity_at(item)
        title_changed = False
        if title is not None:
            effective = self.unique_title(title, sid)
            if item.get('kind', 'work') == 'work' and (effective != item['title'] or source != item.get('titleSource')):
                title_changed = True
                item['titleSource'] = source
                item['titleRevision'] = item.get('titleRevision', 0) + 1
            item['title'] = effective
        if pinned is not None:
            item['pinned'] = pinned
        if source != 'generated':
            item['updated'] = time.time()
        try:
            self.save(sid)
        except (OSError, ValueError):
            for key in keys:
                if key not in previous:
                    item.pop(key, None)
            item.update(previous)
            raise
        if title_changed:
            item.pop('_pendingWorkTitleRun', None)
            if source != 'generated':
                self.work_titles.cancel(sid)
            self.emit(sid, 'title_updated', {'id': sid, **self._work_title_metadata(item)})

    def reorder_session(self, sid, target, position):
        with self.lock:
            if self.history.warning:
                raise ValueError(self.history.warning)
            if not isinstance(sid, str) or not isinstance(target, str):
                raise ValueError('이동할 업무를 다시 선택해 주세요.')
            if self.session_groups.warning:
                raise ValueError(self.session_groups.warning)
            if self.session_groups.group_for(sid) != self.session_groups.group_for(target):
                raise ValueError('같은 폴더 안에서 업무 순서를 변경해 주세요. 다른 폴더로 옮길 때는 업무를 폴더로 끌어 놓아 주세요.')
            return {'ok': True, 'sessionOrder': self.session_order.move(
                self.visible_sessions(), sid, target, position)}

    def change_session_groups(self, data):
        with self.lock:
            if self.history.warning or self.session_visibility.warning:
                raise ValueError(self.history.warning or self.session_visibility.warning)
            visible_ids = {item['id'] for item in self.visible_sessions() if not item.get('_removingFromList') and item.get('kind', 'work') == 'work'}
            snapshot = self.session_groups.change(data, visible_ids)
            result = {'ok': True, 'sessionGroups': snapshot}
            if data.get('action') == 'create':
                result['groupId'] = snapshot['groups'][-1]['id']
            return result

    def visible_sessions(self):
        return [item for item in self.sessions.values() if not self.session_visibility.contains(item['id']) and item['id'] not in self.chat_spaces.pending and not item.get('_deleting')]

    def extension_workspaces(self, session_id=None):
        """An on-demand metadata view; never switches a task or grants trust."""
        with self.lock:
            rows = [item for item in self.visible_sessions()
                    if item.get('kind', 'work') == 'work' and not item.get('_removingFromList')]
            if session_id is not None:
                if not isinstance(session_id, str) or not session_id:
                    raise ValueError('설치할 업무를 목록에서 선택해 주세요.')
                row = next((item for item in rows if item['id'] == session_id), None)
                if row is None:
                    raise ValueError('선택한 업무를 찾을 수 없습니다. 업무 목록을 다시 열어 주세요.')
                return {key: row.get(key) for key in ('id', 'title', 'workspace')}
            return [{key: row.get(key) for key in ('id', 'title', 'workspace')}
                    for row in self.session_order.ordered(rows)]

    def _check_session_capacity(self, *, restoring=False):
        """The 500-task limit applies to the working list, not preserved history."""
        if self.history.warning or self.session_visibility.warning:
            raise ValueError(self.history.warning or self.session_visibility.warning)
        if sum(not self.session_visibility.contains(sid) for sid in self.sessions) >= MAX_SESSIONS:
            raise ValueError('업무 목록이 500개입니다. 사용하지 않는 업무를 목록에서 보관한 뒤 다시 시도해 주세요. 대화와 파일은 유지됩니다.')
        if not restoring and len(self.sessions) >= MAX_STORED_SESSIONS:
            raise ValueError('보관 기록의 안전한 처리 한도에 도달했습니다. 기존 기록은 삭제하지 않았습니다.')

    def archived_sessions(self, query='', offset=0, limit=50):
        """Search only bounded index metadata; never open conversation bodies."""
        if not isinstance(query, str) or len(query) > 200:
            raise ValueError('검색어는 200자 이내로 입력해 주세요.')
        if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError('보관 목록의 페이지 범위를 확인해 주세요.')
        with self.lock:
            if self.session_visibility.warning:
                raise ValueError(self.session_visibility.warning)
            needle = unicodedata.normalize('NFC', query.strip()).casefold()
            rows = [item for sid, item in self.sessions.items() if self.session_visibility.contains(sid)
                    and sid not in self.session_visibility.pending and item.get('kind', 'work') == 'work'
                    and (not needle or needle in unicodedata.normalize('NFC',
                         item['title'] + '\n' + item['workspace']).casefold())]
            rows.sort(key=lambda item: (-item.get('updated', item['created']), item['id']))
            return {'sessions': [{key: item.get(key) for key in ('id', 'title', 'workspace', 'created', 'updated')}
                                 | {'hasClaudeSession': bool(item.get('sessionId'))} for item in rows[offset:offset+limit]],
                    'total': len(rows), 'offset': offset, 'limit': limit,
                    'activeCount': len(self.sessions) - sum(sid in self.sessions for sid in self.session_visibility.hidden),
                    'activeLimit': MAX_SESSIONS, 'warning': self.history.warning}

    def restore_session(self, sid):
        """Restore the list and recorded folder consent; never resume work."""
        with self.lock:
            if sid not in self.sessions:
                raise ValueError('복원할 업무를 찾지 못했습니다.')
            if not self.session_visibility.contains(sid):
                return {'ok': True, 'restored': False, 'session': self.public(self.sessions[sid])}
            self._check_session_capacity(restoring=True)
            item = self.get(sid, _internal=True)  # Validate before changing visibility.
            if item.get('_removingFromList'):
                raise ValueError('업무 목록을 정리하고 있습니다. 잠시 뒤 복원해 주세요.')
            self.session_visibility.set_hidden(sid, False)
            item['trusted'] = self.workspace_preferences.approved(item['workspace'])
            self._validate_remembered_trust(item)
            return {'ok': True, 'restored': True, 'session': self.public(item)}

    def _check_archived_delete(self, sid):
        """Check under app.lock. Never close or stop a connection to make deletion possible."""
        visibility = self.session_visibility
        if self.history.warning or visibility.warning:
            raise ValueError(self.history.warning or visibility.warning)
        if (not isinstance(sid, str) or sid not in self.sessions or not visibility.contains(sid)
                or sid in visibility.pending or sid in self.chat_spaces.pending
                or self.sessions[sid].get('kind', 'work') != 'work'):
            raise ValueError('보관한 업무만 완전히 삭제할 수 있어요. 목록을 다시 확인해 주세요.')
        item = self.get(sid, _internal=True)
        if (item.get('kind', 'work') != 'work' or item.get('runtimeProfile', 'work') != 'work'
                or item.get('bridge') is not None or item.get('state') not in ('idle', 'done', 'error', 'stopped')
                or any(item.get(key) for key in ('_deleting', '_removingFromList', '_connecting', '_restarting',
                    '_modelUpdating', '_permissionUpdating', '_dispatchClaim', '_choiceAnswerClaim',
                    '_observationPending', '_idleReleasing', '_capacityReservation', 'pendingRunId',
                    'requests', 'choice', '_runTimer'))
                or (item.get('verification') or {}).get('state') in {'checking', 'needs-review'}
                or sid in self._handoff_jobs or self._chat_io.get(sid)
                or any(task.get('state') == 'running' for task in (item.get('backgroundTaskState') or {}).get('tasks', []))):
            raise ValueError('진행 중인 작업이나 확인할 요청이 있어요. 목록에 복원해서 확인한 뒤 삭제해 주세요.')
        self.dispatch.require_deletable(sid)

    def _remove_archived_index(self, sid):
        # The deletion intent is durable before the index is changed. Do not
        # unlink a body until the index has actually been committed without it.
        if (sid not in self.session_visibility.pending or self.history.warning or sid in self.chat_spaces.pending
                or self.sessions.get(sid, {}).get('kind', 'work') != 'work'):
            raise ValueError('삭제할 업무 기록을 확인하지 못했어요.')
        self.sessions.pop(sid, None)
        self._history_access.pop(sid, None)
        self._external_sync_probe_cache.pop(sid, None)
        self._answer_branch_previews.pop(sid, None)
        for key, row in list(self._recovery_handoff_previews.items()):
            if row['sourceTaskId'] == sid:
                self._recovery_handoff_previews.pop(key)
        self.save(sid)

    def _delete_archived_attachments(self, sid):
        with self.lock:
            protected = self.upgrade.delete_session(sid)
        store = self.attachment_store
        if not store.has_session_copies(sid):
            store.delete_session(sid)
            return
        # Work (unlike chat) can reuse an uploaded path. Check detached
        # histories one at a time, without moving them into the active LRU.
        with self.lock:
            # A loaded task can leave the LRU during the scan.
            protected.update(path for row in self.sessions.values() for msg in row.get('messages', [])
                             for path in msg.get('files', []) if store.owner(path) == sid)
            cold = [{key: row[key] for key in ('id', 'kind', 'runtimeProfile') if key in row}
                    for row in self.sessions.values() if row.get('_historyUnloaded') and row.get('kind') != 'chat']
        for other in cold:
            try:
                body = self.history.read_body(other)
            except FileNotFoundError:
                with self.lock:
                    if other['id'] in self.sessions:
                        raise
                continue
            except (KeyError, TypeError, AttributeError, RecursionError) as exc:
                raise ValueError('다른 업무의 첨부 기록을 확인하지 못해 정리를 보류했어요.') from exc
            protected.update(path for msg in body['messages'] for path in msg.get('files', [])
                             if store.owner(path) == sid)
        with self.lock:
            protected.update(self.attachment_references())
            store.delete_session(sid, protected_paths=protected)

    def _cleanup_archived_session(self, sid):
        # Do not acquire the bookmark writer under app.lock (opposite order
        # during a bookmark change). Every step can run again after interruption.
        self.project_previews.close_owner(sid)
        self.dispatch.delete_session(sid)
        self.extension_tasks.delete_session(sid)
        self.workspace_preferences.delete_session(sid)
        self.drafts.delete_session(sid, home='home:work')
        self.message_library.delete_session(sid)
        self.desktop.delete_session(sid)
        self.progress_logs.delete_session(sid)
        self.file_diffs.delete_session(sid)
        self.result_file_access.discard(sid)
        self._delete_archived_attachments(sid)
        safe(self.state / 'history-sessions' / (sid + '.json')).unlink(missing_ok=True)
        with self.lock:
            self.session_order.delete_session(sid)
            if self.session_groups.warning:
                raise ValueError(self.session_groups.warning)
            if self.session_groups.group_for(sid) is not None:
                self.session_groups.change({'action': 'move', 'id': sid, 'groupId': None}, {sid})
            self.session_visibility.finish_delete(sid)

    def delete_archived_session(self, sid, confirmed=False):
        if confirmed is not True:
            raise ValueError('보관한 업무의 완전 삭제 안내를 확인해 주세요.')
        committed = False
        try:
            with self.lock:
                self._check_archived_delete(sid)
                self.session_visibility.begin_delete(sid)
                committed = True
                self._remove_archived_index(sid)
            self._cleanup_archived_session(sid)
        except (OSError, ValueError):
            if not committed:
                raise
            return {'ok': True, 'deletedId': sid, 'cleanupPending': True,
                    'message': '업무를 삭제했어요. 남은 기록은 다음 앱 실행 때 다시 정리합니다.'}
        return {'ok': True, 'deletedId': sid, 'cleanupPending': False}

    def retry_archived_cleanup(self):
        if self.session_visibility.warning or self.history.warning:
            return
        deadline = time.monotonic() + .5
        pending = list(self.session_visibility.pending)
        # One locked file must not starve the same records on every launch.
        for sid in secrets.SystemRandom().sample(pending, min(20, len(pending))):
            if time.monotonic() > deadline:
                break
            try:
                with self.lock:
                    # A crash may leave either the old index, an orphaned body,
                    # or neither. Never purge a foreign or malformed body.
                    path = safe(self.state / 'history-sessions' / (sid + '.json'))
                    if path.exists():
                        self.history.read_body({'id': sid, 'kind': 'work', 'runtimeProfile': 'work'})
                    elif sid in self.sessions and not self.history.migrate:
                        continue
                    self.dispatch.require_deletable(sid)
                    self._remove_archived_index(sid)
                self._cleanup_archived_session(sid)
            except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
                continue

    def hide_session(self, sid, confirmed=False):
        """Remove a list entry only after proving no work would be orphaned."""
        if confirmed is not True:
            raise ValueError('업무 목록 삭제 안내를 확인해 주세요.')
        with self.lock:
            if self.sessions.get(sid, {}).get('kind') == 'chat':
                raise ValueError('일반 대화는 전용 공간과 함께 삭제해야 합니다.')
            if self.session_visibility.contains(sid):
                return {'ok': True, 'hiddenId': sid, 'historyPreserved': True}
            item = self.get(sid)
            if self.session_visibility.warning:
                raise ValueError(self.session_visibility.warning)
            if (item.get('state') in {'starting', 'running', 'approval', 'question'}
                    or any(item.get(key) for key in ('_connecting', '_modelUpdating', '_permissionUpdating', '_dispatchClaim', '_choiceAnswerClaim', '_observationPending'))
                    or item.get('requests') or item.get('choice')
                    or (item.get('verification') or {}).get('state') in {'checking', 'needs-review'}
                    or sid in self.dispatch.steering):
                raise ValueError('진행 중인 작업이나 답변·승인 대기를 먼저 마쳐 주세요. 자동으로 중지하지 않습니다.')
            pending = self.dispatch.queue.snapshot(sid)
            if self.dispatch.error or pending.get('warning'):
                raise ValueError('대기·예약 상태를 확인하지 못했습니다. 해당 상태를 확인한 뒤 목록에서 삭제해 주세요.')
            if any(row['status'] in {'queued', 'dispatching', 'submitted', 'needs_review'} for row in pending['queue']):
                raise ValueError('이어 할 일에 남은 요청을 먼저 완료하거나 취소해 주세요.')
            if any(row['enabled'] or row.get('pausedByUser') or row.get('nextRunAt') is not None
                   for row in pending['schedules']):
                raise ValueError('실행 예약을 먼저 취소해 주세요. 일시 정지한 예약도 유지되고 있습니다.')
            bridge = item.get('bridge')
            if bridge and (getattr(bridge, 'busy', False) or getattr(bridge, 'pending', None)
                           or getattr(bridge, 'has_background_tasks', False) is True
                           or getattr(bridge, 'stopping', False)
                           and getattr(bridge, 'cleanup_complete', False) is not True):
                raise ValueError('현재 연결의 작업 또는 종료가 끝난 뒤 목록에서 삭제해 주세요.')
            item['_removingFromList'] = True
        try:
            # Release only the idle CLI owned by this app, outside the session
            # lock so its final reader callbacks can finish normally.
            # Native task evidence may arrive after the removal reservation.
            # Recheck before close(), which would also stop background work.
            if getattr(bridge, 'has_background_tasks', False) is True:
                raise ValueError('백그라운드 작업이 끝난 뒤 목록에서 삭제해 주세요. 자동으로 중지하지 않습니다.')
            if bridge and getattr(bridge, 'cleanup_complete', False) is not True:
                if bridge.close() is not True or getattr(bridge, 'cleanup_complete', False) is not True:
                    raise ValueError('기존 연결의 종료를 확인하지 못해 목록을 유지했습니다. 잠시 뒤 다시 시도해 주세요.')
            with self.lock:
                # A final reader callback can still arrive during close(). If
                # it reports a decision, retain the task for explicit review.
                if (item.get('state') in {'starting', 'running', 'approval', 'question'}
                        or item.get('requests') or item.get('choice')
                        or (item.get('verification') or {}).get('state') in {'checking', 'needs-review'}):
                    raise ValueError('연결을 마무리하는 동안 확인할 내용이 도착해 목록을 유지했습니다. 업무 내용을 확인해 주세요.')
                self.session_visibility.set_hidden(sid, True)
                item.pop('_pendingWorkTitleRun', None)
                self.work_titles.cancel(sid)
                item['bridge'] = None
                item['trusted'] = False
                if self._navigation and self._navigation.get('sessionId') == sid:
                    self._navigation = None
                if self._viewed_session == sid:
                    self._viewed_session, self._viewed_until = None, 0
                self.update_tray()
                if hasattr(self, 'desktop'):
                    self.desktop.cancel_pending_session(sid)
                    self.desktop.retain_attention(attention_snapshot(self.visible_sessions())['items'])
                return {'ok': True, 'hiddenId': sid, 'historyPreserved': True}
        finally:
            with self.lock:
                item.pop('_removingFromList', None)

    def _begin_observation(self, item, phase, run_id):
        """Reserve one run boundary under app.lock, without changing its result."""
        ticket = {'phase': phase, 'runId': run_id, 'workspace': item['workspace'],
                  'bridge': item.get('bridge'), 'done': threading.Event()}
        item['_observationPending'] = ticket
        with self._lifecycle:
            self._active_observations += 1
        return ticket

    def _end_observation(self, item, ticket):
        with self.lock:
            if item.get('_observationPending') is ticket:
                item.pop('_observationPending', None)
            ticket['done'].set()
        with self._lifecycle:
            self._active_observations -= 1
            self._lifecycle.notify_all()

    def _observation_current(self, item, ticket):
        sid = item['id']
        return (self.sessions.get(sid) is item and self._shutdown_state != 'closed'
                and item.get('_observationPending') is ticket
                and item['workspace'] == ticket['workspace']
                and item.get('bridge') is ticket['bridge']
                and not item.get('_deleting') and sid not in self.chat_spaces.pending
                and not self.session_visibility.contains(sid))

    def _finish_observation(self, root, run_id, before):
        """Finite filesystem work; caller must not hold app.lock."""
        writes = {path.as_posix(): change for path, change in before.writes.items()}
        after = self._capture_observation(root, run_id, finishing=True, writes=writes,
                                          observe_commands=bool(before.commands),
                                          conflict_paths=tuple(path.as_posix() for path in before.foreign_writes))
        if before.commands:
            try:
                before.observed_changes = self._observed_rows(root, self.file_diffs.candidates(root, run_id))
            except (OSError, ValueError, RuntimeError):
                after.errors += 1
                after.limited = True
        found = changes(root, before, after, run_id, time.time(), writes=writes)
        for file in found:
            counts = after.line_counts.get(os.path.normcase(file['name']))
            if counts is not None:
                file['lineCounts'] = counts
        observation = after.public() | {'limited': before.limited or after.limited,
                                       'errors': before.errors + after.errors,
                                       'attribution': 'tool',
                                       'retainedLimit': MAX_ARTIFACTS}
        return found, observation

    def _capture_observation(self, root, run_id, *, session_id=None, finishing=False, writes=None,
                             observe_commands=False, conflict_paths=()):
        # File review is best effort and must not turn a successful Claude
        # result into a hung request when a drive/cache becomes unavailable.
        failed = False
        comparison = None
        if finishing:
            try:
                comparison = self.file_diffs.finish(root, run_id, allowed_paths=writes,
                                                    observe_commands=observe_commands, conflict_paths=conflict_paths)
            except (OSError, ValueError, RuntimeError):
                failed = True
        try:
            captured = snapshot(root, paths=writes) if finishing else snapshot(root)
        except (OSError, ValueError, RuntimeError):
            captured = Snapshot(errors=1, limited=True)
        if isinstance(comparison, dict):
            captured.line_counts = comparison.get('lineCounts', {})
            if comparison.get('status') == 'unavailable' or comparison.get('observedLimited'):
                captured.limited = True
        if not finishing:
            try:
                self.file_diffs.start(root, run_id, session_id=session_id)
            except (OSError, ValueError, RuntimeError):
                failed = True
        if failed:
            captured.errors += 1
            captured.limited = True
        return captured

    def _emit_terminal(self, sid, kind, data, *, bridge=None, origin=None):
        ticket = None
        with self.lock:
            item = self.sessions.get(sid)
            if not self._event_current(sid, bridge, origin):
                return
            run_id = item.get('lastRunId')
            # File reconciliation may be slow; it is not Claude execution time.
            terminal_clock = (time.time(), time.monotonic())
        # Concurrent EOF/stop callbacks may share a run. Wait only for that
        # run's capture; never retain the app lock while it touches storage.
        while ticket is None:
            with self.lock:
                if (not self._event_current(sid, bridge, origin) or self.sessions.get(sid) is not item
                        or item.get('lastRunId') != run_id):
                    return
                pending = item.get('_observationPending')
                if pending and pending['phase'] == 'start':
                    # No prompt was written yet. A real stop/disconnect during
                    # preparation invalidates admission, not a future request.
                    pending['cancelled'] = True
                    return self._emit_event(sid, kind, data, _bridge=bridge, _origin=origin, _terminal_clock=terminal_clock)
                if pending is None:
                    before = item.get('_artifactSnapshot')
                    if before is None or kind == 'result' and self.stop_state(item) == 'stopping':
                        return self._emit_event(sid, kind, data, _bridge=bridge, _origin=origin, _terminal_clock=terminal_clock)
                    ticket = self._begin_observation(item, 'finish', run_id)
            if ticket is None:
                pending['done'].wait()
        try:
            found, observation = self._finish_observation(Path(ticket['workspace']), run_id, before)
            with self.lock:
                if (not self._observation_current(item, ticket) or item.get('lastRunId') != run_id
                        or item.get('_artifactSnapshot') is not before):
                    return
                for row in before.observed_changes:
                    name = workspace_write_name(Path(ticket['workspace']), row['path'])
                    if name is not None and Path(name) in before.foreign_writes:
                        row['conflict'] = True
                item.pop('_artifactSnapshot', None)
                item['artifacts'] = (item.get('artifacts', []) + found)[-MAX_ARTIFACTS:]
                item['observedChanges'] = ([row for row in item.get('observedChanges', [])
                                             if row.get('runId') != run_id] + before.observed_changes)[-MAX_ARTIFACTS:]
                item['artifactObservation'] = observation
                item.pop('_observationPending', None)
                # Publish state/history/queue completion together, after the
                # scan. The next request cannot run on a premature "done".
                return self._emit_event(sid, kind, data, _bridge=bridge, _origin=origin, _terminal_clock=terminal_clock)
        finally:
            self._end_observation(item, ticket)

    def results(self, sid):
        with self.lock:
            item = self.get(sid)
            result = {'artifacts': [dict(row) for row in item.get('artifacts', [])[-MAX_ARTIFACTS:]],
                      'lastRunId': item.get('lastRunId'),
                      'observation': item.get('artifactObservation'), 'workspace': item['workspace']}
            known_conflicts = {(row.get('runId'), row.get('id')) for row in item.get('observedChanges', [])
                               if row.get('conflict')}
        # Files can disappear outside Claude too. Reconcile on this read path,
        # without holding the app lock during disk access or changing history.
        root = Path(result['workspace'])
        review_failed = False
        try:
            review = self.file_diffs.list(root, session_id=sid, include_observed=True)
            result['observedChanges'] = self._observed_rows(root, review['observedChanges'])
            review_failed = bool(review.get('errors'))
            if len(review['observedChanges']) > MAX_ARTIFACTS:
                result['observation'] = dict(result.get('observation') or {}, limited=True)
            for row in result['observedChanges']:
                if (row.get('runId'), row.get('id')) in known_conflicts:
                    row['conflict'] = True
            # The bounded comparison record commits the review decision first.
            # Recover it after restart even if a later history save failed.
            known = {(row.get('runId'), os.path.normcase(row['path'])) for row in result['artifacts']}
            for run in review['runs']:
                for file in run['files']:
                    if file.get('attribution') != 'confirmed':
                        continue
                    row = self._confirmed_artifact(root, dict(file, runId=run['runId'],
                        observedAt=run.get('finishedAt') or run.get('startedAt')))
                    if (row['runId'], os.path.normcase(row['path'])) not in known:
                        result['artifacts'].append(row)
            result['artifacts'] = sorted(result['artifacts'], key=lambda row: row.get('observedAt', 0))[-MAX_ARTIFACTS:]
        except (OSError, ValueError, RuntimeError):
            result['observedChanges'] = []
            review_failed = True
        result['artifacts'], result['availability'] = available_artifacts(root, result['artifacts'])
        if review_failed:
            result['availability']['errors'] += 1
        with self.lock:
            if self.sessions.get(sid) is item and item['workspace'] == result['workspace']:
                item['observedChanges'] = result['observedChanges']
        return result

    @staticmethod
    def _observed_rows(root, rows):
        result = []
        for row in rows[:MAX_ARTIFACTS]:
            name = row.get('name')
            if not isinstance(name, str):
                continue
            path = root / name
            if workspace_write_name(root, str(path)) is not None:
                result.append(dict(row, path=str(path)))
        return result

    @staticmethod
    def _confirmed_artifact(root, row):
        name = row['name']
        path = root / name
        if workspace_write_name(root, str(path)) is None:
            raise ValueError('이 업무에서 확인할 수 없는 파일입니다.')
        result = {'path': str(path), 'name': str(Path(name)), 'runId': row['runId'],
                  'change': row['change'], 'attribution': 'confirmed',
                  'observedAt': row.get('observedAt') or row.get('finishedAt') or row.get('createdAt') or time.time(),
                  'size': row.get('afterSize') or 0}
        if isinstance(row.get('lineCounts'), dict):
            result['lineCounts'] = row['lineCounts']
        return result

    def confirm_result(self, sid, run_id, candidate_id, action):
        if (not isinstance(action, str) or action not in {'include', 'dismiss'}
                or not isinstance(run_id, str) or not isinstance(candidate_id, str)):
            raise ValueError('변경 파일을 추가하거나 제외해 주세요.')
        claim = (run_id, candidate_id)
        with self.lock:
            self._require_running()
            item = self.require_work(sid)
            root = workspace_folder(item)
            if self.history.warning:
                raise ValueError(self.history.warning)
            pending = item.setdefault('_resultReviews', set())
            if claim in pending:
                raise ValueError('이 파일의 확인 결과를 저장하고 있습니다.')
            pending.add(claim)
        try:
            resolved = self.file_diffs.resolve_candidate(root, run_id, candidate_id, session_id=sid, action=action)
            with self.lock:
                if (self.sessions.get(sid) is not item or item['workspace'] != str(root)
                        or item.get('_deleting') or self.session_visibility.contains(sid)):
                    raise ValueError('업무가 변경되었습니다. 해당 업무에서 다시 확인해 주세요.')
                if action == 'include':
                    row = self._confirmed_artifact(root, resolved)
                    artifacts = item.get('artifacts', [])
                    key = (row['runId'], os.path.normcase(row['path']))
                    if not any((old.get('runId'), os.path.normcase(old['path'])) == key for old in artifacts):
                        item['artifacts'] = (artifacts + [row])[-MAX_ARTIFACTS:]
                        self.save(sid)
            result = self.results(sid)
            self.emit(sid, 'results_changed', {key: result[key] for key in ('artifacts', 'observedChanges', 'lastRunId')})
            return result
        finally:
            with self.lock:
                item.get('_resultReviews', set()).discard(claim)

    def file_changes(self, sid, run_id=None, file_id=None, *, candidate_id=None):
        with self.lock:
            item = self.get(sid)
            root = workspace_folder(item)
            legacy_runs = {row['runId'] for field in ('messages', 'artifacts') for row in item.get(field, [])
                           if isinstance(row.get('runId'), str)}
            legacy_runs.add(item.get('lastRunId'))
        if file_id is not None:
            return self.file_diffs.get(root, run_id, file_id, session_id=sid, legacy_runs=legacy_runs,
                                       candidate_id=candidate_id)
        return self.file_diffs.list(root, run_id, session_id=sid, legacy_runs=legacy_runs, candidate_id=candidate_id)

    def fork_session(self, sid, *, preview=False):
        from .conversation_fork import assign_fork_title, prepare_fork
        with self.lock:
            if self.demo or not self.command:
                raise ValueError('실제 Claude Code 대화를 연결한 뒤 분기할 수 있어요.')
            if self.history.warning:
                raise ValueError(self.history.warning)
            if not preview:
                self._check_session_capacity()
            parent = self.require_work(sid)
            workspace_folder(parent)
            self._check_import_context(parent)
            root = runtime_context(self.command)['configRoot']
            item = prepare_fork(parent, self.info, root)
            if preview:
                return {'available': True, 'scope': 'latest',
                        'reason': '마지막 완료 기록에서 이어가요. 분기 생성만으로 AI 요청을 보내지는 않아요.'}
            item.update(bridge=None, requests={}, events=[], seq=0, state='idle',
                        trusted=self.workspace_preferences.approved(item['workspace']),
                        attachments=[], artifacts=[], lastRunId=None)
            reset_display(item)
            self.history.complete_folder_metadata(self.sessions.values(), item['workspace'])
            assign_fork_title(item, self.sessions.values())
            for message in item['messages']:
                message['entryId'] = secrets.token_hex(16)
            item.update(titleSource='branch', titleRevision=0)
            item['lastActivityAt'] = item['created']
            self.sessions[item['id']] = item
            try:
                self.save(item['id'])
            except (OSError, ValueError):
                self.sessions.pop(item['id'], None)
                raise
            return {'ok': True, 'session': self.public(item)}

    def _answer_source(self, sid, entry_id):
        """Called under both locks before and after reading a native transcript."""
        from .conversation_fork import prepare_answer
        self._require_running()
        if self.demo or not self.command:
            raise ValueError('실제 Claude Code에서 진행한 업무를 선택해 주세요.')
        self._require_cli_ready()
        self._check_session_capacity()
        parent = self.require_work(sid)
        self._check_stopping(parent)
        self._validate_remembered_trust(parent)
        self._check_import_context(parent)
        folder_path = str(workspace_folder(parent))
        if not parent.get('trusted') or not parent.get('sessionId') or parent.get('branch', {}).get('status') == 'pending':
            raise ValueError('원래 업무의 폴더와 Claude 연결을 확인해 주세요.')
        config = str(Path(runtime_context(self.command)['configRoot']).resolve())
        if (self._session_command(parent) != self.command
                or 'branch' in parent and Path(parent['branch']['configRoot']).resolve() != Path(config)
                or any(parent.get(k) for k in ('_restarting', '_permissionUpdating', '_modelUpdating'))):
            raise ValueError('원래 업무의 Claude 실행 환경과 설정을 확인해 주세요.')
        rows, question, count, snapshot = prepare_answer(parent, entry_id, config)
        signature = (entry_id, snapshot, tuple(self.command), self.info.get('version'), 'workspaceRecovery' in parent)
        return parent, config, folder_path, rows, question, count, signature

    def answer_branch(self, sid, entry_id, *, preview=False, confirmation_token=None):
        """Bind the user's confirmation to exactly one mode and one source point."""
        from . import conversation_fork, recovery_handoff
        from .progress_log import clean_text
        stale = '대화나 설정이 바뀌었거나 확인 시간이 지났어요. 답변을 다시 선택해 주세요.'
        with self.lock, self.workspace_preferences.lock:
            parent, config, folder, rows, question, count, signature = self._answer_source(sid, entry_id)
            previews = self._answer_branch_previews
            command, info = list(self.command), dict(self.info)
            source = parent['sessionId']
            recovered = 'workspaceRecovery' in parent
            if not preview:
                review = previews.get(sid)
                if (not review or not isinstance(confirmation_token, str) or not re.fullmatch('[0-9a-f]{64}', confirmation_token)
                        or not hmac.compare_digest(confirmation_token, review[0]) or review[1] != signature
                        or time.monotonic() >= review[2]):
                    raise ValueError(stale)
                # Consume before unlocking. Never downgrade a failed native fork
                # to a text excerpt, or upgrade an excerpt the user approved.
                previews.pop(sid)

        # No app lock during optional CLI probing or scanning Claude history.
        point, reason = None, ''
        prompt_digests = {} if not preview else None
        if preview or review[3] is not None:
            point, reason = conversation_fork.plan_answer(
                command, info, config, source, folder, rows, entry_id, recovered=recovered,
                prompt_digests=prompt_digests)
        if not preview and point != review[3]:
            raise ValueError(stale)

        with self.lock, self.workspace_preferences.lock:
            parent, config, folder, rows, question, count, current = self._answer_source(sid, entry_id)
            if current != signature or not preview and time.monotonic() >= review[2]:
                raise ValueError(stale)
            prefix = rows[:count]
            if not preview or point is None:
                seed = conversation_fork.answer_seed(parent, entry_id, config, point, prefix, question, prompt_digests)
            if preview:
                token = secrets.token_hex(32)
                previews.pop(sid, None)
                if len(previews) >= recovery_handoff.MAX_PREVIEWS:
                    previews.pop(next(iter(previews)))
                previews[sid] = (token, signature, time.monotonic() + recovery_handoff.PREVIEW_SECONDS, point)
                result = dict(id=sid, entryId=entry_id, confirmationToken=token, workspace=folder,
                              sourceTitle=parent['title'])
                if point is not None:
                    return dict(result, summaryMethod='native-branch', messageCount=count,
                                question=clean_text(prefix[question]['text'], 180)[0].strip() or '첨부 자료 확인 요청',
                                answer=clean_text(prefix[-1]['text'], 240)[0].strip() or '선택한 답변')
                return dict(result, summaryMethod='answer-excerpt', fallbackReason=reason,
                            summary=seed['handoff']['summary'])
            return recovery_handoff.save_history_child(self, parent, str(uuid.uuid4()), folder,
                seed.get('handoff'), '답변부터', native_seed=seed if point is not None else None)

    def _handoff_source(self, sid):
        self._require_running()
        if self.demo or not self.command:
            raise ValueError('실제 Claude Code에서 진행한 업무를 선택해 주세요.')
        item = self.require_work(sid)
        self._validate_remembered_trust(item)
        if not item.get('trusted'):
            raise ValueError('원래 업무 폴더의 연결을 확인한 뒤 이어가 주세요.')
        self._check_import_context(item)
        if self._session_command(item) != self.command:
            raise ValueError('원래 업무와 현재 Claude 실행 환경이 다릅니다. 같은 환경을 선택해 주세요.')
        bridge = item.get('bridge')
        self._check_stopping(item)
        if (item.get('state') not in ('done', 'idle', 'error', 'stopped') or item.get('pendingRunId') or item.get('choice')
                or item.get('requests') or any(item.get(key) for key in ('_connecting', '_restarting',
                    '_modelUpdating', '_permissionUpdating', '_dispatchClaim', '_observationPending',
                    '_choiceAnswerClaim', '_idleReleasing', '_stopAdmission'))
                or bridge and any(getattr(bridge, key, False) for key in ('busy', 'pending', 'tasks', '_control_active'))):
            raise ValueError('현재 작업과 승인 요청이 끝난 뒤 새 업무로 이어갈 수 있어요.')
        if bridge and (getattr(bridge, 'descendant_cleanup_uncertain', False)
                or (getattr(bridge, 'closed', False) or item['state'] in ('error', 'stopped'))
                   and (getattr(bridge, 'cleanup_complete', False) is not True
                        or getattr(bridge, 'process', None) is not None and bridge.process.poll() is None)):
            raise ValueError('원래 업무의 Claude 연결 종료를 확인한 뒤 다시 이어가 주세요. 대화 기록은 유지됩니다.')
        if not item.get('sessionId') or not any(m['role'] == 'user' for m in item.get('messages', [])):
            raise ValueError('먼저 Claude와 업무를 진행한 뒤 이어가 주세요.')
        if self.dispatch.queue.snapshot(sid)['queue']:
            raise ValueError('원래 업무에 대기 중인 요청이 있어요. 요청이 끝난 뒤 이어가 주세요.')
        return item

    def continue_work(self, sid):
        from . import recovery_handoff, task_handoff
        from .workspace_preferences import ORDINARY_MODES
        with self.lock:
            parent = self._handoff_source(sid)
            folder_path = workspace_folder(parent)
            native, last_run = parent['sessionId'], parent.get('lastRunId')
            command, info = list(self.command), self.info
            config_root = runtime_context(command)['configRoot']
            model = task_handoff.summary_model(parent)
        config_path = Path(config_root).resolve()
        stamp = task_handoff.source_stamp(config_root, native, folder_path)
        child_id = task_handoff.continuation_id(sid, native, last_run, stamp)
        def still_current():
            item = self._handoff_source(sid)
            if (item is not parent or item.get('lastRunId') != last_run or item.get('sessionId') != native
                    or workspace_folder(item) != folder_path or self.command != command
                    or task_handoff.summary_model(item) != model
                    or Path(runtime_context(command)['configRoot']).resolve() != config_path):
                raise ValueError('원래 업무가 변경되었어요. 최신 내용을 확인한 뒤 다시 이어가 주세요.')
        with self.lock:
            still_current()
            if child_id in self.session_visibility.pending:
                raise ValueError('이전 인계 업무의 삭제가 끝난 뒤 다시 시도해 주세요.')
            if child_id in self.sessions:
                child = self.get(child_id)
                # A derived task can now be reconnected independently. Its ID
                # still identifies the source snapshot, not its current folder.
                note = task_handoff.normalize_handoff(child.get('handoff'))
                if note['sourceTaskId'] != sid or note.get('source') or Path(note['configRoot']) != config_path:
                    raise ValueError('이전에 이어간 업무의 출처나 Claude 설정 폴더가 달라요. 기존 업무를 확인해 주세요.')
                if Path(child['workspace']) != folder_path:
                    raise ValueError('이전에 이어간 업무의 폴더가 달라요. 업무 목록에서 위치를 확인해 주세요.'
                                     f"\n원본 폴더  {folder_path}\n연결된 폴더  {child['workspace']}")
                return {'ok': True, 'reused': True, 'session': self.public(child)}
            self._check_session_capacity()
            if sid in self._handoff_jobs:
                raise ValueError('이 업무의 인계문을 정리하고 있어요. 잠시 기다려 주세요.')
            if len(self._handoff_jobs) >= 2:
                raise ValueError('다른 업무의 인계문을 정리하고 있어요. 잠시 뒤 이어가 주세요.')
            cancel = self._handoff_jobs[sid] = threading.Event()

        def check_job():
            if cancel.is_set() or self._handoff_jobs.get(sid) is not cancel:
                raise task_handoff.SummaryError('cancelled', '인계문 정리를 취소했습니다. 기존 대화는 유지됩니다.')
            still_current()

        def check_transcript():
            if task_handoff.source_stamp(config_root, native, folder_path) != stamp:
                raise ValueError('정리하는 동안 원래 대화가 변경되었어요. 최신 내용으로 다시 이어가 주세요.')

        try:
            deadline = time.monotonic() + task_handoff.TOTAL_TIMEOUT
            previous_failures = []
            history_rows = None
            for retry in (False, True):
                try:
                    params = {'retry': True, 'deadline': deadline} if retry else {}
                    summary = task_handoff.summarize(command, info, folder_path, native, model, cancel, **params)
                    break
                except task_handoff.SummaryError as exc:
                    if exc.reason not in {'format', 'resume', 'context', 'execution'}:
                        raise
                    previous_failures.append(exc.reason)
                    check_transcript()
                    with self.lock:
                        check_job()
                        if exc.reason == 'format' and not retry:
                            continue
                        history_rows = recovery_handoff.current_conversation(parent)
                    if not history_rows:
                        raise
                # Keep CLI failures and raw responses out of the next model request.
                text = recovery_handoff.current_summary_input(history_rows)
                try:
                    summary = task_handoff.summarize_history(
                        command, info, folder_path, text, model, cancel, str(config_path),
                        same_folder=True, deadline=deadline)
                except task_handoff.SummaryError as exc:
                    raise task_handoff.SummaryError(exc.reason, '앱 기록으로도 요약하지 못했어요. ' + str(exc)) from None
                break
            check_transcript()
            with self.lock:
                check_job()
                if history_rows is not None and recovery_handoff.current_conversation(parent) != history_rows:
                    raise ValueError('정리하는 동안 앱 대화 기록이 변경되었어요. 다시 이어가 주세요.')
                self._check_session_capacity()
                now = time.time()
                note = task_handoff.normalize_handoff(dict(sourceTaskId=sid, sourceTitle=parent['title'], summary=summary,
                                                          configRoot=str(config_path),
                                                          **({'summaryMethod': 'history-summary'} if history_rows is not None else {})))
                child = dict(id=child_id, kind='work', runtimeProfile='work', workspace=str(folder_path),
                             title=self.unique_title(parent['title'][:92] + ' (이어서)'), titleSource='manual', titleRevision=0,
                             created=now, updated=now, lastActivityAt=now, pinned=False, trusted=parent['trusted'],
                             messages=[], sessionId=None, seq=0, state='idle', events=[], requests={}, bridge=None,
                             attachments=[], artifacts=[], lastRunId=None, modelOverride=None, handoff=note)
                # Reuse ordinary selections. Per-task bypass authorization, pending actions and queues never transfer.
                controls = {**parent.get('_idleRestoreControls', {}), **parent.get('_sessionControls', {})}
                if controls.get('permissionMode') is not None and controls['permissionMode'] not in ORDINARY_MODES:
                    controls['permissionMode'] = 'default'
                if parent.get('_allowBypass'):
                    controls.setdefault('permissionMode', 'default')
                child['_sessionControls'] = {k: v for k, v in controls.items() if k in ('model', 'effort', 'permissionMode')}
                if 'permissionMode' in controls:
                    self.workspace_preferences.remember_mode(child, controls['permissionMode'])
                elif parent.get('_inheritPermissionMode'):
                    child['_inheritPermissionMode'] = True
                    self.workspace_preferences.remember_mode(child, None, inherit=True)
                self.sessions[child_id] = child
                try:
                    self.save(child_id)
                except (OSError, ValueError):
                    self.sessions.pop(child_id, None)
                    raise
                return {'ok': True, 'session': self.public(child), 'summaryPreviousFailures': previous_failures}
        finally:
            with self.lock:
                if self._handoff_jobs.get(sid) is cancel:
                    self._handoff_jobs.pop(sid, None)

    def _resume_options(self, item):
        if 'workspaceRecovery' in item:
            workspace_recovery.normalize(item['workspaceRecovery'], item['workspace'])
            if 'branch' in item:
                from .conversation_fork import normalize_branch
                branch = normalize_branch(item['branch'])
                if (branch['status'] != 'active' or item.get('sessionId') != branch['childSessionId']
                        or Path(runtime_context(self.command)['configRoot']).resolve() != Path(branch['configRoot']).resolve()):
                    raise ValueError('복구한 분기의 원래 대화와 Claude 환경을 확인해 주세요.')
            resume = item.get('sessionId')
            return {'resume': resume, 'require_workspace_identity': True,
                    **({'require_resume_identity': True} if resume else {})}
        if 'branch' not in item:
            resume = item.get('sessionId')
            verify = item.get('importedConfigRoot') or item.get('_requireResumeIdentity') or self.shell_preference.configured
            return {'resume': resume, **({'require_resume_identity': True} if resume and verify else {})}
        from .conversation_fork import branch_connection
        options = branch_connection(item, self.info, runtime_context(self.command)['configRoot'])
        if item.get('_requireResumeIdentity') and options.get('resume') and not options.get('fork_session'):
            options['require_resume_identity'] = True
        return options

    def _require_cli_ready(self):
        if self.error:
            if self.launch_diagnostic and self.launch_diagnostic.get('category'):
                failure = BridgeError('launch_' + self.launch_diagnostic['category'], self.error, '실행 환경 확인')
                failure.diagnostic = self.launch_diagnostic
                raise failure
            raise ValueError(self.error)

    def shell_snapshot(self):
        with self.lock:
            pref = self.shell_preference
            if self.command:
                runtime = runtime_context(self.command)
                current = {'entry': runtime['entry'], 'configRoot': runtime['configRoot']}
            else:
                # An unstarted custom shell may resolve different settings from the parent.
                root = pref.config_dir or (str(self.inventory_client.config) if pref.choice == 'default' else '')
                current = {'entry': '', 'configRoot': root}
            settings = {'choice': pref.choice, 'configDir': pref.config_dir, 'executable': pref.executable,
                        'runtime': current}
        return settings | {'available': {
            choice: not self.demo and (choice == 'default' or not self._injected_command and bool(installed_shell(choice)))
            for choice in SHELL_CHOICES}}

    def _saved_shell_paths(self):
        paths = {'config_dir': self.shell_preference.config_dir, 'executable': self.shell_preference.executable}
        return {key: path for key, path in paths.items() if path}

    def _probe_shell(self, choice, *, config_dir='', executable='', cancel_event=None):
        options = {'cancel_event': cancel_event} if cancel_event is not None else {}
        if choice == 'default':
            if self._injected_command and (config_dir or executable):
                raise ValueError('이 실행 환경에서는 기존 Claude 실행 명령만 사용할 수 있습니다.')
            if self._injected_command:
                command, info = self.command, probe_cli(self.command, **options)
            elif config_dir or executable:
                command, _ = selected_command(choice, config_dir=config_dir, executable=executable, **options)
                if executable:
                    info = probe_cli(command, **options)
                else:
                    command, info = probe_discovered_cli(command, **options)
            else:
                command, info = probe_discovered_cli(resolve_cli(), profile_hint=self._npm_profile_hint, **options)
            diagnostic = {'stage': 'help'}
            if len(command) == 1:
                diagnostic.update(commandType='Application', loadProfiles=False)
            elif '-Entry' in command:
                profiles = '-LoadProfiles' in command
                entry = command[command.index('-Entry') + 1]
                kind = 'Function' if profiles else ('ExternalScript' if Path(entry).suffix.lower() == '.ps1' else 'Application')
                diagnostic.update(commandType=kind, loadProfiles=profiles)
            return command, info, diagnostic
        if self._injected_command:
            raise ValueError('이 실행 환경에서는 기존 Claude 실행 명령만 사용할 수 있습니다.')
        command, diagnostic = selected_command(choice, config_dir=config_dir, executable=executable, **options)
        return command, probe_cli(command, **options), diagnostic

    def _apply_shell(self, choice, command, info, *, config_dir='', executable=''):
        root = Path(runtime_context(command)['configRoot']).absolute()
        with self.customizations.lock, self.lock:
            self._require_running()
            replacement = None
            manual = choice != 'default' or bool(config_dir or executable)
            inventory = ClaudeInventory(config=root if manual else None)
            changed = (command != self.command or inventory.config != self.inventory_client.config
                       or inventory.config_source != self.inventory_client.config_source)
            if changed:
                # Existing reads keep their context. All writers, including
                # in-flight work, retain one cancellation signal and lock.
                from .customizations import Customizations
                customizations = Customizations(inventory.config, command, info)
                customizations.lock, customizations.cancel = self.customizations.lock, self.customizations.cancel
                replacement = inventory, CompletionDiscovery(inventory), customizations
            self.shell_preference.save(choice, config_dir=config_dir, executable=executable)
            if manual:
                self._npm_profile_hint.clear()
            if replacement:
                # Retain the readers/writer for connected tasks only. A released
                # bridge takes its references with it. Nothing is persisted.
                for item in self.sessions.values():
                    bridge = item.get('bridge')
                    if bridge is not None and not bridge.closed:
                        bridge._workspace_metadata = self._session_metadata(item)
                        if bridge.closed:  # close() can finish while the settings lock is held.
                            bridge._workspace_metadata = None
                self.inventory_client, self.completion_discovery, self.customizations = replacement
                self._external_sync_probe_cache.clear()
            else:
                self.customizations.command, self.customizations.info = command, info
            self.command, self.info, self.error, self.launch_diagnostic = command, info, None, None

    @staticmethod
    def _remember_missing_resume(item, code, resume):
        # Only a refusal for this exact stored conversation can enable recovery.
        # It is deliberately transient and cannot be asserted by an API client.
        item.pop('_missingResumeId', None)
        if (code != 'resume_session_not_found' or item.get('kind', 'work') != 'work'
                or not resume or resume != item.get('sessionId') or not isinstance(resume, str)):
            return
        try:
            if str(uuid.UUID(resume)) == resume:
                item['_missingResumeId'] = resume
        except ValueError:
            pass

    def check_work_connection(self, sid):
        '''One explicit, temporary initialize. No prompt, slot eviction or task event replay.'''
        if not self.reconnect_lock.acquire(blocking=False):
            raise ValueError('이미 연결을 확인하고 있어요. 잠시 후 다시 시도해 주세요.')
        try:
            with self.lock:
                self._require_running()
                item = self.require_work(sid)
                if self.demo:
                    raise ValueError('화면 체험에서는 실제 업무 연결을 확인할 수 없어요.')
                self._validate_remembered_trust(item)
                root = workspace_folder(item)
                if not item.get('trusted'):
                    raise ValueError('업무 폴더를 신뢰한 뒤 연결을 확인해 주세요.')
                self._check_stopping(item)
                if (item['state'] in {'starting', 'running', 'stopping', 'approval', 'question'}
                        or any(item.get(k) for k in ('_connecting', '_restarting', '_modelUpdating',
                            '_permissionUpdating', '_dispatchClaim', '_choiceAnswerClaim', '_capacityReservation',
                            'requests', 'choice', 'pendingRunId', '_removingFromList'))
                        or sid in self._handoff_jobs):
                    raise ValueError('진행 중인 작업이나 연결 변경을 마친 뒤 확인해 주세요.')
                self._require_cli_ready()
                self._check_import_context(item)
                old = item.get('bridge')
                if old is not None and not old.closed:
                    if (old.command != self.command or getattr(old, '_workspace_metadata', None)):
                        raise ValueError('이 업무는 이전 실행 환경에 연결되어 있어요. 업무 연결을 종료한 뒤 확인해 주세요.')
                    if (old.busy or old.stopping or not old.ready.is_set() or old.initialization_error
                            or not old.process or old.process.poll() is not None):
                        raise ValueError('현재 연결 상태를 확인할 수 없어요. 연결 준비가 끝난 뒤 다시 확인해 주세요.')
                    return {'ok': True, 'alreadyConnected': True}
                if old is not None and not old.cleanup_complete:
                    raise BridgeError('stop_cleanup_unverified', '이전 연결의 종료를 먼저 확인해 주세요.', '업무 연결 종료')
                if (item.get('branch') or {}).get('status') == 'pending':
                    raise ValueError('아직 시작하지 않은 분기예요. 첫 요청을 마친 뒤 연결을 확인해 주세요.')
                workspace_recovery.ensure_launch_available(self, item)
                if not self.connection_capacity_available(item):
                    raise ValueError('연결이 가득 찼어요. 사용하지 않는 업무 연결을 종료한 뒤 확인해 주세요.')
                options = self._resume_options(item)
                resume = options.pop('resume')
                if options.get('fork_session'):
                    raise ValueError('분기 준비가 끝난 뒤 확인해 주세요.')
                if resume:
                    options['require_resume_identity'] = True
                # Do not expose this temporary CLI as the user's live connection.
                # In particular, ignore transcript replays and never grant a tool.
                probe = ClaudeSession(self.command, self.info, root, lambda *_: None, resume, **options)
                item['_connectionProbe'] = probe
                item['_capacityReservation'] = threading.get_ident()
                item['_connecting'] = True
            failure = None
            try:
                probe.prepare()
            except BridgeError as exc:
                failure = exc
            except (OSError, ValueError, subprocess.SubprocessError):
                # No raw CLI text, profile data or local paths in a diagnostic.
                failure = BridgeError('launch_cli_initialize', 'Claude의 첫 연결 응답을 확인하지 못했어요.',
                                      '실행 환경 확인')
            finally:
                try:
                    stopped = probe.close() is True and probe.cleanup_complete
                except Exception:
                    stopped = False
                with self.lock:
                    if item.get('_connectionProbe') is probe:
                        item.pop('_connectionProbe')
                        item.pop('_capacityReservation', None)
                        item['_connecting'] = False
                        if not stopped:
                            # Retain ownership so a retry or app shutdown can finish cleanup.
                            probe._probe_only = True
                            item['bridge'] = probe
                        if failure:
                            self._remember_missing_resume(item, failure.code, resume)
                        elif stopped and not getattr(probe, '_resume_pending', True):
                            # Some CLIs acknowledge initialize before actually loading history.
                            item.pop('_missingResumeId', None)
            with self.lock:
                self._require_running()
            if failure:
                raise failure
            if not stopped:
                raise BridgeError('stop_cleanup_unverified', '점검용 연결의 종료를 확인하지 못했어요.',
                                  '업무 연결 종료')
            return {'ok': True, 'alreadyConnected': False}
        finally:
            self.reconnect_lock.release()

    def check_shell(self, data):
        choice, check_only = data.get('choice'), data.get('checkOnly', False)
        test_response = data.get('testResponse', False)
        skip = data.get('skipRuntimes', [])
        allowed = {'choice', 'checkOnly', 'configDir', 'executable'}
        if test_response is True or 'verifiedRuntime' in data:
            # Never send on save, on a plain execution check or with a client-supplied command.
            if data.get('configDir') != '' or data.get('executable') != '':
                raise ValueError('자동으로 찾은 환경에서만 응답을 확인할 수 있어요.')
            if test_response is True:
                allowed.update(('testResponse', 'skipRuntimes'))
                if (check_only is not True or not isinstance(skip, list) or len(skip) >= len(SHELL_CHOICES)
                        or not all(isinstance(k, str) and re.fullmatch('[a-f0-9]{64}', k) for k in skip)):
                    raise ValueError('자동 찾기 응답 확인 요청을 확인해 주세요.')
            else:
                allowed.add('verifiedRuntime')
                if (data.get('checkOnly') is not False or not isinstance(data['verifiedRuntime'], str)
                        or not re.fullmatch('[a-f0-9]{64}', data['verifiedRuntime'])):
                    raise ValueError('응답을 확인한 실행 환경을 다시 선택해 주세요.')
        if set(data) - allowed or choice not in SHELL_CHOICES or type(check_only) is not bool:
            raise ValueError('Claude를 실행할 셸을 목록에서 선택해 주세요.')
        if self.demo:
            raise ValueError('화면 체험에서는 실제 실행 환경을 확인할 수 없습니다.')
        if not self.reconnect_lock.acquire(blocking=False):
            raise ValueError('이미 연결을 확인하고 있습니다. 잠시 뒤 다시 시도해 주세요.')
        try:
            with self.lock, self._lifecycle:
                self._require_running()
                self._shell_check_running = True
            config_dir, executable = checked_paths(data.get('configDir', self.shell_preference.config_dir),
                                                   data.get('executable', self.shell_preference.executable))
            paths = {k: v for k, v in (('config_dir', config_dir), ('executable', executable)) if v}
            command, info, diagnostic = self._probe_shell(choice, cancel_event=self.customizations.cancel, **paths)
            response = check_model_response(self, command, info, skip) if test_response else None
            if not check_only:
                if 'verifiedRuntime' in data and runtime_key(command, info) != data['verifiedRuntime']:
                    raise ValueError('응답 확인 후 실행 환경이 바뀌었어요. 자동으로 다시 찾아 주세요.')
                with self.operation(upgrade_change=True):
                    self._apply_shell(choice, command, info, **paths)
            message = ('선택한 환경에서 Claude를 실행하고 대화 연결에 필요한 옵션을 확인했습니다.' if check_only else
                       'Claude 실행 환경을 저장했습니다. 새로 시작하는 연결부터 적용됩니다.')
            from .bridge import chat_runtime_capability
            checked_runtime = runtime_context(command)
            checked_version = info.get('version', '')
            if not isinstance(checked_version, str) or not re.fullmatch(r'[0-9]{1,6}\.[0-9]{1,6}\.[0-9]{1,6} \(Claude Code\)', checked_version):
                checked_version = ''
            with self.lock, self._lifecycle:
                # A canceled probe may still finish successfully while quit wins.
                self._require_running()
                return self.shell_snapshot() | {'ok': True, 'diagnostic': diagnostic, 'message': message,
                                                **({'responseCheck': response} if response else {}),
                                                'chatSupported': chat_runtime_capability(info)['available'],
                                                'checkedChoice': choice, 'checkedVersion': checked_version,
                                                'checkedRuntime': {key: checked_runtime[key] for key in ('entry', 'configRoot')}}
        except CancelledError:
            raise AppClosing('앱을 종료하여 실행 환경 확인을 마쳤습니다.') from None
        finally:
            with self._lifecycle:
                self._shell_check_running = False
                self._lifecycle.notify_all()
            self.reconnect_lock.release()

    def reconnect(self, sid=None):
        if sid is not None:
            self.get(sid)
        if self.demo:
            return self.bootstrap() | {'ok': True, 'message': '화면 체험 모드입니다. 실제 AI 연결은 검사하지 않았습니다.'}
        if not self.reconnect_lock.acquire(blocking=False):
            raise ValueError('연결을 확인하고 있습니다. 잠시 후 결과를 확인해 주세요.')
        try:
            # A requested reconnect refreshes even recently verified folder evidence.
            # Never stop an active child or replay a request.
            self._npm_profile_hint.clear()
            choice = self.shell_preference.choice
            paths = self._saved_shell_paths()
            command, info, _ = self._probe_shell(choice, cancel_event=self.customizations.cancel, **paths)
            self._apply_shell(choice, command, info, **paths)
            return self.bootstrap() | {'ok': True, 'message': '실행 프로그램 연결을 확인했습니다. 로그인과 모델 응답은 다음 요청에서 확인합니다.'}
        except (AppClosing, CancelledError):
            raise AppClosing('앱을 종료하여 실행 환경 확인을 마쳤습니다.') from None
        except (ValueError, OSError, subprocess.SubprocessError) as exc:
            with self.lock:
                self.error = str(exc)
                self.launch_diagnostic = getattr(exc, 'diagnostic', None)
            raise
        finally:
            self.reconnect_lock.release()

    @with_connection_slot
    def restart_connection(self, sid, *, stop_running=False):
        """Replace only this task's owned CLI, without sending a business turn."""
        if type(stop_running) is not bool:
            raise ValueError('진행 중인 업무의 중지 여부를 확인해 주세요.')
        marker = secrets.token_hex(16)
        with self.lock:
            self._require_running()
            item = self.get(sid)
            if self.demo:
                raise ValueError('화면 체험에서는 실제 Claude 연결을 재시작하지 않습니다.')
            self._check_import_context(item)
            workspace_folder(item)
            if not item.get('trusted'):
                raise ValueError('업무 폴더의 설정·후크·MCP 실행에 동의한 뒤 연결을 재시작해 주세요.')
            if (any(item.get(key) for key in ('_restarting', '_connecting', '_modelUpdating', '_permissionUpdating', '_observationPending',
                                             '_dispatchClaim', '_choiceAnswerClaim')) or sid in self.dispatch.steering):
                raise BridgeError('restart_transition_busy', '연결이나 설정을 변경하고 있습니다. 끝난 뒤 다시 시작해 주세요.', '현재 변경이 끝난 뒤 재시작')
            old = item.get('bridge')
            busy = (item['state'] in {'starting', 'running', 'question', 'approval'}
                    or bool(item.get('requests') or item.get('choice'))
                    or getattr(old, 'busy', False) is True or bool(getattr(old, 'pending', {}))
                    or getattr(old, 'has_background_tasks', False) is True)
            if busy and not stop_running:
                raise BridgeError('restart_requires_stop', '진행 중인 업무와 확인 요청을 중지하고 Claude 연결을 재시작할까요?', '중지 후 재시작 확인')
            self._require_cli_ready()
            if not self.connection_capacity_available(item):
                raise ValueError(f'연결된 대화가 {MAX_CONNECTIONS}개입니다. 다른 업무의 연결을 종료한 뒤 다시 시도해 주세요.')
            pending = self.dispatch.queue.snapshot(sid)
            previous_hold = pending.get('reason')
            workflow_paused = pending.get('paused') is True
            if (any(row['status'] in {'queued', 'dispatching', 'submitted', 'needs_review'} for row in pending['queue'])
                    or any(row['enabled'] for row in pending['schedules'])):
                if not pending.get('paused'):
                    self.dispatch.queue.pause(sid, 'stopped')
                workflow_paused = True
            self._capture_control_baselines(item, old)
            previous_state = item['state']
            item['_restarting'] = marker
            item['_connecting'] = True
            # Detach before waiting: callbacks from this retired child must not
            # overwrite the replacement or report a fake completed AI request.
            item['bridge'] = None
        try:
            if old is not None:
                if (old.close() is not True or getattr(old, 'cleanup_complete', False) is not True
                        or getattr(old, 'descendant_cleanup_uncertain', False) is True):
                    with self.lock:
                        item['bridge'] = old
                    raise BridgeError('restart_close_unverified',
                        '이전 Claude 연결의 종료를 확인하지 못했습니다. 새 연결은 시작하지 않았습니다. 현재 작업 상태를 확인해 주세요.',
                        '이전 연결 종료 상태 확인')
            with self.lock:
                # A last result can arrive while EOF is being processed. The
                # retired bridge owns that identity even though callbacks are ignored.
                self._capture_native_identity(item, old)
            if busy:
                # The stopped request is never replayed. Observe its files
                # outside the app lock before preparing a replacement child.
                self.emit(sid, 'status', {'state': 'stopped', 'label': '현재 요청을 중지했어요 · Claude 연결을 다시 준비합니다'})
            with self.lock:
                if busy:
                    if previous_hold:
                        self.dispatch.queue.pause(sid, previous_hold)
                    elif not workflow_paused:
                        self.dispatch.queue.resume(sid)
                else:
                    item['state'] = previous_state
                for request_id in list(item.get('requests', {})):
                    self.emit(sid, 'request_closed', {'id': request_id})
                if item.get('choice'):
                    self.emit(sid, 'choice_closed', {'id': item['choice']['id']})
                item.pop('connection', None)
            self.completion_discovery.invalidate(item['workspace'])
            result = self.connect(sid, _restart_claim=marker)
        finally:
            with self.lock:
                if item.get('_restarting') == marker:
                    item.pop('_restarting', None)
                    item['_connecting'] = False
                    # A tab can switch away and return while the HTTP request
                    # waits. Its new poll must observe the final unlocked state
                    # even if it no longer owns the original response handler.
                    current = self.public(item)
                    self.emit(sid, 'connection_restart_finished', {
                        'state': current['state'], 'connection': current['connection']})
        with self.lock:
            session = self.public(item)
            return {**result, 'session': session, 'connection': session['connection'],
                    'workflowPaused': workflow_paused or self.dispatch.queue.snapshot(sid).get('paused') is True}

    def open_claude_settings(self, sid):
        """Open the user settings from this CLI launch. The UI supplies no path."""
        from .external_apps import windows_program

        def current_bridge():
            self._require_running()
            item = self.get(sid)
            bridge = item.get('bridge')
            if (self.demo or not item.get('trusted') or item.get('_idleReleasing')
                    or item.get('_restarting') or not bridge or bridge.closed
                    or bridge.stopping or not bridge.process or bridge.process.poll() is not None):
                raise ValueError('현재 대화의 Claude 연결을 확인한 뒤 설정 파일을 열어 주세요.')
            return bridge

        if not isinstance(sid, str):
            raise ValueError('설정 파일을 열 대화를 선택해 주세요.')
        with self.lock:
            bridge = current_bridge()
        try:
            path = bridge.user_settings_path()
        except (OSError, RuntimeError, ValueError) as exc:
            raise ValueError('현재 Claude 실행 환경의 사용자 설정 파일 위치를 확인할 수 없어요.') from exc
        if (not isinstance(path, Path) or not path.is_absolute()
                or path.name != 'settings.json' or '..' in path.parts):
            raise ValueError('현재 Claude 실행 환경의 사용자 설정 파일 위치를 확인할 수 없어요.')
        try:
            workspace_path(path)
            if not path.is_file():
                raise FileNotFoundError
            if path.resolve(strict=True) != path:
                raise ValueError
        except FileNotFoundError as exc:
            raise ValueError('현재 Claude 사용자 설정 폴더에 settings.json 파일이 없습니다.') from exc
        except (OSError, ValueError, RuntimeError) as exc:
            raise ValueError('Claude 설정 파일의 실제 위치와 접근 권한을 확인해 주세요.') from exc

        if os.name != 'nt':
            raise ValueError('Claude 설정 파일 열기는 Windows에서 지원합니다.')
        try:
            editor = windows_program('notepad.exe')
            # Filesystem checks can take time on redirected user profiles.
            # Recheck the initiating connection before handing off to Notepad.
            with self.lock:
                if current_bridge() is not bridge:
                    raise ValueError('Claude 연결이 바뀌었습니다. 현재 대화에서 다시 열어 주세요.')
            subprocess.Popen([editor, str(path)], cwd=str(Path(editor).parent), creationflags=HIDDEN)
        except OSError as exc:
            raise ValueError('메모장을 열지 못했어요. Windows에서 메모장을 실행할 수 있는지 확인해 주세요.') from exc
        return {'ok': True}

    def set_model(self, sid, model):
        if model is not None and (not isinstance(model, str) or not model.strip() or len(model) > 160 or any(ord(c) < 32 for c in model)):
            raise ValueError('사용할 모델 이름을 확인해 주세요.')
        with self.lock:
            item = self.get(sid)
            self._check_stopping(item)
            if item['state'] in {'starting', 'running', 'question', 'approval'} or item.get('_modelUpdating') or item.get('_permissionUpdating') or item.get('_connecting') or item.get('_dispatchClaim'):
                raise ValueError('현재 답변을 마치거나 중지한 뒤 모델을 변경해 주세요.' if item.get('kind') == 'chat'
                                 else '현재 업무를 마치거나 중지한 뒤 모델을 변경해 주세요.')
            bridge = item.get('bridge')
            if self.demo or not bridge or bridge.closed or not getattr(bridge, 'ready', threading.Event()).is_set():
                raise ValueError('Claude 연결을 준비한 뒤 모델을 선택해 주세요. 메시지를 먼저 보낼 필요는 없습니다.')
            item['_modelUpdating'] = True
            self._apply_control_baselines(item, bridge)
        try:
            # Bridge control responses may emit events: never hold the app lock while waiting.
            result = bridge.set_model(model.strip() if isinstance(model, str) else None)
            with self.lock:
                item['modelOverride'] = result.get('modelOverride')
                self._remember_control(item, 'model', result.get('modelOverride'))
            self._control_selected(item, bridge, 'model')
            with self.lock:
                return {'ok': True, 'modelOverride': item['modelOverride'], 'controlRestore': item.get('_controlRestore'), 'session': self.public(item)}
        finally:
            with self.lock:
                item['_modelUpdating'] = False
                self.dispatch.request_retention()

    def set_effort(self, sid, effort):
        if effort is not None and (not isinstance(effort, str) or not effort or len(effort) > 20):
            raise ValueError('추론 수준을 확인해 주세요.')
        with self.lock:
            item = self.get(sid)
            self._check_stopping(item)
            if item['state'] in {'starting', 'running', 'question', 'approval'} or item.get('_modelUpdating') or item.get('_permissionUpdating') or item.get('_connecting') or item.get('_dispatchClaim'):
                raise ValueError('현재 업무와 확인 요청이 끝난 뒤 추론 수준을 변경해 주세요.')
            bridge = item.get('bridge')
            if self.demo or not bridge or bridge.closed or not getattr(bridge, 'ready', threading.Event()).is_set():
                raise ValueError('업무 연결이 준비된 뒤 추론 수준을 선택해 주세요.')
            item['_modelUpdating'] = True
            self._apply_control_baselines(item, bridge)
        try:
            result = bridge.set_effort(effort)
            with self.lock:
                item.setdefault('connection', {}).update(result)
                self._remember_control(item, 'effort', result.get('effortOverride'))
            self._control_selected(item, bridge, 'effort')
            with self.lock:
                return {**bridge.model_state(), 'ok': True, 'controlRestore': item.get('_controlRestore'), 'session': self.public(item)}
        except (ValueError, OSError):
            with self.lock:
                self.emit(sid, 'effort_changed', bridge.model_state())
            raise
        finally:
            with self.lock:
                item['_modelUpdating'] = False
                self.dispatch.request_retention()

    def set_permission_mode(self, sid, mode, *, bypass_confirmed=False):
        self.require_work(sid)
        if mode is not None and (not isinstance(mode, str) or not mode or len(mode) > 40):
            raise ValueError('승인 모드를 확인해 주세요.')
        if mode == 'bypassPermissions' and bypass_confirmed is not True:
            raise ValueError('Bypass는 파일 수정·명령 실행의 승인을 생략합니다. 위험 안내를 확인한 뒤 직접 선택해 주세요.')
        with self.lock:
            self._require_running()
            item = self.get(sid)
            self._check_stopping(item)
            if (item.get('_modelUpdating') or item.get('_permissionUpdating') or item.get('_connecting')
                    or item.get('_restarting') or item.get('_dispatchClaim') or item.get('_choiceAnswerClaim')):
                raise ValueError('현재 연결 준비나 설정 변경이 끝난 뒤 승인 모드를 변경해 주세요.')
            bridge = item.get('bridge')
            if self.demo or not bridge or bridge.closed or not getattr(bridge, 'ready', threading.Event()).is_set():
                raise ValueError('업무 연결이 준비된 뒤 승인 모드를 선택해 주세요.')
            active = item['state'] in {'starting', 'running', 'question', 'approval'}
            if active and not bridge.model_state().get('capabilities', {}).get('setPermissionModeWhileRunning'):
                raise ValueError('현재 Claude 연결은 작업 중 승인 모드 변경을 제공하지 않습니다.')
            bypass_enabled = bridge.model_state().get('bypassPermissions', {}).get('enabledForConnection') is True
            if active and mode == 'bypassPermissions' and not bypass_enabled:
                raise ValueError('Bypass를 처음 선택하려면 현재 작업을 마친 뒤 연결을 다시 준비해야 합니다. 진행 중인 작업은 유지했습니다.')
            item['_permissionUpdating'] = True
            self._apply_control_baselines(item, bridge)
        try:
            if mode == 'bypassPermissions' and not bypass_enabled:
                if not bridge.model_state().get('bypassPermissions', {}).get('available'):
                    raise ValueError('현재 Claude 연결은 Bypass 선택을 지원하지 않습니다.')
                with self.lock:
                    self._check_import_context(item)
                    item['bridge'] = None
                if bridge.close() is not True:
                    with self.lock:
                        item['bridge'] = bridge
                    raise ValueError('이전 연결의 종료를 확인하지 못했습니다. 현재 요청을 다시 보내지 않았습니다.')
                with self.lock:
                    root = workspace_folder(item)
                    self._check_import_context(item)
                    item['_allowBypass'] = True
                    resume_options = self._resume_options(item)
                    bridge = ClaudeSession(self.command, self.info, root,
                        lambda kind, data: self._emit_bridge(sid, bridge, kind, data), resume_options.pop('resume'), **resume_options,
                        allow_bypass_permissions=True)
                    bridge._background_spool_dir = self.state / 'background-replies'
                    item['bridge'] = bridge
                    item['_needsControlRestore'] = bool(item.get('_sessionControls'))
                    item['_pendingControlRestore'] = set(item.get('_sessionControls', {}))
                bridge.prepare()
                self._apply_control_baselines(item, bridge)
                self._restore_controls(item, bridge)
            if getattr(bridge, '_permission_pending', None) is None:
                bridge._idle_permission_restore = False
            result = bridge.set_permission_mode(mode)
            with self.lock:
                item.setdefault('connection', {}).update(result)
                item['permissionModeOverride'] = result.get('permissionModeOverride')
                self._remember_control(item, 'permissionMode', result.get('permissionMode') if mode is not None else None)
            self._control_selected(item, bridge, 'permissionMode')
            with self.lock:
                return {**bridge.model_state(), 'ok': True, 'controlRestore': item.get('_controlRestore'), 'session': self.public(item)}
        except (ValueError, OSError):
            with self.lock:
                state = bridge.model_state()
                item.setdefault('connection', {}).update(state)
                self.emit(sid, 'permission_mode_changed', state)
            raise
        finally:
            with self.lock:
                item['_permissionUpdating'] = False
                self.dispatch.request_retention()

    def connection_capacity_available(self, item):
        """Call while holding self.lock; reservations and live bridges share slots."""
        if self.demo:
            return True
        if item.get('_capacityReservation') == threading.get_ident():
            # Its slot was reserved before cleanup. Another concurrently
            # retiring bridge must not make this admitted request count twice.
            return True
        bridge = item.get('bridge')
        if bridge is not None and not bridge.closed:
            return True
        occupied = sum(1 for row in self.sessions.values() if row is not item and occupies_slot(row))
        return occupied + int(self._shell_response_probe is not None) < MAX_CONNECTIONS

    @with_connection_slot
    def connect(self, sid, *, _dispatch_claim=None, _restart_claim=None, _catalog=False):
        """Explicitly prepare one trusted task's CLI; never send a prompt."""
        with self.lock:
            self._require_running()
            item = self.get(sid)
            runtime_options = self.chat_runtime_options(item)
            self._validate_remembered_trust(item)
            if item.get('_restarting') != _restart_claim:
                raise ValueError('Claude 연결을 재시작하고 있습니다. 잠시 후 다시 시도해 주세요.')
            if item.get('_dispatchClaim') != _dispatch_claim:
                raise ValueError('대기 요청을 전송하고 있습니다. 연결 준비는 잠시 후 다시 시도해 주세요.')
            self._check_stopping(item, allow_stop_admission=_restart_claim is not None)
            self._check_import_context(item, reuse=True)
            root = workspace_folder(item)
            workspace_recovery.ensure_launch_available(self, item)
            if not item.get('trusted'):
                raise ValueError('명령을 불러오기 전에 이 업무 폴더의 설정·후크·MCP 실행에 동의해 주세요.')
            if (item['state'] in {'starting', 'running', 'question', 'approval'}
                    or item.get('_modelUpdating') or item.get('_permissionUpdating') or (item.get('_connecting') and _restart_claim is None)):
                raise ValueError('현재 업무와 연결 준비가 끝난 뒤 명령을 불러와 주세요.')
            if self.demo:
                raise ValueError('화면 체험에서는 실제 Claude 명령을 불러오지 않습니다.')
            self._require_cli_ready()
            bridge = item.get('bridge')
            if bridge is not None and bridge.closed and getattr(bridge, 'cleanup_complete', False) is not True:
                raise BridgeError('stop_cleanup_unverified', '이전 업무 연결의 종료를 확인한 뒤 다시 연결해 주세요.', '이전 연결 중지 상태 확인')
            if bridge is None or bridge.closed:
                self._capture_control_baselines(item, bridge)
                if not self.connection_capacity_available(item):
                    raise ValueError(f'연결된 대화가 {MAX_CONNECTIONS}개입니다. 다른 업무의 연결을 종료한 뒤 다시 시도해 주세요.')
                resume_options = self._resume_options(item)
                if _restart_claim is not None and resume_options.get('resume') and not item.get('branch'):
                    resume_options['require_resume_identity'] = True
                bridge = ClaudeSession(self.command, self.info, root,
                    lambda kind, data: self._emit_bridge(sid, bridge, kind, data), resume_options.pop('resume'), **resume_options,
                    **runtime_options,
                    **({'allow_bypass_permissions': True} if item.get('_allowBypass') else {}))
                bridge._background_spool_dir = self.state / 'background-replies'
                bridge._workspace_catalog_only = bool(_catalog and not item.get('sessionId')
                    and not item.get('messages') and not item.get('lastRunId'))
                item['bridge'] = bridge
                item['modelOverride'] = None
                item['permissionModeOverride'] = None
                item.pop('connection', None)
                remembered = {**item.get('_idleRestoreControls', {}), **item.get('_sessionControls', {})}
                item['_needsControlRestore'] = bool(remembered)
                item['_pendingControlRestore'] = set(remembered)
                item['_controlRestoreIssues'] = {}
            # A catalog-only handshake has no durable conversation to resume.
            # Mark only a child this call created; browsing a live user connection
            # must never make that connection newly eligible for idle retirement.
            if not _catalog:
                bridge._workspace_catalog_only = False
            item['_connecting'] = True
        try:
            # Reader events need the app lock. Never hold it while waiting for
            # initialization, and never create a synthetic conversation turn.
            try:
                bridge.prepare()
            except BridgeError as exc:
                # prepare() can wake the HTTP caller before its reader publishes
                # the final event. Bind recovery to this owned bridge only.
                with self.lock:
                    if self._event_current(sid, bridge):
                        self._remember_missing_resume(item, exc.code, getattr(bridge, 'resume_id', None))
                raise
            self._apply_control_baselines(item, bridge)
            self._apply_default_permission(item, bridge)
            # Make the real, prepared state visible if a previously selected
            # mode is no longer available. No business request is sent until
            # every remembered selection has been acknowledged again.
            if item.get('_needsControlRestore'):
                self._emit_bridge(sid, bridge, 'connected', bridge.connection_state())
                self._restore_controls(item, bridge)
            with self.lock:
                if bridge.closed or bridge.stopping:
                    raise ValueError('명령 목록 준비가 중지되었습니다. 다시 연결해 주세요.')
                # Re-read after acquiring the lock so a richer system/init
                # received during prepare is never overwritten by an old copy.
                item.pop('_idleReleased', None)
                item.pop('_idleReleaseFailed', None)
                connection = bridge.connection_state()
                refresh = None
                if (not _catalog and item.get('kind') == 'work' and item.get('trusted')
                        and item.get('state') in ('idle', 'done') and not item.get('pendingRunId')
                        and not current_compaction(item) and not self._retained_context(item, connection)
                        and item.get('sessionId') == connection.get('sessionId')
                        and item.get('lastRunId') and item.get('messages')
                        and callable(getattr(bridge, 'plan_resume_summary', None))):
                    refresh = bridge.plan_resume_summary(item['sessionId'], item['lastRunId'])
                if refresh:
                    connection = dict(connection, contextPending=True)
                self.emit(sid, 'connected', connection)
                session = self.public(item)
            if refresh:
                refresh()
            return {'ok': True, 'connection': session['connection'], 'session': session}
        finally:
            with self.lock:
                item['_connecting'] = bool(item.get('_restarting'))

    def _remember_control(self, item, name, value):
        # Ordinary permission choices are app-owned and survive restart;
        # model/effort remain app-lifetime overrides. Claude files are untouched.
        if name == 'permissionMode' and item.get('kind') != 'chat':
            item.pop('permissionDefaultNotice', None)
            item.pop('_inheritPermissionMode', None)
            try:
                self.workspace_preferences.remember_mode(item, value)
                item.pop('permissionPreferenceNotice', None)
            except (OSError, ValueError):
                item['permissionPreferenceNotice'] = '현재 승인 모드는 적용했지만 저장하지 못했습니다. 다음 실행에는 이 선택이 유지되지 않을 수 있습니다.'
        choices = item.setdefault('_sessionControls', {})
        # None is an explicit reset to the app-lifetime observed baseline, not
        # permission to inherit the last completed turn of a resumed process.
        choices[name] = value

    @staticmethod
    def _capture_control_baselines(item, bridge):
        if bridge is None:
            return
        baseline = item.setdefault('_controlBaselines', {})
        for name, attr in (('model', 'original_model'), ('permissionMode', 'original_permission_mode')):
            value = getattr(bridge, attr, None)
            if isinstance(value, str) and value:
                baseline.setdefault(name, value)
        efforts = baseline.setdefault('efforts', {})
        for model, value in getattr(bridge, '_effort_baselines', {}).items():
            efforts.setdefault(model, value)

    def _apply_control_baselines(self, item, bridge):
        with self.lock:
            baseline = item.get('_controlBaselines', {})
            for name, attr in (('model', 'original_model'), ('permissionMode', 'original_permission_mode')):
                if name in baseline:
                    setattr(bridge, attr, baseline[name])
            if hasattr(bridge, '_effort_baselines'):
                bridge._effort_baselines.update(baseline.get('efforts', {}))
            self._capture_control_baselines(item, bridge)

    def _publish_control_restore(self, item, bridge):
        with self.lock:
            if item.get('bridge') is not bridge:
                return
            issues = item.get('_controlRestoreIssues', {})
            actual = bridge.model_state()
            can_accept = getattr(bridge, 'can_accept_current_control', lambda name: False)
            state = {'status': 'needs_input', 'issues': [dict(issues[name],
                     canUseCurrent=can_accept(name), currentValue=actual.get(name)) for name in
                     ('model', 'effort', 'permissionMode') if name in issues], 'canSend': False} if issues else None
            changed = item.get('_controlRestore') != state
            item['_controlRestore'] = state
            item['_needsControlRestore'] = bool(item.get('_pendingControlRestore'))
            if changed:
                self.emit(item['id'], 'control_restore_changed', bridge.model_state())

    def accept_current_control(self, sid, control, action):
        if action != 'use_current' or control not in {'model', 'effort', 'permissionMode'}:
            raise ValueError('확인할 현재 CLI 설정을 선택해 주세요.')
        with self.lock:
            item = self.get(sid)
            if (item['state'] in {'starting', 'running', 'question', 'approval'} or item.get('_modelUpdating') or item.get('_permissionUpdating')
                    or item.get('_connecting') or item.get('_dispatchClaim')):
                raise ValueError('현재 업무와 연결 준비가 끝난 뒤 설정을 확인해 주세요.')
            bridge = item.get('bridge')
            if (not item.get('trusted') or not bridge or bridge.closed
                    or control not in item.get('_controlRestoreIssues', {})):
                raise ValueError('현재 연결에서 확인이 필요한 설정을 선택해 주세요.')
            item['_modelUpdating'] = True
        try:
            bridge.accept_current_control(control)
            with self.lock:
                item.get('_idleRestoreControls', {}).pop(control, None)
                # The user explicitly abandons this stale selection only. No
                # inherited value or other control becomes a new override.
                item.get('_sessionControls', {}).pop(control, None)
                if control == 'permissionMode':
                    # Accepting the CLI baseline is distinct from replaying a
                    # reset control that this CLI may no longer support.
                    item['_inheritPermissionMode'] = True
                    try:
                        self.workspace_preferences.remember_mode(item, None, inherit=True)
                        item.pop('permissionPreferenceNotice', None)
                    except (OSError, ValueError):
                        item['permissionPreferenceNotice'] = '현재 모드 사용은 적용했지만 저장하지 못했습니다. 다음 실행에는 이전 선택을 다시 확인할 수 있습니다.'
            self._control_selected(item, bridge, control)
            with self.lock:
                session = self.public(item)
                return {'ok': True, 'connection': session['connection'], 'session': session}
        finally:
            with self.lock:
                item['_modelUpdating'] = False
                self.dispatch.request_retention()

    def _control_selected(self, item, bridge, name):
        with self.lock:
            self._capture_control_baselines(item, bridge)
            pending = item.setdefault('_pendingControlRestore', set())
            pending.discard(name)
            item.setdefault('_controlRestoreIssues', {}).pop(name, None)
            # A new model ACK can change the advertised effort choices. Only
            # that dependent control is retried; unrelated rejected choices
            # remain pending until the user addresses them explicitly.
            if name == 'model' and 'effort' in item.get('_sessionControls', {}):
                pending.add('effort')
                item['_needsControlRestore'] = True
        if name == 'model':
            self._restore_controls(item, bridge, only={'effort'})
        self._publish_control_restore(item, bridge)

    def _restore_controls(self, item, bridge, *, only=None):
        with self.lock:
            if not item.get('_needsControlRestore'):
                return
            choices = {**item.get('_idleRestoreControls', {}), **item.get('_sessionControls', {})}
            pending = item.setdefault('_pendingControlRestore', set(choices))
            if item.get('kind') == 'chat':
                choices.pop('permissionMode', None)
                pending.discard('permissionMode')
                item.get('_controlRestoreIssues', {}).pop('permissionMode', None)
                for key in ('_idleRestoreControls', '_sessionControls'):
                    item.get(key, {}).pop('permissionMode', None)
        actionable = {'model_invalid', 'model_rejected', 'model_unavailable',
                      'effort_invalid', 'effort_rejected', 'effort_reset_unavailable', 'effort_unavailable',
                      'permission_mode_invalid', 'permission_mode_rejected', 'permission_mode_unavailable',
                      'permission_mode_reset_unavailable', 'bypass_opt_in_required'}
        for name, apply in (('model', bridge.set_model), ('effort', bridge.set_effort),
                            ('permissionMode', bridge.set_permission_mode)):
            if name not in pending or name not in choices or (only is not None and name not in only):
                continue
            if name == 'effort' and 'model' in pending:
                continue
            try:
                if name == 'permissionMode' and name not in item.get('_sessionControls', {}):
                    # Reapply observed CLI state without turning an inherited
                    # queue setting into a new user selection. A late ACK must
                    # retain this distinction after a control timeout too.
                    bridge._idle_permission_restore = True
                apply(choices[name])
            except BridgeError as exc:
                process = getattr(bridge, 'process', None)
                if (exc.code not in actionable or bridge.closed or getattr(bridge, 'stopping', False)
                        or (process is not None and process.poll() is not None)):
                    raise
                with self.lock:
                    item.setdefault('_controlRestoreIssues', {})[name] = {
                        'control': name, 'code': exc.code, 'message': str(exc)}
            else:
                with self.lock:
                    pending.discard(name)
                    item.setdefault('_controlRestoreIssues', {}).pop(name, None)
                    self._capture_control_baselines(item, bridge)
        self._publish_control_restore(item, bridge)

    def _emit_bridge(self, sid, bridge, kind, data):
        # A retired child's delayed status/init must not change a replacement
        # connection for the same task.
        if kind == 'progress_record':
            return self._emit_progress(sid, data, bridge=bridge)
        with self.lock:
            item = self.sessions.get(sid)
            if self._shutdown_state == 'closed' or item is None or item.get('_deleting') or sid in self.chat_spaces.pending or item.get('bridge') is not bridge or item.get('_idleReleasing'):
                return
            if (kind == 'status' and data.get('state') == 'stopped' and data.get('runId')
                    and data['runId'] != item.get('lastRunId')):
                return  # An earlier stop must not overwrite a newly accepted turn.
            if kind in {'tool_activity', 'progress_record', 'run_activity', 'file_write', 'file_command'} and (not getattr(bridge, '_tool_activity_run_id', None)
                    or bridge._tool_activity_run_id != item.get('lastRunId')):
                return  # Connection preparation is not a submitted user turn.
            if kind == 'file_command':
                before = item.get('_artifactSnapshot')
                identifier = data.get('toolUseId')
                if (before is not None and not item.get('_observationPending')
                        and data.get('runId') == item.get('lastRunId')
                        and data.get('tool') in {'Bash', 'PowerShell'}
                        and isinstance(identifier, str) and 0 < len(identifier) <= 256):
                    if len(before.commands) < 200:
                        before.commands.add(identifier)
                    else:
                        before.limited = True
                return
            if kind == 'file_write':
                before = item.get('_artifactSnapshot')
                if (before is None or item.get('_observationPending') or data.get('runId') != item.get('lastRunId')
                        or data.get('change') not in (None, 'created', 'modified')):
                    return
                name = workspace_write_name(Path(item['workspace']), data.get('path'))
                if name is not None:
                    key = Path(name)
                    if key not in before.writes and len(before.writes) >= 200:
                        before.limited = True
                    else:
                        before.writes.setdefault(key, data.get('change'))
                    # Other runs may observe this same disk delta, but must
                    # never acquire ownership from it. Preserve a conflict hint
                    # even when the writer finishes before those runs do.
                    for other in self.sessions.values():
                        other_before = other.get('_artifactSnapshot')
                        if (other is not item and other_before is not None
                                and other['workspace'] == item['workspace']):
                            if len(other_before.foreign_writes) < 200:
                                other_before.foreign_writes.add(key)
                elif item.get('kind', 'work') == 'work' and isinstance(data.get('path'), str):
                    # Native successful-write receipts identify one file. Keep
                    # access separate from workspace result-list attribution.
                    path = Path(data['path'])
                    root = workspace_folder(item)
                    if path.is_absolute() and not path.is_relative_to(root):
                        self.result_file_access.record(sid, root, path, data['runId'])
                return  # This evidence is internal. It is never a UI activity.
            origin = (None if kind in {'background_tasks', 'background_assistant', 'background_result'}
                      else (item, item.get('lastRunId')))
        # Terminal observation must not inherit this validation lock. emit()
        # repeats the owned-child check before and after its filesystem work.
        self.emit(sid, kind, data, _bridge=bridge, _origin=origin)

    def answer_choice(self, sid, choice_id, *, option_id=None, text=None):
        from .choices import answer
        with self.lock:
            item = self.get(sid)
            choice = item.get('choice')
            if not choice or not isinstance(choice_id, str) or choice['id'] != choice_id:
                raise ValueError('이미 답변했거나 만료된 선택 질문입니다.')
            if item['state'] not in {'idle', 'done'}:
                raise ValueError('현재 요청이 끝난 뒤 선택해 주세요.')
            if not item.get('trusted'):
                raise ValueError('업무 저장 위치를 다시 확인한 뒤 선택해 주세요.')
            if item.get('_choiceAnswerClaim'):
                raise ValueError('이 선택 질문의 답변을 처리하고 있습니다.')
            value = answer(choice, option_id=option_id, custom=text)
            claim = (choice_id, secrets.token_hex(16))
            item['_choiceAnswerClaim'] = claim
        try:
            # Reconnecting may wait for reader-thread ACKs. The app lock must
            # be released; the claim still prevents duplicate answer/normal sends.
            self.send(sid, value, [], _choice_claim=claim)
            with self.lock:
                return {'ok': True, 'session': self.public(item)}
        finally:
            with self.lock:
                if item.get('_choiceAnswerClaim') == claim:
                    item.pop('_choiceAnswerClaim', None)
                    self.dispatch.request_retention()

    def _emit_progress(self, sid, data, *, bridge=None):
        # Detailed evidence is synchronous/durable for the CLI reader, but its
        # disk commit must not monopolize queue controls for every open task.
        # Keep the same bridge/run admission before I/O and recheck before
        # publishing so a late record cannot become the next turn's event.
        io_done = threading.Event()
        with self.lock:
            item = self.sessions.get(sid)
            if (self._shutdown_state == 'closed' or item is None or item.get('_deleting')
                    or sid in self.chat_spaces.pending or self.session_visibility.contains(sid)
                    or item.get('_idleReleasing') or not isinstance(data, dict)
                    or not item.get('lastRunId') or data.get('runId') != item['lastRunId']
                    or item.get('state') not in {'starting', 'running', 'approval', 'question'}
                    or bridge is not None and (item.get('bridge') is not bridge
                        or getattr(bridge, '_tool_activity_run_id', None) != item['lastRunId'])):
                return
            run_id = item['lastRunId']
            self._chat_io.setdefault(sid, set()).add(io_done)
        try:
            # Prime committed metadata outside app.lock even for the first row.
            self.progress_logs.metadata(sid)
            metadata = self.progress_logs.append(sid, data)
            with self.lock:
                if (metadata is None or self.sessions.get(sid) is not item
                        or self._shutdown_state == 'closed' or item.get('_deleting')
                        or sid in self.chat_spaces.pending or self.session_visibility.contains(sid)
                        or item.get('lastRunId') != run_id
                        or item.get('state') not in {'starting', 'running', 'approval', 'question'}
                        or bridge is not None and item.get('bridge') is not bridge):
                    return
                item['seq'] += 1
                item['events'] = [event for event in item['events'] if event['type'] != 'progress_changed']
                item['events'].append({'seq': item['seq'], 'type': 'progress_changed',
                                       'data': {'runId': run_id, 'progress': metadata}})
                trim_events(item)
        finally:
            with self.lock:
                self._chat_io.get(sid, set()).discard(io_done)
                if not self._chat_io.get(sid):
                    self._chat_io.pop(sid, None)
                io_done.set()

    def progress_page(self, sid, **filters):
        # As with attachment reads, deletion waits for this chat's I/O only.
        # A slow disk/page must not block unrelated cancel/reorder requests.
        with self.chat_io(sid):
            result = self.progress_logs.page(sid, **filters)
            with self.lock:
                self.get(sid)  # Do not disclose a task archived during the read.
            return result

    def progress_tool_detail(self, sid, **filters):
        # Use the same lifecycle gate as paged history, without holding the
        # application lock during storage I/O for an expanded tool card.
        with self.chat_io(sid):
            result = self.progress_logs.tool_detail(sid, **filters)
            with self.lock:
                self.get(sid)
            return result

    def _event_current(self, sid, bridge=None, origin=None):
        item = self.sessions.get(sid)
        return (self._shutdown_state != 'closed' and item is not None and not item.get('_deleting')
                and sid not in self.chat_spaces.pending and not self.session_visibility.contains(sid)
                and (origin is None or item is origin[0] and item.get('lastRunId') == origin[1])
                and (bridge is None or item.get('bridge') is bridge and not item.get('_idleReleasing')))

    @staticmethod
    def _reset_context_notices(item):
        item.pop('contextNoticeShown', None)
        item.pop('contextCriticalNoticeShown', None)

    @staticmethod
    def _retained_context(item, connection):
        if (item.get('kind') != 'work' or not item.get('sessionId')
                or item.get('sessionId') != connection.get('sessionId')):
            return None
        old = (item.get('connection') or {}).get('model')
        new = connection.get('model')
        if old and new and not models_match(old, new):
            return None
        return context_snapshot(item.get('contextUsage'))

    @staticmethod
    def _context_pending(item):
        # Read-only expiry also covers a child which never answers. No
        # per-turn timers, and a silent control cannot block history forever.
        pending = item.get('_contextPending')
        return bool(pending and pending[:2] == (item.get('sessionId'), item.get('lastRunId'))
                    and (len(pending) == 2 or time.monotonic() <= pending[2]))

    @staticmethod
    def _clear_context_usage(item):
        previous = item.pop('contextUsage', None)
        if isinstance(previous, dict):
            # The event buffer and task share this one reading. Retire the
            # ephemeral labels there too, without changing old meter totals.
            previous.pop('breakdown', None)
        item.pop('_contextPending', None)

    @staticmethod
    def _retire_conversation_context(item):
        """Keep UI records/profile while retiring cleared native context."""
        LocalApp._reset_context_notices(item)
        LocalApp._clear_context_usage(item)
        item['_contextInvalidated'] = True
        item.pop('contextCompaction', None)
        handoff = item.get('handoff')
        if (isinstance(handoff, dict) and handoff.get('configRoot')
                and not item.get('importedConfigRoot')):
            item['importedConfigRoot'] = handoff['configRoot']
        for key in ('branch', 'handoff', '_handoffSeedRun'):
            item.pop(key, None)
        item['sessionId'] = None
        if isinstance(item.get('connection'), dict):
            item['connection']['sessionId'] = None

    @classmethod
    def _capture_native_identity(cls, item, bridge):
        if bridge is None:
            return
        if getattr(bridge, 'closed', False) is True:
            state = normalize_background_tasks(item.get('backgroundTaskState'), disconnected=True)
            if state != item.get('backgroundTaskState'):
                state['revision'] += 1
                item['backgroundTaskState'] = state
        # Restart detaches callbacks before waiting for child exit. A /clear
        # observed in that interval still retires its old identity and seeds.
        if getattr(bridge, '_conversation_resets', None):
            cls._retire_conversation_context(item)
        if (getattr(bridge, '_conversation_reset_pending', None) is None
                and getattr(bridge, 'session_id', None)):
            item['sessionId'] = bridge.session_id

    def emit(self, sid, kind, data, *, _bridge=None, _origin=None):
        if kind == 'progress_record':
            return self._emit_progress(sid, data, bridge=_bridge)
        if kind in {'result', 'error'} or kind == 'status' and data.get('state') == 'stopped':
            return self._emit_terminal(sid, kind, data, bridge=_bridge, origin=_origin)
        return self._emit_event(sid, kind, data, _bridge=_bridge, _origin=_origin)

    def _emit_event(self, sid, kind, data, *, _bridge=None, _origin=None, _terminal_clock=None):
        with self.lock:
            if not self._event_current(sid, _bridge, _origin):
                return
            item = self.get(sid, _internal=True)
            background_notices = []
            background_receipts_changed = False
            if kind == 'background_result':
                # Automatic task follow-ups do not complete the current request,
                # claim queued work, or publish a foreground completion notice.
                return
            if kind == 'background_tasks':
                if not isinstance(data, dict):
                    return
                clean = normalize_background_tasks(data)
                previous = normalize_background_tasks(item.get('backgroundTaskState'))
                from .background_tasks import (completion_identity, completion_unread,
                                               preserve_completion_receipts, terminal_transitions)
                preserve_completion_receipts(previous, clean)
                generation = clean['connectionGeneration']
                source = item.get('_backgroundSourceRevision')
                if not generation or source and source[0] == generation and clean['revision'] <= source[1]:
                    return
                # Only a live connection's observed transition can notify. A
                # first snapshot, history reload or reconnect must not replay
                # old completions. Follow-up replies remain independent below.
                if (source and source[0] == generation and _bridge is not None
                        and getattr(_bridge, 'closed', False) is not True):
                    background_notices = list(terminal_transitions(previous, clean))
                    for task in background_notices:
                        task['completionReceipt'] = {'id': completion_identity(task), 'seen': False}
                item['_backgroundSourceRevision'] = (generation, clean['revision'])
                # Keep old request cards after reconnect, but never present an
                # old process's last-known activity as currently running.
                from .background_tasks import MAX_AGENTS
                retired = normalize_background_tasks(previous, disconnected=True)
                archived = [row for row in retired['tasks']
                            if row.get('connectionGeneration') != generation]
                clean['tasks'] = (clean['tasks'] + archived)[:80]
                agents = clean.get('agents', []) + [row for row in retired.get('agents', [])
                                                    if row['connectionGeneration'] != generation]
                if agents:
                    clean['agents'] = agents[:MAX_AGENTS]
                clean['revision'] = previous['revision'] + 1
                background_receipts_changed = bool(background_notices) or completion_unread(previous) != completion_unread(clean)
                item['backgroundTaskState'] = clean
                data = {'id': sid, **self._background_public(item)}
            if kind == 'background_assistant':
                from .executions import safe_run_id
                if not isinstance(data, dict) or not isinstance(data.get('text'), str):
                    return
                # Retain only the originating request supplied by native
                # correlation. Missing identity must not inherit lastRunId.
                data = dict(data, runId=safe_run_id(data.get('runId')), backgroundReply=True,
                            createdAt=time.time())
            if kind in {'context_usage', 'context_unavailable'}:
                # Late replies cannot change a new turn, model, session or retired child.
                if (not isinstance(data, dict) or item.get('kind') != 'work' or item.get('state') not in ('idle', 'done')
                        or not data.get('runId') or item.get('lastRunId') != data['runId']
                        or not data.get('sessionId') or item.get('sessionId') != data['sessionId']
                        or item.get('_modelUpdating') or item.get('pendingRunId') or self.stop_state(item)):
                    return
                previous = context_snapshot(item.get('contextUsage'))
                if not previous and not self._context_pending(item):
                    return
                if kind == 'context_unavailable':
                    if previous:
                        return
                    data = dict(runId=item['lastRunId'], sessionId=item['sessionId'])
                else:
                    current = context_snapshot(data.get('contextUsage'), live=item.get('trusted') is True)
                    if not current:
                        return
                    expected = data.get('previousUsedTokens', current['usedTokens'])
                    if previous and (type(expected) is not int or previous['usedTokens'] != expected
                                     or previous['windowTokens'] != current.get('modelWindowTokens')):
                        return
                    item.pop('_contextInvalidated', None)
                    self._clear_context_usage(item)
                    item['contextUsage'] = current
                    data = dict(runId=item['lastRunId'], sessionId=item['sessionId'], contextUsage=current)
                    if previous and expected != current['usedTokens']:
                        data['previousUsedTokens'] = expected
                item.pop('_contextPending', None)
            # Keep the raw SDK report on the bridge. Only app commands belong
            # in the session view, capability catalog and command reloads.
            if kind in {'connected', 'commands_changed'} and isinstance(data, dict) and isinstance(data.get('slashCommands'), list):
                data = {**data, 'slashCommands': [row for row in data['slashCommands'] if not excluded_command(row)]}
            if kind in {'commands_changed', 'conversation_reset'}:
                if (not isinstance(data, dict) or not item.get('sessionId')
                        or data.get('sessionId') != item['sessionId']):
                    return
                if kind == 'commands_changed':
                    if not isinstance(data.get('slashCommands'), list):
                        return
                    connection = item.setdefault('connection', {})
                    connection['slashCommands'] = data['slashCommands']
                    if 'terminalSlashCommands' in data:
                        connection['terminalSlashCommands'] = data['terminalSlashCommands']
                    flags = connection.get('reported')
                    connection['reported'] = {**(flags if isinstance(flags, dict) else {}), 'commands': True}
                    connection['commandAliases'] = data['commandAliases'] = command_aliases(connection)
                else:
                    reset_id = data.get('conversationId')
                    if (data.get('trigger') != 'clear' or not isinstance(reset_id, str)
                            or not re.fullmatch(r'[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}', reset_id)
                            or not item.get('lastRunId') or item.get('state') not in {'starting', 'running', 'stopping'}
                            or item.get('_lastConversationReset') == (reset_id, item['lastRunId'])):
                        return
                    item['_lastConversationReset'] = (reset_id, item['lastRunId'])
                    # /clear retires the previous conversation immediately, even
                    # if the CLI exits before its next init. Never restore a fork
                    # or inject a previously delivered handoff into fresh context.
                    self._retire_conversation_context(item)
                    data = dict(data, runId=item['lastRunId'])
                    # Retain the visible history, including a durable acknowledgement.
                    # The next native init owns the new resume ID, not conversationId.
                    self._emit_event(sid, 'assistant', {
                        'text': 'Claude 대화 문맥을 초기화했습니다. 이전 기록은 앱에 남습니다.'
                    }, _bridge=_bridge, _origin=_origin)
            if (_bridge is not None and kind == 'status' and data.get('state') == 'stopped'
                    and data.get('runId') and data['runId'] != item.get('lastRunId')):
                return
            if kind == 'run_activity':
                from .tool_activity import normalize_run_activity
                if (not isinstance(data, dict) or data.get('runId') != item.get('lastRunId')
                        or item.get('state') not in {'starting', 'running', 'approval', 'question'}
                        or item.get('_modelUpdating') or item.get('_connecting')):
                    return
                clean = normalize_run_activity(data)
                previous = item.get('runActivity')
                if clean is None or (previous and (clean['updatedAt'] < previous['updatedAt'] or clean == previous)):
                    return
                item['runActivity'] = clean
                item['seq'] += 1
                item['events'] = [event for event in item['events'] if event['type'] != 'run_activity']
                item['events'].append({'seq': item['seq'], 'type': kind, 'data': clean})
                trim_events(item)
                return
            if kind in {'request', 'choice'} or kind == 'status' and data.get('state') in {'starting', 'running'}:
                self.upgrade.invalidate()
            if kind in {'connected', 'model_changed', 'effort_changed', 'permission_mode_changed', 'control_restore_changed'}:
                # The event stream is also a connection snapshot: the browser
                # replaces its connection on system/init. Preserve the same
                # owned-child liveness marker as public(), without waiting for
                # another GET before enabling live permission controls.
                bridge = item.get('bridge')
                data = dict(data, controlRestore=item.get('_controlRestore'),
                            connected=bool(bridge and not bridge.closed))
            if kind in {'assistant', 'assistant_delta', 'queued_user'}:
                data = dict(data, runId=item.get('lastRunId'))
            if kind in {'assistant', 'assistant_delta'}:
                # Keep the first observed text-block time across streaming and
                # finalization so restoring a conversation does not lift all
                # tool activity above its surrounding explanations.
                key = (data.get('messageId'), data.get('index', 0))
                prefix = item.get('_displayStreams', {}).get(key, {}) if isinstance(key[0], str) and type(key[1]) is int else {}
                data = dict(data, createdAt=prefix.get('createdAt', time.time()))
            if kind == 'status' and data.get('state') in {'starting', 'running'} and item.get('lastRunId'):
                data = dict(data, runId=item['lastRunId'])
            if kind == 'tool_activity':
                from .tool_activity import merge_activity, normalize_activity
                # Capture callbacks retain their originating turn. Never relabel
                # a late result or replay as evidence for a newer user request.
                if (not item.get('lastRunId') or not isinstance(data, dict)
                        or data.get('runId') is not None and data.get('runId') != item.get('lastRunId')):
                    return
                clean = normalize_activity(data, run_id=item.get('lastRunId'))
                if clean is None:
                    return
                before = item.get('toolActivity', [])
                item['toolActivity'] = merge_activity(before, clean)
                if item['toolActivity'] == before:
                    return
                data = next((row for row in item['toolActivity'] if row['id'] == clean['id'] and row.get('runId') == clean.get('runId')), None)
                if data is None:
                    return
            if kind == 'execution':
                from .executions import merge_execution, normalize_execution
                clean = normalize_execution(data, run_id=item.get('lastRunId'))
                if clean is None:
                    return
                item['executions'] = merge_execution(item.get('executions', []), clean)
                data = next((row for row in item['executions'] if row['id'] == clean['id'] and row.get('runId') == clean.get('runId')), None)
                if data is None:
                    return
            if kind in {"assistant", "background_assistant"}:
                data = dict(data, entryId=secrets.token_hex(16))
                native_uuid = data.pop('_nativeUuid', None)
                item["messages"].append({"role": "assistant", "text": str(data["text"])[:100000], 'entryId': data['entryId'],
                    **({'_nativeUuid': native_uuid} if native_uuid and kind == 'assistant' else {}),
                    'runId': data.get('runId') if kind == 'background_assistant' else item.get('lastRunId'),
                    'createdAt': data['createdAt'], **({'backgroundReply': True} if kind == 'background_assistant' else {})})
                removed = item["messages"][:-150]
                item["messages"] = item["messages"][-150:]
                # Keep the UI mirror bounded; the CLI owns the full transcript.
                while len(item["messages"]) > 1 and sum(len(row.get("text", "")) for row in item["messages"]) > 500000:
                    removed.append(item["messages"].pop(0))
                retain_run_timings(item['messages'], removed)
            elif kind == 'choice':
                from .choices import normalize
                clean = normalize(data)
                if item.get('_choiceSourceKey') == clean['id']:
                    return
                item['_choiceSourceKey'] = clean['id']
                data = {**clean, 'id': secrets.token_hex(16)}
                item['choice'] = data
            elif kind == 'choice_closed':
                item.pop('choice', None)
            elif kind == 'verification':
                item['verification'] = data
            elif kind == "request":
                previous = item['requests'].get(data['id'])
                data = {**data, '_attentionId': previous['_attentionId'] if previous and previous.get('_attentionId') else secrets.token_hex(16)}
                item["requests"][data["id"]] = data
                item["state"] = "question" if data["tool"] == "AskUserQuestion" else "approval"
            elif kind == "request_closed":
                item["requests"].pop(data["id"], None)
                # A fast CLI can finish before the HTTP approval handler returns.
                # Closing that old question must not turn a completed task into
                # an endless spinner (nor hide another pending question).
                if item['state'] in {'starting', 'running', 'question', 'approval'}:
                    remaining = list(item['requests'].values())
                    item['state'] = ('question' if remaining[-1]['tool'] == 'AskUserQuestion' else 'approval') if remaining else 'running'
                data['state'] = item['state']
            elif kind == "status":
                item["state"] = data["state"]
                if data['state'] in {'starting', 'running', 'stopped'}:
                    self._clear_context_usage(item)
                    item.pop('contextCompaction', None)
                if data["state"] == "stopped":
                    item["requests"].clear()
                    item.pop('choice', None)
                    bridge = item.get('bridge')
                    # A cooperative interrupt keeps this exact CLI and its
                    # acknowledged model, effort and permission choices alive.
                    self._capture_native_identity(item, bridge)
                    if bridge is None or bridge.closed:
                        item['modelOverride'] = None
                        item['permissionModeOverride'] = None
                    if isinstance(item.get('connection'), dict):
                        item['connection'] = self.public(item)['connection']
                        data['connection'] = item['connection']
            elif kind == "connected":
                retained = self._retained_context(item, data)
                previous_model = (item.get('connection') or {}).get('model')
                if previous_model and data.get('model') and not models_match(previous_model, data['model']):
                    item['_contextInvalidated'] = True
                self._clear_context_usage(item)
                pending = data.get('contextPending') is True
                item["connection"] = {k: v for k, v in data.items() if k not in ('contextPending', 'contextUsage')}
                item['connection']['commandAliases'] = command_aliases(item['connection'])
                data = dict(item["connection"])
                if retained:
                    item['contextUsage'] = data['contextUsage'] = retained
                elif (pending and item.get('kind') == 'work' and item.get('lastRunId')
                      and item.get('sessionId') and item['sessionId'] == data.get('sessionId')
                      and item.get('state') in ('idle', 'done') and not item.get('pendingRunId')
                      and not current_compaction(item)):
                    item['_contextPending'] = (item['sessionId'], item['lastRunId'], time.monotonic() + CONTROL_TIMEOUT)
                    data.update(contextPending=True, lastRunId=item['lastRunId'])
                if item.get('sessionId') != data.get('sessionId'):
                    item.pop('contextCompaction', None)
                item["sessionId"] = data.get("sessionId")
                item['modelOverride'] = data.get('modelOverride')
                item['permissionModeOverride'] = data.get('permissionModeOverride')
            elif kind == "model_changed":
                self._clear_context_usage(item)
                item['_contextInvalidated'] = True
                item.setdefault('connection', {}).update(data)
                item['modelOverride'] = data.get('modelOverride')
            elif kind == 'permission_mode_changed':
                item.setdefault('connection', {}).update(data)
                item['permissionModeOverride'] = data.get('permissionModeOverride')
                # A timed-out control can ACK later while the original work
                # continues. Remember only confirmed choices, never an unknown
                # timeout display or a mere unsolicited CLI status update.
                if (data.get('permissionModeControlAcknowledged') is True
                        and not data.get('permissionModeChangePending')
                        and data.get('permissionMode')):
                    bridge = item.get('bridge')
                    if getattr(bridge, '_workspace_default_permission_pending', False):
                        bridge._workspace_default_permission_pending = False
                        bridge._workspaceAutoDefaultChecked = True
                        self._default_permission_notice(item, data)
                    elif not getattr(bridge, '_idle_permission_restore', False):
                        self._remember_control(item, 'permissionMode',
                            data.get('permissionMode') if data.get('permissionModeOverride') is not None else None)
                    elif bridge is not None:
                        bridge._idle_permission_restore = False
                    if bridge is not None:
                        self._control_selected(item, bridge, 'permissionMode')
                        data['controlRestore'] = item.get('_controlRestore')
            elif kind in {'effort_changed', 'control_restore_changed'}:
                item.setdefault('connection', {}).update(data)
                item['modelOverride'] = data.get('modelOverride')
                item['permissionModeOverride'] = data.get('permissionModeOverride')
            elif kind == "result":
                # A terminal frame can race the interrupt acknowledgement.
                # Preserve its conversation identity without announcing a
                # completed request while the stop still awaits confirmation.
                if self.stop_state(item) == 'stopping' or item.get('state') == 'stopping':
                    if data.get('sessionId'):
                        item['sessionId'] = data['sessionId']
                    self.save(sid)
                    return
                native = item.get('sessionId')
                item["sessionId"] = data.get("sessionId")
                item["state"] = "done"
                seed_run = item.pop('_handoffSeedRun', None)
                if (seed_run and seed_run == item.get('lastRunId') and item.get('handoff')
                        and re.fullmatch(r'[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}', item['sessionId'] or '')):
                    item['handoff']['deliveredTo'] = item['sessionId']
                context = (context_snapshot(data.get('contextUsage'), live=item.get('trusted') is True)
                           if item.get('kind', 'work') == 'work' and item['sessionId'] else None)
                # A late first measurement needs an explicit, memory-only grant
                # for this result. Missing usage alone never authorizes an update.
                self._clear_context_usage(item)
                run = item.get('lastRunId')
                if (data.pop('contextPending', None) is True and data.get('contextUsage') is None
                        and not data.get('contextCompacted') and item.get('kind') == 'work'
                        and item['sessionId'] and (not native or native == item['sessionId'])
                        and run and data.get('runId', run) == run and data.get('lastRunId', run) == run
                        and not item.get('_modelUpdating') and not item.get('pendingRunId') and not self.stop_state(item)):
                    item['_contextPending'] = (item['sessionId'], run, time.monotonic() + CONTROL_TIMEOUT)
                    data['contextPending'] = True
                item.pop('_contextInvalidated', None)
                item['contextUsage'] = context
                data['contextUsage'] = context
                # Only a matching native boundary plus the successful terminal
                # event can confirm compression. Never infer it from user text.
                item.pop('contextCompaction', None)
                automatic = data.pop('contextAutoCompacted', None) is True
                if (data.pop('contextCompacted', None) is True
                        and data.get('runId', run) == run and data.get('lastRunId', run) == run):
                    marker = current_compaction(item, {'runId': run, 'sessionId': native, 'auto': automatic})
                    if marker:
                        self._reset_context_notices(item)
                        item['contextCompaction'] = marker
                        data['contextCompacted'] = True
                        if marker.get('auto'):
                            data['contextAutoCompacted'] = True
                if item.get('branch') and item['sessionId'] == item['branch']['childSessionId']:
                    item['branch']['status'] = 'active'
                    data['branch'] = public_branch(item['branch'])
                item['verification'] = data.get('verification')
            elif kind == "error":
                self._clear_context_usage(item)
                item.pop('contextCompaction', None)
                item["state"] = "error"
                item["requests"].clear()
                item.pop('choice', None)
                self._remember_missing_resume(item, data.get('code'), data.get('resumeSessionId'))
                if "resumeSessionId" in data and data.get('code') != 'resume_session_not_found':
                    item["sessionId"] = data["resumeSessionId"]
            terminal = kind in {'result', 'error'} or kind == 'status' and data.get('state') == 'stopped'
            if terminal:
                data = dict(data)
                data.pop('runTiming', None)  # Only this process can measure a request.
                timing = self._finish_run_timing(item, kind, data, _terminal_clock)
                if timing is not None:
                    data['runTiming'] = timing
                    if (kind == 'result' and not item.get('requests') and not item.get('choice')
                            and (item.get('verification') or {}).get('state') != 'needs-review'):
                        previous = normalize_result_receipt(item.get('resultReceipt'))
                        if previous is None or previous['runId'] != timing['runId']:
                            item['resultReceipt'] = {
                                'revision': previous['revision'] + 1 if previous else 1,
                                'seenRevision': previous['seenRevision'] if previous else 0,
                                'runId': timing['runId']}
                data['resultReceipt'] = normalize_result_receipt(item.get('resultReceipt'))
            if kind in {'status', 'result', 'error'}:
                state = self.public(item)
                data = dict(data, **{key: state[key] for key in ('stopState', 'connectionStopped', 'cleanupRetryable')})
                if kind == 'status':
                    data['runStartedAt'] = state['runStartedAt']
            if kind in {'request', 'request_closed', 'queued_user'}:
                data = dict(data, runId=item.get('lastRunId'), runStartedAt=self._run_started_at(item))
            if terminal:
                item.pop('runActivity', None)
                from .executions import normalize_executions
                from .tool_activity import normalize_activities
                item['executions'] = normalize_executions(item.get('executions', []), interrupted=True)
                item['toolActivity'] = normalize_activities(item.get('toolActivity', []), interrupted=True)
                data['toolActivity'] = list(item['toolActivity'])
                data['artifacts'] = list(item.get('artifacts', []))
                data['observedChanges'] = list(item.get('observedChanges', []))
                data['lastRunId'] = item.get('lastRunId')
            metadata_updated = kind in {'assistant', 'connected', 'commands_changed', 'conversation_reset', 'result', 'error', 'model_changed', 'choice', 'permission_mode_changed'} or terminal
            activity = (kind in {'assistant', 'queued_user', 'request', 'request_closed', 'choice', 'choice_closed'}
                        or terminal and timing is not None)
            activity = activity and not any(item.get(key) for key in ('_connecting', '_modelUpdating', '_permissionUpdating'))
            if metadata_updated or activity:
                previous_activity, now = last_activity_at(item), time.time()
                item['lastActivityAt'] = now if activity else previous_activity
                if metadata_updated:
                    item['updated'] = now
            if kind in {'connected', 'permission_mode_changed', 'control_restore_changed',
                        'model_changed', 'effort_changed', 'status', 'result', 'error'}:
                data = dict(data, permissionDefaultNotice=item.get('permissionDefaultNotice') or '',
                            permissionPreferenceNotice=item.get('permissionPreferenceNotice') or '')
            if kind in {'connected', 'conversation_reset', 'result'}:
                item.pop('_missingResumeId', None)
            track_display_event(item, kind, data)
            item["seq"] += 1
            if kind == 'background_tasks':
                # Each snapshot is complete. Keep one copy of the activity
                # histories in the replay queue, even during parallel work.
                item['events'] = [event for event in item['events'] if event['type'] != kind]
            item["events"].append({"seq": item["seq"], "type": kind, "data": data})
            trim_events(item)
            if kind == 'background_tasks' and background_receipts_changed:
                # Completion/read metadata belongs in the lazy navigation index
                # as well as the body; ordinary progress still uses batched I/O.
                self.save(sid)
            elif kind in {'execution', 'tool_activity', 'background_tasks', 'context_usage'}:
                self._save_progress_history(sid)
            elif kind in {"assistant", "background_assistant", "connected", "commands_changed", "conversation_reset", "result", "error", "model_changed", 'choice', 'permission_mode_changed'} or terminal:
                self.save(sid)
            if kind == 'background_tasks':
                self.update_tray()
                if hasattr(self, 'desktop'):
                    for task in background_notices:
                        # The bounded durable inbox owns duplicate suppression,
                        # preferences and delayed delivery; no new poller/timer.
                        identity = 'background:' + task['completionReceipt']['id']
                        self._publish_notification(sid, item['title'],
                            'completed' if task['state'] == 'completed' else 'error', identity,
                            summary=task['description'], background_state=task['state'])
            if kind in {'request', 'request_closed', 'choice', 'choice_closed', 'status', 'result', 'error'}:
                pending = attention_snapshot(self.visible_sessions())
                self.notifier.update(pending)
                self.update_tray()
                if hasattr(self, 'desktop'):
                    self.desktop.retain_attention(pending['items'])
                    for notice in pending['items']:
                        self._publish_notification(notice['sessionId'], notice['title'], 'attention', notice['id'],
                            summary=notice.get('summary', ''))
                    if (kind in {'result', 'error'} and item.get('lastRunId') and not item.get('_modelUpdating') and not item.get('_connecting')
                            and not (kind == 'result' and any(row['sessionId'] == sid for row in pending['items']))):
                        notification_kind = 'error' if kind == 'error' or (data.get('verification') or {}).get('state') == 'needs-review' else 'completed'
                        self._publish_notification(sid, item['title'], notification_kind,
                                             kind + ':' + item['lastRunId'])
            if kind == 'result' and _bridge is not None and self._shutdown_state == 'running':
                run_id = item.get('lastRunId')
                if self.pending_work_title(sid, run_id) and item.get('_attemptedWorkTitleRun') != run_id:
                    item['_attemptedWorkTitleRun'] = run_id
                    question = next((m.get('text', '') for m in item.get('messages', ())
                                     if m.get('role') == 'user' and m.get('runId') == run_id), '')
                    model = getattr(_bridge, 'turn_model', None) or getattr(_bridge, 'model', None)
                    if getattr(_bridge, 'command', None):
                        self.work_titles.offer(sid, run_id, _bridge.command, _bridge.info, _bridge.cwd,
                                               model, question, getattr(_bridge, 'effort', None))
            if hasattr(self, 'dispatch'):
                self.dispatch.observe(sid, kind, data)

    @staticmethod
    def _validate_choice_claim(item, claim):
        pending = item.get('_choiceAnswerClaim')
        if pending is not None and pending != claim:
            raise ValueError('선택 질문의 답변을 처리한 뒤 다음 요청을 보내 주세요.')
        if claim is not None and (pending != claim or item.get('choice', {}).get('id') != claim[0]):
            raise ValueError('이미 답변했거나 만료된 선택 질문입니다.')

    @staticmethod
    def validate_attachments(attachments, *, allow_directories=False):
        if not isinstance(attachments, list) or len(attachments) > 12:
            raise ValueError('파일은 한 번에 12개까지 선택할 수 있습니다.')
        paths = []
        for value in attachments:
            if not isinstance(value, str) or not value:
                raise ValueError('첨부 파일의 전체 경로를 확인해 주세요.')
            candidate = Path(value).expanduser()
            if not candidate.is_absolute() or '..' in candidate.parts:
                raise ValueError('첨부 파일의 전체 경로를 확인해 주세요.')
            path = workspace_path(candidate).resolve(strict=True)
            if allow_directories and path.is_dir():
                paths.append(str(path))
                continue
            if not path.is_file() or path.suffix.lower() not in REFERENCE_FILE_TYPES:
                raise ValueError('지원하지 않는 파일 형식입니다. 문서·이미지·소스·EXE·압축 파일을 선택해 주세요.')
            paths.append(str(path))
        return list(dict.fromkeys(paths))

    @with_connection_slot
    def send(self, sid, text, attachments, trusted=False, *, _choice_claim=None, _dispatch_claim=None):
        self.validate_table_sources(sid, text)
        with self.chat_io(sid) as item:
            chat = item.get('kind') == 'chat'
            with self.lock:
                if chat and item.get('_chatPreparing'):
                    raise ValueError('첨부 내용을 준비하고 있어요. 잠시 후 다시 보내 주세요.')
                if chat:
                    item['_chatPreparing'] = True
            try:
                return self._send(sid, text, attachments, trusted, _choice_claim=_choice_claim, _dispatch_claim=_dispatch_claim)
            finally:
                if chat:
                    with self.lock:
                        item.pop('_chatPreparing', None)

    def validate_session_attachments(self, item, attachments):
        paths = self.validate_attachments(attachments, allow_directories=item.get('kind') != 'chat')
        if item.get('kind') == 'chat':
            return self.attachment_store.owned_paths(item['id'], paths)
        for path in paths:
            owner = self.attachment_store.owner(path)
            if owner and (owner in self.chat_spaces.pending or self.sessions.get(owner, {}).get('kind') == 'chat'):
                raise ValueError('일반 대화의 첨부 사본은 공유하지 않습니다. 원본 파일을 이 업무에 다시 첨부해 주세요.')
        return paths

    def _send(self, sid, text, attachments, trusted=False, *, _choice_claim=None, _dispatch_claim=None):
        if not isinstance(text, str) or not text.strip() or len(text) > 32000:
            raise ValueError("요청은 1~32,000자로 입력해 주세요.")
        if not isinstance(attachments, list) or len(attachments) > 12:
            raise ValueError("파일은 한 번에 12개까지 선택할 수 있습니다.")
        with self.lock:
            self._require_running()
            current = self.get(sid)
            runtime_options = self.chat_runtime_options(current)
            self._validate_remembered_trust(current)
            chat = current.get('kind') == 'chat'
            if current.get('_restarting'):
                raise ValueError('Claude 연결을 재시작하고 있습니다. 끝난 뒤 요청을 보내 주세요.')
            if current.get('_dispatchClaim') != _dispatch_claim:
                raise ValueError('대기 요청을 전송하고 있습니다. 잠시 후 다시 보내 주세요.')
            self._check_stopping(current)
            self._validate_choice_claim(current, _choice_claim)
            old_bridge = current.get('bridge')
            slash = not chat and checked_command_token(text) and not self.demo
            if current.get('_controlRestore') and old_bridge is not None and not old_bridge.closed:
                raise ControlRestoreRequired(connection=self.public(current)['connection'])
            workspace_folder(current)
            workspace_recovery.ensure_launch_available(self, current)
            if not current.get('trusted') and trusted is not True:
                raise ValueError('다시 시작하기 전에 작업 폴더의 설정 실행에 동의해 주세요.')
            self._check_import_context(current, reuse=True)
            if (current['state'] in {'starting', 'running', 'question', 'approval'}
                    or current.get('_modelUpdating') or current.get('_permissionUpdating') or current.get('_connecting')
                    or getattr(old_bridge, '_control_active', False)):
                raise ValueError('현재 진행 중인 작업을 먼저 마치거나 중지해 주세요.')
            paths = self.validate_session_attachments(current, attachments)
            self._require_cli_ready()
            if not self.demo:
                if old_bridge is not None and old_bridge.closed and getattr(old_bridge, 'cleanup_complete', False) is not True:
                    raise BridgeError('stop_cleanup_unverified', '이전 업무 연결의 종료를 확인한 뒤 다시 요청해 주세요.', '이전 연결 중지 상태 확인')
                if old_bridge is None or old_bridge.closed:
                    if not self.connection_capacity_available(current):
                        raise ValueError(f'연결된 대화가 {MAX_CONNECTIONS}개입니다. 다른 업무의 연결을 종료한 뒤 다시 시도해 주세요.')
                    self._resume_options(current)
                elif current.get('branch', {}).get('status') == 'pending':
                    self._resume_options(current)
            if slash and old_bridge is not None and not old_bridge.closed:
                route_command(text, old_bridge.connection_state(), has_attachments=bool(paths))
            # Persist protection only for an admitted, validated request, before
            # preparing a child or changing conversation/choice state. A failed
            # manifest write must leave no empty CLI occupying a connection slot.
            if not chat and '〔책갈피 참고〕\n' in text:
                from .bookmark_references import checked_copies
                self.attachment_store.mark_used(paths + checked_copies(self, sid, text))
            else:
                self.attachment_store.mark_used(paths)
            if not chat and trusted is True:
                self._approve_workspace(current)
            branch = current.get('branch') or {}
            pending_answer = branch.get('scope') == 'answer' and branch.get('status') == 'pending'
            restore = (not self.demo and bool(pending_answer or current.get('_sessionControls') or current.get('_idleRestoreControls') or current.get('_idleReleased') or self._needs_default_permission(current))
                       and (old_bridge is None or old_bridge.closed or current.get('_needsControlRestore')))
        chat_content, notices, sync_content_hash = (None, [], None)
        if chat:
            chat_content, notices = prepare_chat_content(text.strip(), paths, self.chat_spaces.path(sid) / 'cache')
            if paths:
                from .session_reconcile import content_fingerprint
                sync_content_hash = content_fingerprint(chat_content)
            if paths and not any(row.get('status') in {'read', 'partial'} for row in notices):
                raise ValueError('첨부파일을 읽지 못했어요. ' + ' '.join(row['message'] for row in notices))
        # An explicit first command may need a handshake. It must never become
        # a natural-language question on a CLI that doesn't know the name.
        if restore or (slash and (old_bridge is None or old_bridge.closed)):
            self.connect(sid, _dispatch_claim=_dispatch_claim)
        with self.lock:
            item = self.get(sid)
            if item.get('_restarting'):
                raise ValueError('Claude 연결을 재시작하고 있습니다. 끝난 뒤 요청을 보내 주세요.')
            workspace_recovery.ensure_launch_available(self, item)
            if item.get('_controlRestore'):
                raise ControlRestoreRequired(connection=self.public(item)['connection'])
            if item.get('_dispatchClaim') != _dispatch_claim:
                raise ValueError('대기 요청을 전송하고 있습니다. 잠시 후 다시 보내 주세요.')
            self._check_stopping(item)
            self._validate_choice_claim(item, _choice_claim)
            if not item.get("trusted") and trusted is not True:
                raise ValueError("다시 시작하기 전에 작업 폴더의 설정 실행에 동의해 주세요.")
            if restore:
                workspace_folder(item)
                self._check_import_context(item, reuse=True)
            if (item["state"] in {"starting", "running", "question", "approval"}
                    or item.get('_modelUpdating') or item.get('_permissionUpdating') or item.get('_connecting')
                    or getattr(item.get('bridge'), '_control_active', False)):
                raise ValueError("현재 진행 중인 작업을 먼저 마치거나 중지해 주세요.")
            if restore and item.get('branch', {}).get('status') == 'pending':
                self._resume_options(item)  # Recheck even after control-only preparation.
            if restore:
                paths = self.validate_session_attachments(item, attachments)
            self._require_cli_ready()
            if slash:
                command_bridge = item.get('bridge')
                if command_bridge is None or command_bridge.closed:
                    raise ValueError('연결이 종료되어 명령을 보내지 않았어요. 다시 연결해 주세요.')
                route_command(text, command_bridge.connection_state(), has_attachments=bool(paths))
            start_ticket = None
            run_id = uuid.uuid4().hex
            if not chat:
                start_ticket = self._begin_observation(item, 'start', run_id)
                start_ticket.update(previousRunId=item.get('lastRunId'), previousState=item['state'])
                # Reserve the same task before releasing the lock. Other tasks'
                # controls remain available, while no second prompt can enter.
                item['state'] = 'starting'
        send_error = None
        try:
            if start_ticket:
                captured = self._capture_observation(Path(start_ticket['workspace']), run_id, session_id=sid)
            with self.lock:
                if start_ticket:
                    if (not self._observation_current(item, start_ticket) or start_ticket.get('cancelled')
                            or item.get('lastRunId') != start_ticket['previousRunId']
                            or item.get('_dispatchClaim') != _dispatch_claim):
                        raise BridgeError('send_preparation_cancelled',
                            '요청 준비가 중지되어 Claude에 보내지 않았습니다. 입력 내용을 확인한 뒤 다시 보내 주세요.',
                            '중지 후 요청 내용 확인')
                    self._require_running()
                if not self.demo:
                    bridge = item.get("bridge")
                    if slash:
                        if bridge is not command_bridge or bridge.closed:
                            raise ValueError('연결이 변경되어 명령을 보내지 않았어요. 다시 확인해 주세요.')
                        command_text = route_command(text, bridge.connection_state(), has_attachments=bool(paths))
                    if bridge is not None and bridge.closed and getattr(bridge, 'cleanup_complete', False) is not True:
                        raise BridgeError('stop_cleanup_unverified', '이전 업무 연결의 종료를 확인한 뒤 다시 요청해 주세요.', '이전 연결 중지 상태 확인')
                    if bridge is None or bridge.closed:
                        self._check_import_context(item)
                        if not self.connection_capacity_available(item):
                            raise ValueError(f"연결된 대화가 {MAX_CONNECTIONS}개입니다. 다른 업무의 연결을 종료한 뒤 다시 시도해 주세요.")
                        resume_options = self._resume_options(item)
                        bridge = ClaudeSession(self.command, self.info, Path(item["workspace"]),
                                               lambda kind, data: self._emit_bridge(sid, bridge, kind, data), resume_options.pop('resume'), **resume_options,
                                               **runtime_options,
                                               **({'allow_bypass_permissions': True} if item.get('_allowBypass') else {}))
                        bridge._background_spool_dir = self.state / 'background-replies'
                        item["bridge"] = bridge
                        item['modelOverride'] = None
                        item.pop('connection', None)  # no stale init evidence during reconnect
                if item.get('choice'):
                    self.emit(sid, 'choice_closed', {'id': item['choice']['id']})
                item.pop('_choiceSourceKey', None)
                item.pop('verification', None)
                self._clear_context_usage(item)
                item.pop('contextCompaction', None)
                item["trusted"] = True
                item["attachments"] = list(dict.fromkeys(item.get("attachments", []) + paths))
                if chat and not item['messages'] and re.fullmatch(r'새 (?:업무|대화)(?: \((?:[2-9]|[1-9][0-9]+)\))?', item['title']):
                    item["title"] = self.unique_title(text.strip().splitlines()[0][:35], sid)
                if not chat and item.get('titleSource') == 'default' and not item['messages']:
                    item['_pendingWorkTitleRun'] = run_id
                user_entry_id = secrets.token_hex(16)
                item["messages"].append({"role": "user", "text": text.strip(), "files": paths, "entryId": user_entry_id})
                if chat:
                    item['messages'][-1]['attachmentReads'] = notices
                    item['attachmentReads'] = notices
                    if sync_content_hash:
                        item['messages'][-1]['_syncContentHash'] = sync_content_hash
                if _dispatch_claim is not None:
                    item['messages'][-1]['requestId'] = _dispatch_claim
                item["state"] = "starting"
                item['updated'] = time.time()
                item['lastActivityAt'] = item['updated']
                item['lastRunId'] = run_id
                # Runtime-only: the server owns this request even while its view is closed.
                # A restarted app restores stopped history, not an in-flight execution.
                item['runStartedAt'] = item['updated']
                item['_runTimer'] = {'runId': run_id, 'startedAt': item['runStartedAt'], 'monotonic': time.monotonic()}
                item.pop('_missingResumeId', None)
                track_display_event(item, 'status', {'state': 'starting'})
                item.pop('runActivity', None)
                item['messages'][-1]['runId'] = item['lastRunId']
                if not chat:
                    item['_artifactSnapshot'] = captured
                    item['artifactObservation'] = item['_artifactSnapshot'].public() | {'attribution': 'tool'}
                if start_ticket:
                    item.pop('_observationPending', None)
                prompt = command_text.strip() if slash else text.strip()
                if chat:
                    prompt = chat_content
                elif paths:
                    label = "사용자가 선택한 원본 파일·폴더 경로(JSON):" if any(Path(value).is_dir() for value in paths) else "사용자가 선택한 원본 파일 경로(JSON):"
                    prompt += "\n\n" + label + "\n" + json.dumps(paths, ensure_ascii=False)
                note = item.get('handoff')
                if note and (not note.get('deliveredTo') or note['deliveredTo'] != item.get('sessionId')):
                    from .task_handoff import is_command, prompt_digest, seed_prompt
                    if not is_command(text.strip()):
                        prompt = seed_prompt(note, prompt)
                        item['messages'][-1]['_handoffPromptDigest'] = prompt_digest(prompt)
                        item['_handoffSeedRun'] = run_id
                self.save(sid)
                if _dispatch_claim is not None:
                    self.emit(sid, 'queued_user', {'text': text.strip(), 'files': paths, 'requestId': _dispatch_claim, 'entryId': user_entry_id})
                if self.demo:
                    if chat:
                        self.emit(sid, 'connected', {'model': '화면 체험 · AI 미호출', 'skills': [], 'tools': [], 'mcp': []})
                        self.emit(sid, 'assistant', {'text': '일반 대화 화면 체험입니다. 첨부 사본의 형식과 읽기 범위를 확인했으며 실제 AI에는 전달하지 않았어요.'})
                        self.emit(sid, 'result', {})
                    else:
                        from .demo import run
                        threading.Thread(target=run, args=(self, sid, text), daemon=True).start()
                else:
                    try:
                        bridge._tool_activity_run_id = item['lastRunId']
                        bridge.send(prompt)
                    except (ValueError, OSError, subprocess.SubprocessError) as exc:
                        send_error = exc
            if send_error is not None:
                # Error observation also runs outside the request admission lock.
                failure = {'message': str(send_error), 'code': getattr(send_error, 'code', 'send_failed')}
                if getattr(send_error, 'diagnostic', None):
                    failure['diagnostic'] = send_error.diagnostic
                self.emit(sid, 'error', failure, _origin=(item, run_id))
                raise send_error
            return user_entry_id
        finally:
            if start_ticket:
                with self.lock:
                    if (item.get('_observationPending') is start_ticket
                            and not start_ticket.get('cancelled') and item['state'] == 'starting'):
                        item['state'] = start_ticket['previousState']
                self._end_observation(item, start_ticket)


    def respond(self, sid, rid, allow, answers=None, permission_choice_id=None):
        if type(allow) is not bool:
            raise ValueError("승인 또는 거절을 선택해 주세요.")
        if self.demo:
            from .demo import respond
            respond(self, sid, rid, allow, answers)
        else:
            bridge = self.get(sid).get("bridge")
            if not bridge:
                raise ValueError("연결이 종료된 질문입니다.")
            if permission_choice_id is None:
                bridge.respond(rid, allow, answers)
            else:
                bridge.respond(rid, allow, answers, permission_choice_id=permission_choice_id)

    def stop(self, sid, *, disconnect=False):
        if type(disconnect) is not bool:
            raise ValueError('연결 종료 여부를 확인해 주세요.')
        with self.lock:
            item = self.get(sid)
            if item.get('_restarting'):
                raise ValueError('Claude 연결을 재시작하고 있습니다. 끝난 뒤 다시 시도해 주세요.')
            if item.get('_connectionProbe') is not None:
                raise ValueError('업무 연결 확인을 마친 뒤 다시 시도해 주세요.')
            if item.get('_stopAdmission'):
                raise BridgeError('stop_in_progress', '현재 작업을 중지하고 있습니다.', '중지 완료 후 이어서 보내기')
            item.pop('_pendingWorkTitleRun', None)
            self.work_titles.cancel(sid)
            self.dispatch.manual_stop(sid)
            preparing = item.get('_observationPending')
            if preparing and preparing['phase'] == 'start':
                preparing['cancelled'] = True
                # Preparation has not written a prompt. Cancel its admission
                # immediately; do not interrupt an idle reusable connection.
                self._emit_event(sid, 'status', {'state': 'stopped', 'label': '요청 준비를 중지했어요'})
                if not disconnect:
                    return {'ok': True, 'session': self.public(item)}
            bridge = item.get('bridge')
            marker = secrets.token_hex(16)
            origin = (item, item.get('lastRunId'))
            # Reserve even an empty connection: a late no-bridge stopped event
            # must not cancel a new request admitted after this click.
            item['_stopAdmission'] = marker
            if not bridge:
                if item.get('_capacityReservation'):
                    item['_capacityCancelled'] = True
        try:
            if not bridge:
                self.emit(sid, "status", {"state": "stopped", "label": "중지했어요"}, _origin=origin)
            else:
                # Capture the target before releasing admission. A concurrent
                # restart must never turn this click into stopping its new child.
                if disconnect:
                    bridge.interrupt(disconnect=True)
                else:
                    bridge.interrupt()
        finally:
            with self.lock:
                if item.get('_stopAdmission') == marker:
                    item.pop('_stopAdmission', None)
        with self.lock:
            return {'ok': True, 'session': self.public(self.get(sid))}

    def allowed_file(self, sid, value, *, allow_directory=False):
        item = self.get(sid)
        if not isinstance(value, (str, Path)) or not str(value) or len(str(value)) > 32767:
            raise ValueError('파일 경로를 확인해 주세요.')
        candidate = Path(value).expanduser()
        if not candidate.is_absolute() or '..' in candidate.parts:
            raise ValueError('파일의 전체 경로를 확인해 주세요.')
        path = workspace_path(candidate).resolve(strict=True)
        if item.get('kind') == 'chat':
            self.chat_runtime_options(item)
            self.attachment_store.owned_paths(sid, [str(path)])
        root = workspace_folder(item)
        if not (allow_directory and path.is_dir()) and (not path.is_file() or path.suffix.lower() not in SAFE_FILES):
            raise ValueError("미리보기를 지원하지 않는 파일입니다.")
        attached = any(isinstance(value, str) and Path(value) == path for value in item.get('attachments', []))
        if not path.is_relative_to(root) and not attached:
            if item.get('kind', 'work') == 'work' and path.is_file():
                if self.result_file_access.allows(sid, root, path):
                    return path
                run_id = reply_file_run(item, root, path)
                if run_id:
                    proposal = self.result_file_access.propose(sid, root, path, run_id)
                    raise ExternalResultAccessRequired(proposal)
            raise ValueError("이 대화의 작업 폴더 또는 직접 선택한 파일만 열 수 있습니다.")
        return path

    def authorize_result_file(self, sid, token):
        with self.lock:
            item = self.require_work(sid)
            if self._shutdown_state != 'running' or item.get('_deleting'):
                raise ValueError('파일을 열 업무를 다시 확인해 주세요.')
            path = self.result_file_access.confirm(sid, workspace_folder(item), token)
        return {'ok': True, 'path': str(path)}

    def reveal_file(self, sid, value):
        from .external_apps import REVEAL_TYPES, open_document, open_folder
        if self.demo:
            raise ValueError('파일 탐색기는 실사용 모드에서 열 수 있어요.')
        item = self.get(sid)
        if item.get('kind', 'work') == 'work':
            root = workspace_folder(item)
            if workspace_write_name(root, value) is not None and Path(value).suffix.lower() in REVEAL_TYPES:
                path = Path(value)
                try:
                    workspace_path(path).stat()
                except (FileNotFoundError, NotADirectoryError):
                    parent = path.parent
                    while parent != root and not parent.is_dir():
                        parent = parent.parent
                    return dict(open_folder(parent), action='reveal')
                return open_document(path, 'reveal')
        # An attachment permits selecting that file, never an outside parent
        # or a general chat's private workspace if the attachment is missing.
        return open_document(self.allowed_file(sid, value), 'reveal')

    def project_preview_availability(self, sid, path):
        """Do not extend an attachment grant into access to its sibling files."""
        with self.lock:
            item = self.get(sid)
            self._validate_remembered_trust(item)
            if item.get('kind', 'work') != 'work':
                return False, '관련 파일을 함께 보려면 해당 폴더를 업무로 열어 주세요. 현재 화면과 코드는 계속 확인할 수 있어요.'
            if not item.get('trusted'):
                return False, '업무 폴더를 확인한 뒤 웹 미리보기를 사용할 수 있어요.'
            root = workspace_folder(item)
            if not path.is_relative_to(root):
                return False, '관련 파일을 함께 보려면 이 HTML이 있는 폴더를 업무로 열어 주세요.'
            return True, ''

    def open_project_preview(self, sid, value, origin):
        with self.lock:
            path = self.allowed_file(sid, value)
            allowed, reason = self.project_preview_availability(sid, path)
            if not allowed:
                raise ValueError(reason)
            root = workspace_folder(self.get(sid))
            if path.suffix.lower() not in {'.html', '.htm'}:
                raise ValueError('웹으로 볼 HTML 파일을 선택해 주세요.')

        def authorize(candidate, expected_root):
            # Resource requests must not hydrate histories or rediscover files.
            # Keep this short and never call it while holding the manager lock.
            with self.lock:
                item = self.sessions.get(sid)
                if (self._shutdown_state != 'running' or not item
                        or item.get('kind', 'work') != 'work'
                        or item.get('_deleting') or item.get('_removingFromList')
                        or self.session_visibility.contains(sid)):
                    return False
                self._validate_remembered_trust(item)
                return (item.get('trusted') is True and expected_root == root
                        and workspace_folder(item) == root and candidate.is_relative_to(root))

        return self.project_previews.create(path, root, origin=origin, owner=sid, authorize=authorize)

    def close_project_preview(self, sid, identifier):
        if not isinstance(sid, str) or not isinstance(identifier, str):
            raise ValueError('닫을 미리보기를 확인해 주세요.')
        self.project_previews.close(identifier, owner=sid)
        return {'ok': True}

    def _trusted_table_owner(self, sid):
        item = self.require_work(sid)
        self._validate_remembered_trust(item)
        if not item['trusted']:
            raise ValueError('먼저 이 업무의 폴더를 확인해 주세요.')
        return item

    def _table_preview(self, sid, value):
        self._trusted_table_owner(sid)
        path = self.allowed_file(sid, value)
        if path.suffix.lower() not in {'.csv', '.tsv'}:
            raise ValueError('CSV 또는 TSV 표를 선택해 주세요.')
        table = build_preview(path)
        # Recheck access after the potentially slow read; an attachment or task can
        # be withdrawn while the preview is being parsed.
        item = self._trusted_table_owner(sid)
        if self.allowed_file(sid, value) != path:
            raise ValueError('표 경로가 변경되었어요. 사용할 파일을 다시 확인해 주세요.')
        return item, path, table

    @staticmethod
    def table_coordinates(data):
        if 'rows' in data or 'columns' in data:
            if 'rowNumber' in data or 'rows' not in data or 'columns' not in data:
                raise ValueError('표 범위의 행과 열을 함께 선택해 주세요.')
            return {'rows': data['rows'], 'columns': data['columns']}
        return {'row_number': data.get('rowNumber')}

    def table_reference(self, sid, value, version, row_number=None, *, rows=None, columns=None):
        item, path, table = self._table_preview(sid, value)
        return self._issue_table_reference(item, path, table, version, row_number, rows=rows, columns=columns)

    def review_table_reference(self, sid, data):
        action, number = data.get('action'), data.get('referenceId')
        if action == 'check':
            if set(data) != {'id', 'action', 'text'} or not isinstance(data['text'], str) or len(data['text']) > 100000:
                raise ValueError('확인할 표 인용 내용을 확인해 주세요.')
            self._trusted_table_owner(sid)
            self.validate_table_sources(sid, data['text'])
            return {'ok': True}
        fields = {'id', 'action', 'referenceId'}
        if action == 'replace':
            fields.add('version')
            fields.update({'rows', 'columns'} if 'rows' in data or 'columns' in data else {'rowNumber'})
        if action not in ('review', 'replace') or set(data) != fields:
            raise ValueError('표 인용 교체 요청을 확인해 주세요.')
        # A review has exactly one source: the receipt issued to this session.
        # Row numbers identify positions within a single version, never records across versions.
        value, _, previous_row, previous_scope = self.drafts.issued_table_source(sid, number)
        try:
            item, path, table = self._table_preview(sid, value)
        except (ValueError, OSError) as exc:
            raise StaleTableReference('이 업무에서 인용한 원본 표를 열 수 없어요. 폴더 접근과 파일을 확인해 주세요.', number) from exc
        if table.get('kind') != 'table' or not table.get('rows'):
            raise StaleTableReference('원본 표에 선택할 수 있는 행이 없어요.', number)
        if action == 'review':
            result = {'referenceId': number, 'path': str(path), 'previousRowNumber': previous_row, 'version': table['version']}
            if previous_scope is not None:
                result['previousRows'], result['previousColumns'] = previous_scope
            return result
        return self._issue_table_reference(item, path, table, data['version'], replaces=number, **self.table_coordinates(data))

    @staticmethod
    def _range_excerpt(table, rows, columns):
        for indexes, limit in ((rows, len(table['rows'])), (columns, len(table['columns']))):
            if (not isinstance(indexes, list) or not 1 <= len(indexes) <= limit or
                    any(type(index) is not int or not 1 <= index <= limit for index in indexes) or
                    len(set(indexes)) != len(indexes)):
                raise ValueError('미리보기에 표시된 원본 행과 열을 중복 없이 선택해 주세요.')
        data = {'열': [[col, table['columns'][col - 1]] for col in columns],
                '행': [[row, [table['rows'][row - 1][col - 1] for col in columns]] for row in rows]}
        quote = json.dumps(data, ensure_ascii=False, separators=(',', ':'))
        # Preserve all original cell values, including Unicode line breaks, in one physical line.
        for separator in ('\x85', '\u2028', '\u2029'):
            quote = quote.replace(separator, f'\\u{ord(separator):04x}')
        return f"데이터 {','.join(map(str, rows))}행 · {','.join(map(str, columns))}열", quote

    def _issue_table_reference(self, item, path, table, version, row_number=None, *, rows=None, columns=None, replaces=None):
        if (not isinstance(version, str) or not re.fullmatch(r'[0-9a-f]{64}', version)
                or table.get('kind') != 'table' or table.get('version') != version):
            raise StaleTableReference('표가 변경되었어요. 최신 표를 열고 인용할 행을 선택해 주세요.',
                                      replaces, can_review=replaces is not None)
        def inline(value):
            return ' '.join(value.split())
        scope = None
        if rows is not None or columns is not None:
            if row_number is not None:
                raise ValueError('단일 행과 표 범위 중 하나를 선택해 주세요.')
            label, quote = self._range_excerpt(table, rows, columns)
            row_number, scope = rows[0], [rows, columns]
        else:
            if type(row_number) is not int or not 1 <= row_number <= len(table['rows']):
                raise ValueError('미리보기에 표시된 행을 선택해 주세요.')
            label = f'데이터 {row_number}행'
            quote = ' | '.join(f'{inline(col)}: {inline(cell)}' for col, cell in zip(table['columns'], table['rows'][row_number - 1]))
        if len(quote) > 8000:
            raise ValueError('표 인용은 본문 8,000자까지 가능해요. 필요한 행과 열을 줄여 주세요.')
        number = self.drafts.record_table_source(item['id'], str(path), version, row_number, scope=scope, replaces=replaces)
        root = workspace_folder(item)
        name = path.relative_to(root).as_posix() if path.is_relative_to(root) else path.name
        reference = {'referenceId': number, 'text': f'〔표 인용 {number}〕 {inline(name)} · {label}\n{quote}'}
        if replaces is not None:
            reference['replaces'] = replaces
        return reference

    def validate_table_sources(self, sid, text):
        # No file or database reads for messages without a selected-row receipt.
        if not isinstance(text, str) or '〔표 인용 ' not in text:
            return
        checked = {}
        for number, value, expected in self.drafts.table_sources(sid, text):
            if value not in checked:
                try:
                    path = self.allowed_file(sid, value)
                    if path.suffix.lower() not in {'.csv', '.tsv'}:
                        raise ValueError('Unexpected table type')
                    with path.open('rb') as source:
                        raw = source.read(MAX_TABLE_BYTES + 1)
                    checked[value] = hashlib.sha256(raw).hexdigest() if len(raw) <= MAX_TABLE_BYTES else None
                except (ValueError, OSError):
                    checked[value] = None
            if expected != checked[value]:
                raise StaleTableReference(f'표 인용 {number}의 원본이 바뀌었거나 열 수 없어요. 최신 표에서 인용할 행을 확인해 주세요.',
                                          number, can_review=checked[value] is not None)

    def file_listing(self, sid, directory=''):
        item = self.get(sid)
        if item.get('kind') == 'chat':
            return {'files': [], 'directory': '', 'limited': False, 'errors': 0}
        return list_materials(workspace_folder(item), directory)

    def files(self, sid, directory=''):
        return self.file_listing(sid, directory)['files']

    def pick(self, kind, initial_directory=None):
        if os.name != "nt":
            raise ValueError("이 버전의 파일 선택 창은 Windows에서 지원합니다. 경로를 입력해 주세요.")
        if kind not in {"folder", "files", "claude-config", "claude-executable"}:
            raise ValueError("올바른 선택 종류가 아닙니다.")
        if initial_directory is not None:
            if not isinstance(initial_directory, str) or not initial_directory or not Path(initial_directory).is_absolute():
                raise ValueError('선택 창을 시작할 폴더를 확인해 주세요.')
            initial_directory = str(folder(initial_directory))
        if not self.dialog_lock.acquire(blocking=False):
            raise ValueError("이미 열린 파일 선택 창을 먼저 닫아 주세요.")
        try:
            with self.lock:
                self._require_running()
                self._picker_cancel.clear()
            owner = workspace_window_handle()
            with private_picker_directory() as directory:
                result_path = Path(directory) / 'result.json'
                args = [powershell_path(), "-NoLogo", "-NoProfile", "-ExecutionPolicy", "Bypass", "-STA", "-File",
                        str(Path(__file__).parent / "Pick-Path.ps1"), "-Kind", kind,
                        "-OwnerHandle", str(owner), "-ResultPath", str(result_path)]
                if initial_directory is not None:
                    args.extend(['-InitialDirectory', initial_directory])
                try:
                    # Console streams are diagnostics, never part of the response.
                    result = run_owned(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                       timeout=300, creationflags=HIDDEN, cancel_event=self._picker_cancel)
                except CancelledError as exc:
                    raise ValueError("앱을 종료하면서 파일 선택 창을 닫았습니다.") from exc
                except subprocess.TimeoutExpired as exc:
                    raise ValueError('선택 시간이 지나 창을 닫았습니다. 파일 선택 창을 다시 열어 주세요.') from exc
                response = read_picker_result(result_path, kind)
                if result.returncode:
                    raise ValueError('파일 선택 창을 열지 못했습니다. 경로를 직접 입력해 주세요.')
                return response
        finally:
            self.dialog_lock.release()

    def close(self, *, force=False):
        # Close admission before stopping any service, preserving lock ordering.
        with self.lock:
            with self._lifecycle:
                if self._shutdown_state in {'running', 'failed'}:
                    self._shutdown_state = 'closing'
                self._picker_cancel.set()
                for event in self._handoff_jobs.values():
                    event.set()
                if self._side_question:
                    self._side_question[2].set()
                self._recovery_handoff_previews.clear()
                self._answer_branch_previews.clear()
                self.customizations.cancel.set()
        with self._close_lock:
            with self._lifecycle:
                if self._shutdown_state == 'closed':
                    return True
            self.project_previews.close_all()
            updates_closed = True
            if hasattr(self, 'app_updates'):
                updates_closed = self.app_updates.close()
            if hasattr(self, 'release_history'):
                self.release_history.close()
            if hasattr(self, 'registration'):
                self.registration.close()
            if hasattr(self, 'dispatch'):
                self.dispatch.stop()
            issues = []
            if not self.work_titles.close():
                issues.append({'code':'title_cleanup_pending'})
            if not self.extensions.close():
                issues.append({'code': 'extension_cleanup_pending'})
            # A settings probe owns no user turn. Wake initialize waiters before
            # draining HTTP handlers even during an ordinary (non-force) quit.
            with self.lock:
                probes = [item['_connectionProbe'] for item in self.sessions.values() if item.get('_connectionProbe')]
                reply_probe = self._shell_response_probe
                if reply_probe is not None:
                    probes.append(reply_probe)
            for probe in probes:
                try:
                    if probe.close() is not True and probe is reply_probe:
                        issues.append({'code': 'process_cleanup_failed'})
                except Exception:
                    issues.append({'code': 'cleanup_exception'})
            cleaned = {}
            def close_bridges():
                with self.lock:
                    bridges = [(item['id'], item['bridge']) for item in self.sessions.values() if item.get('bridge')]
                for sid, bridge in bridges:
                    if id(bridge) in cleaned:
                        continue
                    cleaned[id(bridge)] = bridge  # Retain identity across both snapshots.
                    try:
                        # Closing children wakes initialize/control waiters.
                        if bridge.close() is not True:
                            code = ('descendants_unverified' if getattr(bridge, 'descendant_cleanup_uncertain', False) is True
                                    else 'process_cleanup_failed')
                            issues.append({'sessionId': sid, 'code': code})
                    except Exception:
                        issues.append({'sessionId': sid, 'code': 'cleanup_exception'})
            if force:
                close_bridges()
            deadline = time.monotonic() + SHUTDOWN_DRAIN_TIMEOUT
            with self._lifecycle:
                while self._active_operations or self._active_observations or self._shell_check_running:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        issues.append({'code': 'operations_pending' if self._active_operations or self._shell_check_running else 'file_observation_pending'})
                        break
                    self._lifecycle.wait(remaining)
            # A previously admitted operation may publish its bridge while the
            # first snapshot is taken. Never miss that child on final cleanup.
            close_bridges()
            # Seal under the app lock so late callbacks use synchronous storage.
            # Wait outside it: the final coalesced snapshot needs the same lock.
            with self.lock:
                for sid in self._progress_history.failed_sessions():
                    try:
                        self.save(sid)
                    except (OSError, ValueError):
                        issues.append({'sessionId': sid, 'code': 'history_save_failed'})
                self._progress_history.seal()
            if not self._progress_history.flush(SHUTDOWN_DRAIN_TIMEOUT, seal=True):
                issues.append({'code': 'history_save_pending'})
            if updates_closed is False and self.app_updates.close() is False:
                issues.append({'code': 'update_launcher_pending'})
            if not issues:
                # Keep the recovery window/tray available if owned cleanup has
                # not finished. A subsequent quit can retry the same handles.
                self.notifier.close()
                if hasattr(self, 'desktop'):
                    self.desktop.close()
            # Drain event writers before acknowledging a complete shutdown. A
            # stopped reader/interrupt worker can still deliver its last callback
            # after its owned process has exited; emit ignores those once closed.
            with self.lock:
                with self._lifecycle:
                    self._shutdown_issues = issues
                    self._shutdown_state = 'closed' if not issues else 'failed'
                    self._lifecycle.notify_all()
            return not issues


class AppClosing(ValueError):
    pass


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False
    # A fresh WebView opens many asset connections before desktop initialization
    # yields to serve_forever. Python 3.11's default backlog of five can drop
    # those connections before Handler sees them. This queues sockets, not
    # worker threads, and keeps the existing loopback-only listener unchanged.
    request_queue_size = 64

    def __init__(self, app, port=0):
        self.app = app
        super().__init__(("127.0.0.1", port), Handler)
        self.origin = "http://127.0.0.1:" + str(self.server_port)


class Handler(BaseHTTPRequestHandler):
    server_version = "CompanyWorkspace"

    def log_message(self, *args):
        pass  # URLs, auth tokens and file paths must never enter access logs.

    def _wait_for_event_disconnect(self, interval):
        # The browser opts in: aborting its fetch closes the request socket.
        # Other HTTP clients may half-close their write side and still expect a reply.
        try:
            readable, _, _ = select.select([self.connection], [], [], interval)
            if not readable:
                return False
            if not self.connection.recv(1, socket.MSG_PEEK):
                return True
        except ConnectionError:
            return True
        except (OSError, ValueError):
            pass
        # If probing is unavailable or more bytes are queued, keep the normal cadence.
        time.sleep(interval)
        return False

    def reply(self, data, status=200, content_type="application/json; charset=utf-8", *, location=None, csp=None):
        body = data if isinstance(data, bytes) else json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        if location is not None:
            self.send_header("Location", location)
        self.send_header("Content-Security-Policy", csp if csp is not None else "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; frame-src 'self' about:; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'")
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass

    def valid_request(self, auth=True):
        if self.headers.get("Host") != self.server.origin.removeprefix("http://"):
            return False
        origin = self.headers.get("Origin")
        if origin and origin != self.server.origin:
            return False
        if self.headers.get("Sec-Fetch-Site") == "cross-site":
            return False
        return not auth or hmac.compare_digest(self.headers.get("Authorization", ""), "Bearer " + self.server.app.token)

    def execution_access(self, *, identity_only=False):
        app = self.server.app
        if app.execution_mode != 'administrator':
            return True
        if os.name != 'nt':
            return False
        try:
            peer = app._execution_peer
            if peer is None:
                # The immutable native helper is created once. Do not put every
                # administrator request behind a conversation's disk commit.
                # The actual client identity/privilege check still runs below
                # for each request, outside both locks, exactly as before.
                with app._execution_peer_lock:
                    if app._execution_peer is None:
                        from .windows_peer import WindowsPeer
                        app._execution_peer = WindowsPeer()
                    peer = app._execution_peer
            return peer.check(self.connection.getsockname(), self.client_address, identity_only=identity_only)
        except (OSError, AttributeError, ValueError):
            return False

    def do_HEAD(self):
        if urlsplit(self.path).path.startswith('/project-preview/'):
            return self.server.app.project_previews.serve(self)
        self.send_error(501, 'Unsupported method')

    def do_OPTIONS(self):
        if urlsplit(self.path).path.startswith('/project-preview/'):
            return self.server.app.project_previews.serve(self)
        self.send_error(501, 'Unsupported method')

    def do_GET(self):
        route = urlsplit(self.path)
        if route.path.startswith('/project-preview/'):
            return self.server.app.project_previews.serve(self)
        # An extension's sandbox has an opaque origin. Share only this bundled
        # public font with it, never API responses or arbitrary local files.
        # Reuse the browser cache instead of embedding 7 MB of base64 per view.
        if (route.path == '/fonts/NotoSansKR-Variable.woff' and not route.query
                and self.headers.get('Host') == self.server.origin.removeprefix('http://')
                and self.headers.get('Origin') in (None, 'null', self.server.origin)):
            try:
                body = (ASSETS / 'fonts/NotoSansKR-Variable.woff').read_bytes()
            except OSError:
                return self.reply({'error': '글꼴 파일을 읽지 못했습니다.'}, 404)
            self.send_response(200)
            self.send_header('Content-Type', 'font/woff')
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Access-Control-Allow-Origin', '*')
            self.send_header('Cache-Control', 'private, max-age=3600')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.end_headers()
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                pass
            return
        if not self.valid_request(auth=route.path.startswith("/api/")):
            return self.reply({"error": "이 창의 연결 권한을 확인할 수 없습니다. 실행 아이콘으로 다시 열어 주세요."}, 403)
        try:
            app = self.server.app
            query = parse_qs(route.query)
            sid = query.get("id", [""])[0]
            if route.path.startswith('/api/') and not self.execution_access():
                if route.path == '/api/bootstrap':
                    return self.reply({'application':'company-workspace','workspaceVersion':WORKSPACE_VERSION,
                                       'demo':app.demo,'executionMode':app.execution_mode,'executionModeProtocol':EXECUTION_MODE_PROTOCOL,
                                       'upgradeProtocol':1,'window':app.window_state(), **app.shutdown_status()})
                return self.reply({'error':'관리자 앱의 요청은 같은 계정의 관리자 연결에서 처리합니다.'},403)
            if route.path == '/api/llm-usage':
                return self.reply(app.llm_usage.snapshot())
            if route.path == '/api/claude-shell':
                return self.reply(app.shell_snapshot())
            if route.path == '/api/drafts':
                return self.reply(app.draft_snapshot())
            if route.path == '/api/session-groups':
                return self.reply(app.session_groups.snapshot())
            if route.path == '/api/attachments/storage':
                with app.lock:
                    references = app.attachment_references()
                # The explicit read-only refresh may stat many files. Only the
                # reference snapshot needs the application state lock; cleanup
                # takes a fresh snapshot while serializing mutations separately.
                return self.reply(app.attachment_store.status(references, refresh=True))
            if route.path == '/api/sessions/archived':
                return self.reply(app.archived_sessions(query.get('q', [''])[0],
                    int(query.get('offset', ['0'])[0]), int(query.get('limit', ['50'])[0])))
            if route.path == "/api/appearance":
                return self.reply(app.appearance.snapshot())
            if route.path == '/api/recover-input':
                return self.reply(app.input_recovery_identity())
            if route.path == '/api/input-compatibility':
                return self.reply(app.input_compatibility_snapshot())
            if route.path == "/api/bootstrap":
                return self.reply(app.bootstrap())
            if route.path == '/api/extensions':
                return self.reply(app.extensions.snapshot(refresh=True))
            extension_view = re.fullmatch(r'/extension-ui/([a-z0-9.-]+)', route.path)
            if extension_view:
                if not self.execution_access():
                    return self.reply({'error': '이 창의 연결 권한을 확인할 수 없습니다.'}, 403)
                html = app.extensions.consume_view(extension_view.group(1), query.get('ticket', [''])[0])
                return self.reply(html, content_type='text/html; charset=utf-8', csp=UI_CSP)
            if route.path == '/api/app-update':
                return self.reply(app.app_updates.check())
            if route.path == '/api/app-registration':
                return self.reply(app.registration.snapshot())
            if route.path == '/api/app-update-history':
                return self.reply(app.release_history.snapshot())
            if route.path == '/api/execution-mode':
                return self.reply({'current': app.execution_mode, 'supported': False,
                                   'state': 'idle', 'phase': 'idle', 'target': None, 'error': None})
            if route.path == '/api/attention':
                return self.reply(app.attention())
            if route.path == '/api/upgrade':
                return self.reply(app.upgrade.status(query.get('requestId', [None])[0]))
            if route.path == '/api/claude-sessions':
                return self.reply(app.import_sessions(query.get('sessionId', [None])[0]))
            if route.path == '/api/schedules':
                return self.reply(app.dispatch.overview())
            if route.path == '/api/dispatch':
                app.require_work(sid)
                return self.reply(app.dispatch.snapshot(sid))
            if route.path == "/api/events":
                after = int(query.get("after", ["0"])[0])
                wait = self._wait_for_event_disconnect if query.get('cancelOnDisconnect') == ['1'] else None
                response = app.poll_events(sid, after, wait_for_disconnect=wait, _encoded=True)
                if response is not None:
                    self.reply(response)
                return
            if route.path == "/api/session":
                return self.reply(app.session_response(sid))
            if route.path == '/api/session/workspace-status':
                return self.reply(app.workspace_status(sid))
            if route.path == '/api/progress':
                return self.reply(app.progress_page(sid,
                    before=query.get('before', [None])[0], limit=query.get('limit', ['50'])[0],
                    run_id=query.get('runId', [None])[0]))
            if route.path == '/api/progress/tool':
                return self.reply(app.progress_tool_detail(sid,
                    run_id=query.get('runId', [None])[0],
                    tool_use_id=query.get('toolUseId', [None])[0],
                    tool=query.get('tool', [None])[0],
                    parent_tool_use_id=query.get('parentToolUseId', [None])[0]))
            if route.path == '/api/customizations':
                app.require_work(sid)
                if app.demo or not app.command:
                    raise ValueError('실제 Claude 업무에서 스킬·플러그인 설정을 확인할 수 있어요.')
                with app.lock:
                    item = dict(app.get(sid))
                    _, _, settings = app._session_metadata(item)
                return self.reply(settings.snapshot(str(workspace_folder(item)), query.get('scope', ['local'])[0]))
            if route.path == "/api/capabilities":
                if sid:
                    app.require_work(sid)
                with app.lock:
                    task = app.get(sid) if sid else None
                    selected = app.public(task) if task else None
                    inventory, _, _ = app._session_metadata(task)
                # Older clients retain the task-bound view. The explicit scope
                # is a read-only browsing context, never an execution/trust change.
                if 'scope' in query:
                    scope = query['scope'][0]
                    if scope not in {'common', 'folder'}:
                        raise ValueError('목록 조회 범위를 확인해 주세요.')
                    folder = None
                    if scope == 'folder':
                        raw_folder = query.get('workspace', [''])[0]
                        if not raw_folder or len(raw_folder) > 32767:
                            raise ValueError('목록을 확인할 폴더를 선택해 주세요.')
                        candidate = Path(raw_folder)
                        if not candidate.is_absolute():
                            raise ValueError('목록을 확인할 폴더는 전체 경로로 선택해 주세요.')
                        folder = workspace_path(candidate).resolve(strict=True)
                        if not folder.is_dir():
                            raise ValueError('목록을 확인할 실제 폴더를 선택해 주세요.')
                        if selected and Path(selected['workspace']).resolve(strict=True) != folder:
                            raise ValueError('선택한 목록 폴더와 연결 업무의 폴더가 다릅니다.')
                    elif 'workspace' in query:
                        raise ValueError('공통 설치 스킬에는 폴더를 지정하지 않습니다. 업무는 연결 목록의 출처로만 사용됩니다.')
                    return self.reply(catalog(selected, client=inventory,
                                              demo=app.demo, scope=scope,
                                              workspace=str(folder) if folder else None))
                return self.reply(catalog(selected, client=inventory,
                                          demo=app.demo, validate_workspace=workspace_folder))
            if route.path == "/api/files":
                return self.reply(app.file_listing(sid, query.get("directory", [""])[0]))
            if route.path == '/api/changes':
                return self.reply(app.file_changes(sid, query.get('run', [None])[0],
                                                   candidate_id=query.get('candidate', [None])[0]))
            if route.path == '/api/changes/file':
                return self.reply(app.file_changes(sid, query.get('run', [''])[0], query.get('file', [''])[0],
                                                   candidate_id=query.get('candidate', [None])[0]))
            if route.path == '/api/session/branch':
                return self.reply(app.fork_session(sid, preview=True))
            if route.path == "/api/results":
                return self.reply(app.results(sid))
            if route.path == "/api/preview":
                path = app.allowed_file(sid, query.get("path", [""])[0], allow_directory=True)
                if not source_preview_allowed(path, workspace_folder(app.get(sid))):
                    raise ValueError('숨김 설정 또는 인증 정보로 보이는 소스 파일은 미리보기에서 제외합니다.')
                preview = ({'kind': 'external', 'directory': True, 'name': path.name,
                            'message': '폴더 경로를 자료로 전달합니다. 하위 파일을 일괄 복사하거나 읽지 않으며, 이후 처리는 업무의 도구·승인 설정을 따릅니다.'}
                           if path.is_dir() else build_preview(path))
                if preview['kind'] == 'html':
                    available, reason = app.project_preview_availability(sid, path)
                    preview.update(webPreviewAvailable=available, webPreviewReason=reason)
                if preview['kind'] != 'external' and app.get(sid).get('observation'):
                    app.get(sid)['observation']['previewed'].add(str(path))
                return self.reply(preview)
            manual_path = unquote(route.path)
            if manual_path in {'/manual/guide', '/manual/' + MANUAL_FILENAME}:
                return self.reply((ASSETS.parent.parent / 'docs' / MANUAL_FILENAME).read_bytes(),
                                  content_type='text/html; charset=utf-8', csp=MANUAL_CSP)
            if manual_path == '/manual/' + STORY_FILENAME:
                return self.reply((ASSETS.parent.parent / 'docs' / STORY_FILENAME).read_bytes(),
                                  content_type='text/html; charset=utf-8', csp=MANUAL_CSP)
            if manual_path in MANUAL_ALIASES:
                return self.reply({}, 302, location='/manual/guide' + MANUAL_ALIASES[manual_path])
            assets = {"/": ("index.html", "text/html; charset=utf-8"), "/app.js": ("app.js", "text/javascript; charset=utf-8"),
                      "/path-picker.js": ("path-picker.js", "text/javascript; charset=utf-8"),
                      "/path-picker.css": ("path-picker.css", "text/css; charset=utf-8"),
                      "/composer.js": ("composer.js", "text/javascript; charset=utf-8"),
                      "/inline-controls.js": ("inline-controls.js", "text/javascript; charset=utf-8"),
                      "/error-help.js": ("error-help.js", "text/javascript; charset=utf-8"),
                      "/input-keys.js": ("input-keys.js", "text/javascript; charset=utf-8"),
                      "/focus-navigation.js": ("focus-navigation.js", "text/javascript; charset=utf-8"),
                      "/html-preview.js": ("html-preview.js", "text/javascript; charset=utf-8"),
                      "/result-explorer.js": ("result-explorer.js", "text/javascript; charset=utf-8"),
                      "/result-explorer.css": ("result-explorer.css", "text/css; charset=utf-8"),
                      "/row-drafts.js": ("row-drafts.js", "text/javascript; charset=utf-8"),
                      "/zoom-feedback.js": ("zoom-feedback.js", "text/javascript; charset=utf-8"),
                      "/zoom-feedback.css": ("zoom-feedback.css", "text/css; charset=utf-8"),
                      "/chat-shortcuts.js": ("chat-shortcuts.js", "text/javascript; charset=utf-8"),
                      "/chat-shortcuts.css": ("chat-shortcuts.css", "text/css; charset=utf-8"),
                      "/attention.js": ("attention.js", "text/javascript; charset=utf-8"),
                      "/desktop.js": ("desktop.js", "text/javascript; charset=utf-8"),
                      "/session-import.js": ("session-import.js", "text/javascript; charset=utf-8"),
                      "/session-groups.js": ("session-groups.js", "text/javascript; charset=utf-8"),
                      "/rich-content.js": ("rich-content.js", "text/javascript; charset=utf-8"),
                      "/input-recovery.js": ("input-recovery.js", "text/javascript; charset=utf-8"),
                      "/startup-health.js": ("startup-health.js", "text/javascript; charset=utf-8"),
                      "/startup-health.css": ("startup-health.css", "text/css; charset=utf-8"),
                      "/execution-view.js": ("execution-view.js", "text/javascript; charset=utf-8"),
                      "/rich-content.css": ("rich-content.css", "text/css; charset=utf-8"),
                      "/execution-view.css": ("execution-view.css", "text/css; charset=utf-8"),
                      "/tool-activity.js": ("tool-activity.js", "text/javascript; charset=utf-8"),
                      "/tool-activity.css": ("tool-activity.css", "text/css; charset=utf-8"),
                      "/request-timing.js": ("request-timing.js", "text/javascript; charset=utf-8"),
                      "/result-receipts.js": ("result-receipts.js", "text/javascript; charset=utf-8"),
                      "/request-timing.css": ("request-timing.css", "text/css; charset=utf-8"),
                      "/progress-view.js": ("progress-view.js", "text/javascript; charset=utf-8"),
                      "/progress-view.css": ("progress-view.css", "text/css; charset=utf-8"),
                      "/upgrade-handoff.js": ("upgrade-handoff.js", "text/javascript; charset=utf-8"),
                      "/upgrade-handoff.css": ("upgrade-handoff.css", "text/css; charset=utf-8"),
                      "/app-updates.js": ("app-updates.js", "text/javascript; charset=utf-8"),
                      "/registration.js": ("registration.js", "text/javascript; charset=utf-8"),
                      "/registration.css": ("registration.css", "text/css; charset=utf-8"),
                      "/release-history.js": ("release-history.js", "text/javascript; charset=utf-8"),
                      "/release-history.css": ("release-history.css", "text/css; charset=utf-8"),
                      "/appearance.js": ("appearance.js", "text/javascript; charset=utf-8"),
                      "/appearance.css": ("appearance.css", "text/css; charset=utf-8"),
                      "/extensions.js": ("extensions.js", "text/javascript; charset=utf-8"),
                      "/llm-usage.js": ("llm-usage.js", "text/javascript; charset=utf-8"),
                      "/llm-usage.css": ("llm-usage.css", "text/css; charset=utf-8"),
                      "/extension-import.js": ("extension-import.js", "text/javascript; charset=utf-8"),
                      "/extensions.css": ("extensions.css", "text/css; charset=utf-8"),
                      "/execution-mode.js": ("execution-mode.js", "text/javascript; charset=utf-8"),
                      "/app-updates.css": ("app-updates.css", "text/css; charset=utf-8"),
                      "/rendering.js": ("rendering.js", "text/javascript; charset=utf-8"),
                      "/conversation-nav.js": ("conversation-nav.js", "text/javascript; charset=utf-8"),
                      "/background-tasks.js": ("background-tasks.js", "text/javascript; charset=utf-8"),
                      "/answer-branch.js": ("answer-branch.js", "text/javascript; charset=utf-8"),
                      "/answer-branch.css": ("answer-branch.css", "text/css; charset=utf-8"),
                      "/chat-tools.js": ("chat-tools.js", "text/javascript; charset=utf-8"),
                      "/chat-tools.css": ("chat-tools.css", "text/css; charset=utf-8"),
                      "/background-receipts.js": ("background-receipts.js", "text/javascript; charset=utf-8"),
                      "/bookmark-picker.js": ("bookmark-picker.js", "text/javascript; charset=utf-8"),
                      "/bookmark-picker.css": ("bookmark-picker.css", "text/css; charset=utf-8"),
                      "/bookmark-references.js": ("bookmark-references.js", "text/javascript; charset=utf-8"),
                      "/bookmark-references.css": ("bookmark-references.css", "text/css; charset=utf-8"),
                      "/message-search.js": ("message-search.js", "text/javascript; charset=utf-8"),
                      "/message-search.css": ("message-search.css", "text/css; charset=utf-8"),
                      "/message-targets.js": ("message-targets.js", "text/javascript; charset=utf-8"),
                      "/message-targets.css": ("message-targets.css", "text/css; charset=utf-8"),
                      "/workspace-recovery.js": ("workspace-recovery.js", "text/javascript; charset=utf-8"),
                      "/workspace-recovery.css": ("workspace-recovery.css", "text/css; charset=utf-8"),
                      "/background-tasks.css": ("background-tasks.css", "text/css; charset=utf-8"),
                      "/session-tooltip.js": ("session-tooltip.js", "text/javascript; charset=utf-8"),
                      "/session-tooltip.css": ("session-tooltip.css", "text/css; charset=utf-8"),
                      "/conversation-nav.css": ("conversation-nav.css", "text/css; charset=utf-8"),
                      "/attachments.js": ("attachments.js", "text/javascript; charset=utf-8"),
                      "/drafts.js": ("drafts.js", "text/javascript; charset=utf-8"),
                      "/attachment-storage.js": ("attachment-storage.js", "text/javascript; charset=utf-8"),
                      "/attachment-storage.css": ("attachment-storage.css", "text/css; charset=utf-8"),
                      "/archived-tasks.js": ("archived-tasks.js", "text/javascript; charset=utf-8"),
                      "/archived-tasks.css": ("archived-tasks.css", "text/css; charset=utf-8"),
                      "/workflow.js": ("workflow.js", "text/javascript; charset=utf-8"),
                      "/capabilities.js": ("capabilities.js", "text/javascript; charset=utf-8"),
                      "/customizations.js": ("customizations.js", "text/javascript; charset=utf-8"),
                      "/productivity.js": ("productivity.js", "text/javascript; charset=utf-8"),
                      "/palette.js": ("palette.js", "text/javascript; charset=utf-8"),
                      "/layout.js": ("layout.js", "text/javascript; charset=utf-8"),
                      "/input-compatibility.js": ("input-compatibility.js", "text/javascript; charset=utf-8"),
                      "/input-compatibility.css": ("input-compatibility.css", "text/css; charset=utf-8"),
                      "/productivity.css": ("productivity.css", "text/css; charset=utf-8"),
                      "/review.css": ("review.css", "text/css; charset=utf-8"),
                      "/app.css": ("app.css", "text/css; charset=utf-8"),
                      "/fonts/NotoSansKR-Variable.woff": ("fonts/NotoSansKR-Variable.woff", "font/woff"),
                      "/favicon.ico": ("app-icon.ico", "image/vnd.microsoft.icon"),
                      "/icon.svg": ("icon.svg", "image/svg+xml"),
                      "/app-icon-192.png": ("app-icon-192.png", "image/png"),
                      "/app-icon-512.png": ("app-icon-512.png", "image/png")}
            if route.path in assets:
                name, mime = assets[route.path]
                payload = (ASSETS / name).read_bytes()
                if name == "index.html":
                    appearance = app.appearance.snapshot()
                    root = '<html lang="ko" data-appearance="%s" data-theme="%s">' % (appearance["theme"], appearance["effective"])
                    payload = payload.replace(b'<html lang="ko">', root.encode("utf-8"), 1)
                return self.reply(payload, content_type=mime)
            return self.reply({"error": "없는 화면입니다."}, 404)
        except (ValueError, OSError, KeyError) as exc:
            if isinstance(exc, ExternalResultAccessRequired):
                return self.reply({'error': str(exc), 'code': exc.code, 'resultFile': exc.result_file}, 403)
            if isinstance(exc, ExtensionError):
                return self.reply({'error': str(exc), 'code': exc.code}, exc.status)
            return self.reply({"error": str(exc)}, 400)

    def upload_extension(self):
        # The launcher transfers a bounded copy. No HTTP request may name a
        # local file for the host to read, and no receipt approves installation.
        self.close_connection = True
        if (not self.valid_request() or self.headers.get('Content-Type') != 'application/octet-stream'
                or self.headers.get('Transfer-Encoding')):
            return self.reply({'error': '허용되지 않은 확장 열기 요청입니다.'}, 403)
        try:
            from .extension_install import MAX_ARCHIVE
            length = int(self.headers.get('Content-Length', '0'))
            if not 0 < length <= MAX_ARCHIVE:
                return self.reply({'error': '확장 파일의 크기를 확인해 주세요.'}, 413)
            self.connection.settimeout(15)
            raw = self.rfile.read(length)
            if len(raw) != length:
                raise ValueError('확장 파일을 모두 받지 못했습니다. 다시 열어 주세요.')
            with self.server.app.operation():
                return self.reply(self.server.app.extensions.receive_package(raw))
        except ExtensionError as exc:
            return self.reply({'error': str(exc), 'code': exc.code}, exc.status)
        except (ValueError, OSError):
            return self.reply({'error': '확장 파일을 준비하지 못했습니다. 파일을 다시 열어 주세요.'}, 400)

    def upload_publish_file(self, extension_id):
        self.close_connection = True
        if (not self.valid_request() or self.headers.get('Content-Type') != 'application/octet-stream'
                or self.headers.get('Transfer-Encoding')):
            return self.reply({'error': '허용되지 않은 파일 전송입니다.'}, 403)
        try:
            from .extensions import MAX_PUBLISH_FILE
            size = int(self.headers.get('Content-Length', '0'))
            if not 0 < size <= MAX_PUBLISH_FILE:
                return self.reply({'error': '등록 파일은 64 MiB 이하여야 합니다.'}, 413)
            name = unquote(self.headers.get('X-File-Name', ''), errors='strict')
            self.connection.settimeout(30)
            with self.server.app.operation():
                return self.reply(self.server.app.extensions.receive_publish_file(extension_id, name, size, self.rfile))
        except ExtensionError as exc:
            return self.reply({'error': str(exc)}, exc.status)
        except (OSError, ValueError):
            return self.reply({'error': '파일을 전송하지 못했어요. 작성한 내용은 유지됩니다.'}, 400)

    def do_POST(self):
        if self.valid_request() and not self.execution_access(identity_only=urlsplit(self.path).path == '/api/window/open'):
            self.close_connection = True
            try:
                length=int(self.headers.get('Content-Length','0'))
                if 0<length<=MAX_BODY:
                    self.connection.settimeout(.5);self.rfile.read(length)
            except (OSError,ValueError):pass
            return self.reply({'error':'관리자 앱의 요청은 같은 계정의 관리자 연결에서 처리합니다.'},403)
        upload_match = re.fullmatch(r'/api/extensions/([a-z0-9.-]+)/upload', urlsplit(self.path).path)
        if upload_match:
            return self.upload_publish_file(upload_match.group(1))
        if urlsplit(self.path).path == '/api/attachments/upload':
            return self.upload_attachment()
        if urlsplit(self.path).path == '/api/extensions/import/file':
            return self.upload_extension()
        if not self.valid_request() or self.headers.get("Content-Type", "").split(";")[0] != "application/json":
            # Closing a socket with an unread POST body can reset the response
            # on Windows. Discard only a small, declared body; never parse it or
            # execute the rejected operation, and never wait indefinitely.
            try:
                length = int(self.headers.get('Content-Length', '0'))
                if 0 < length <= MAX_BODY:
                    self.connection.settimeout(.5)
                    self.rfile.read(length)
            except (ValueError, OSError):
                pass
            self.close_connection = True
            return self.reply({"error": "허용되지 않은 요청입니다."}, 403)
        try:
            length = int(self.headers.get("Content-Length", "0"))
            limit = MAX_DRAFT_REQUEST if urlsplit(self.path).path == "/api/drafts" else MAX_BODY
            if not 0 < length <= limit:
                return self.reply({"error": "요청 크기가 너무 큽니다."}, 413)
            data = json.loads(self.rfile.read(length).decode("utf-8"))
            if not isinstance(data, dict):
                raise ValueError("올바른 요청 형식이 아닙니다.")
            app = self.server.app
            route = urlsplit(self.path).path
            # The recovery screen must be able to acknowledge that it loaded
            # even after shutdown has closed admission for normal mutations.
            if route == '/api/ui-health':
                return self.dispatch_post(route, data)
            if route == '/api/recover-input':
                if data != {}:
                    raise ValueError('화면 복구 요청을 확인해 주세요.')
                return self.reply(app.recover_input())
            if route == '/api/watch-input':
                if data != {} or app.demo or not app._desktop_window or app._auto_input_attempted:
                    return self.reply({'watching': False})
                return self.reply({'watching': app._desktop_window.watch_input()})
            if route == '/api/claude-shell':
                # Only saving a verified preference is an upgrade mutation.
                # Shutdown also stops a separately opted-in disposable reply check.
                return self.dispatch_post(route, data)
            if route == '/api/upgrade':
                result = app.upgrade.action(data)
                if result.get('closed') is True:
                    try:
                        return self.reply(result)
                    finally:
                        threading.Thread(target=self.server.shutdown, daemon=True).start()
                status = 503 if result.get('state') == 'failed' else 409 if not result.get('ok') else 200
                return self.reply(result, status)
            if route == "/api/quit":
                if set(data) - {'confirmed', 'confirmationId'}:
                    raise ValueError('종료 요청의 항목을 확인해 주세요.')
                if 'confirmationId' in data:
                    result = app.resolve_quit_confirmation(data['confirmationId'], data.get('confirmed'))
                else:
                    result = app.request_quit(confirmed=data.get('confirmed', False))
                if result.get('closed') is not True:
                    status = 409 if result.get('confirmationRequired') else 200 if result.get('cancelled') else 503
                    return self.reply(result, status)
                try:
                    return self.reply(result)
                finally:
                    # Deliver completion only after cleanup, then stop accepting HTTP.
                    threading.Thread(target=self.server.shutdown, daemon=True).start()
            read_only = route in {'/api/ui-health', '/api/completions', '/api/browse-paths', '/api/attention/bind',
                                  '/api/attachments/prepare', '/api/drafts', '/api/session/result-read', '/api/session/background-read',
                                  '/api/session/context-notice', '/api/message-search', '/api/bookmarks', '/api/bookmark/preview'}
            read_only = read_only or route == '/api/notifications' and data.get('action') in {'view', 'read', 'open'}
            read_only = read_only or route == '/api/session/import-status'
            read_only = read_only or route == '/api/table-reference' and data.get('action') in {'review', 'check'}
            read_only = read_only or route == '/api/llm-usage' and not (set(data) - {'refresh', 'team'})
            with app.operation(upgrade_change=not read_only):
                return self.dispatch_post(route, data)
        except (ValueError, OSError, KeyError, TypeError, subprocess.SubprocessError) as exc:
            payload = {"error": str(exc)}
            if isinstance(exc, ExternalResultAccessRequired):
                payload.update(code=exc.code, resultFile=exc.result_file)
                return self.reply(payload, 403)
            if isinstance(exc, StaleTableReference):
                payload.update(code=exc.code, referenceId=exc.reference_id, canReview=exc.can_review)
                return self.reply(payload, 409)
            if isinstance(exc, ExtensionError):
                payload.update(code=exc.code, verificationRequired=exc.verification_required)
                return self.reply(payload, exc.status)
            if getattr(exc, 'code', None):
                payload['code'] = exc.code
            if isinstance(exc, BridgeError) and getattr(exc, 'diagnostic', None):
                payload['diagnostic'] = exc.diagnostic
            if getattr(exc, 'next_action', None):
                payload['nextAction'] = exc.next_action
            if getattr(exc, 'replacement', None):
                payload['replacement'] = exc.replacement
            if getattr(exc, 'code', None) in {'stop_in_progress', 'stop_cleanup_unverified'}:
                with app.lock:
                    item = app.sessions.get(data.get('id'))
                    if item is not None:
                        bridge = item.get('bridge')
                        payload.update(stopState=app.stop_state(item),
                            connectionStopped=bridge is None or getattr(bridge, 'cleanup_complete', False) is True,
                            cleanupRetryable=getattr(bridge, 'cleanup_retryable', False) is True)
            if isinstance(exc, ControlRestoreRequired) and exc.connection is not None:
                payload['connection'] = exc.connection
            if getattr(exc, 'code', None) == 'quit_confirmation_expired':
                payload.update(app.shutdown_status())
                return self.reply(payload, 409)
            return self.reply(payload, 409 if isinstance(exc, (AppClosing, GroupRevisionConflict)) else 400)

    def upload_attachment(self):
        self.close_connection = True
        source = None
        if (not self.valid_request() or self.headers.get('Content-Type', '').split(';')[0] != 'application/octet-stream'
                or self.headers.get('Transfer-Encoding')):
            # A small unread body can reset the JSON rejection on Windows.
            # Discard only a bounded declared body; no authentication or file
            # operation is performed, and oversized bodies are never drained.
            try:
                length = int(self.headers.get('Content-Length', '0'))
                if not self.headers.get('Transfer-Encoding') and 0 < length <= MAX_BODY:
                    self.connection.settimeout(.5)
                    self.rfile.read(length)
            except (ValueError, OSError):
                pass
            return self.reply({'error': '허용되지 않은 파일 전송입니다.'}, 403)
        try:
            size = int(self.headers.get('Content-Length', '-1'))
            if not 0 <= size <= MAX_UPLOAD:
                return self.reply({'error': '끌어서 첨부하는 파일은 50 MB까지 지원합니다. 큰 파일은 경로로 추가해 주세요.'}, 413)
            source = UploadReader(self.rfile, size)
            self.connection.settimeout(30)
            query = parse_qs(urlsplit(self.path).query)
            sid = query.get('id', [''])[0]
            name = unquote(self.headers.get('X-File-Name', ''), errors='strict')
            app = self.server.app
            with app.operation(upgrade_change=True):
                with app.chat_io(sid) as item:
                    if item.get('kind') == 'chat':
                        app.chat_runtime_options(item)
                        validate_chat_file(name, size)
                    return self.reply(app.attachment_store.save(sid, name, source, size))
        except (ValueError, OSError, KeyError, TypeError) as exc:
            # Authenticated, size-bounded callers can lose the JSON error on
            # Windows when the socket closes with unread upload bytes. Preflight
            # avoids the normal case; drain a race/old-client rejection in chunks
            # with a total deadline. Never drain unauthenticated/oversized bodies.
            if source is not None:
                deadline = time.monotonic() + 2
                try:
                    while source.remaining and time.monotonic() < deadline:
                        self.connection.settimeout(max(.01, deadline - time.monotonic()))
                        if not source.read(min(1024 * 1024, source.remaining)):
                            break
                except OSError:
                    pass
            return self.reply({'error': str(exc)}, 409 if isinstance(exc, AppClosing) else 400)

    def dispatch_post(self, route, data):
        app = self.server.app
        sid = data.get("id")
        if route == '/api/session/side-question':
            from .side_question import dispatch
            return self.reply(dispatch(app, data, workspace_folder))
        if route in ('/api/message-search', '/api/bookmarks'):
            page = app.message_library.page(app, data, saved=route == '/api/bookmarks',
                                            disconnected=self._wait_for_event_disconnect)
            if page is not None:
                return self.reply(page)
            return
        if route == '/api/bookmark/prepare-files':
            from .bookmark_references import prepare_files
            return self.reply(prepare_files(app, data))
        if route == '/api/bookmark/preview':
            from .bookmark_references import preview
            return self.reply(preview(app, data))
        if route == '/api/bookmark':
            return self.reply(app.message_library.change(app, data))
        if route == '/api/project-preview/open':
            if set(data) != {'id', 'path'}:
                raise ValueError('웹으로 볼 파일을 다시 선택해 주세요.')
            return self.reply(app.open_project_preview(sid, data['path'], self.server.origin))
        if route == '/api/project-preview/close':
            if set(data) != {'id', 'previewId'}:
                raise ValueError('닫을 미리보기를 확인해 주세요.')
            return self.reply(app.close_project_preview(sid, data['previewId']))
        if route == '/api/results/confirm':
            if set(data) != {'id', 'runId', 'candidateId', 'action'}:
                raise ValueError('확인할 변경 파일을 다시 선택해 주세요.')
            return self.reply(app.confirm_result(sid, data['runId'], data['candidateId'], data['action']))
        if route == "/api/llm-usage":
            if set(data) == {'configure'}:
                return self.reply(app.llm_usage.configure_test(data['configure']))
            if set(data) - {"refresh", "team"} or ("refresh" in data and type(data["refresh"]) is not bool):
                raise ValueError("사용량 조회 조건을 확인해 주세요.")
            return self.reply(app.llm_usage.snapshot(refresh=data.get("refresh", False), team=data.get("team")))
        extension_import = re.fullmatch(r'/api/extensions/import/(prepare|confirm|cancel|pending)', route)
        if extension_import:
            return self.reply(app.extensions.import_package(extension_import.group(1), data, app.pick))
        extension_route = re.fullmatch(r'/api/extensions/([a-z0-9.-]+)/(view|action|directory|file|workspaces|workspace|install-request)', route)
        if extension_route:
            extension_id, operation = extension_route.groups()
            if operation == 'install-request':
                return self.reply(app.extension_tasks.request(extension_id, data))
            if operation == 'view':
                if data:
                    raise ValueError('확장 화면 요청의 항목을 확인해 주세요.')
                return self.reply(app.extensions.view(extension_id))
            if operation == 'directory':
                if data:
                    raise ValueError('설치 폴더는 폴더 선택 창에서 선택해 주세요.')
                return self.reply(app.extensions.pick_directory(extension_id, app.pick))
            if operation == 'file':
                if data:
                    raise ValueError('등록 파일은 파일 선택 창에서 선택해 주세요.')
                return self.reply(app.extensions.pick_file(extension_id, app.pick))
            if operation == 'workspaces':
                if data:
                    raise ValueError('업무 목록 요청의 항목을 확인해 주세요.')
                return self.reply(app.extensions.list_workspaces(extension_id, app.extension_workspaces()))
            if operation == 'workspace':
                if set(data) != {'sessionId'} or not isinstance(data['sessionId'], str) or not data['sessionId']:
                    raise ValueError('설치할 업무를 목록에서 선택해 주세요.')
                return self.reply(app.extensions.select_workspace(extension_id, app.extension_workspaces(data['sessionId'])))
            if set(data) - {'action', 'payload', 'sessionId', 'directoryToken', 'fileToken'} or 'action' not in data:
                raise ValueError('확장 실행 요청의 항목을 확인해 주세요.')
            workspace = None
            session_id = data.get('sessionId')
            if session_id is not None:
                if not isinstance(session_id, str):
                    raise ValueError('확장에 연결할 업무를 확인해 주세요.')
                with app.lock:
                    item = app.sessions.get(session_id)
                    if item is None or app.session_visibility.contains(session_id):
                        raise ValueError('확장에 연결할 업무를 찾을 수 없습니다.')
                    if item.get('kind', 'work') == 'work':
                        app._validate_remembered_trust(item)
                        if item.get('trusted'):
                            workspace = str(item['workspace'])
            context = {'workspace': workspace}
            if 'directoryToken' in data:
                context.update(app.extensions.directory_context(extension_id, data['directoryToken'], app.extension_workspaces))
            if 'fileToken' in data:
                context.update(app.extensions.file_context(extension_id, data['fileToken'], data['action']))
            return self.reply(app.extensions.action(extension_id, data['action'], data.get('payload', {}), context=context))
        if route == '/api/session-groups':
            return self.reply(app.change_session_groups(data))
        if route == '/api/drafts':
            return self.reply(app.save_draft(data))
        if route == '/api/attachments/cleanup':
            if data:
                raise ValueError('첨부 정리 요청을 확인해 주세요.')
            with app.lock:
                return self.reply(app.attachment_store.cleanup(app.attachment_references()))
        if route == '/api/sessions/delete':
            if set(data) != {'id', 'confirmed'}:
                raise ValueError('완전히 삭제할 업무를 확인해 주세요.')
            return self.reply(app.delete_archived_session(sid, data['confirmed']))
        if route == '/api/sessions/restore':
            if set(data) != {'id'}:
                raise ValueError('복원할 업무를 확인해 주세요.')
            return self.reply(app.restore_session(sid))
        if route == '/api/attachments/prepare':
            if set(data) != {'id', 'name', 'size'}:
                raise ValueError('첨부할 파일의 이름과 크기를 확인해 주세요.')
            with app.lock:
                item = app.get(sid)
                if item.get('kind') == 'chat':
                    validate_chat_file(data['name'], data['size'])
            return self.reply(app.attachment_store.prepare(data['name'], data['size']))
        if route == '/api/appearance':
            if set(data) != {'theme'}:
                raise ValueError('화면 모드를 다시 선택해 주세요.')
            return self.reply(app.configure_appearance(data['theme']))
        if route == '/api/layout':
            return self.reply(app.layout_preferences.configure(data))
        if route == '/api/input-compatibility':
            return self.reply(app.configure_input_compatibility(data))
        if route == '/api/launcher/prepare':
            if data:
                raise ValueError('실행기 준비 요청을 확인해 주세요.')
            return self.reply(app.app_updates.prepare_launcher())
        if route == '/api/execution-mode':
            raise ValueError('실행 권한은 Windows에서 선택합니다. 앱을 완전히 종료한 뒤 EXE를 일반 실행하거나 관리자 권한으로 실행해 주세요.')
        if route == '/api/app-update':
            action = data.get('action')
            if action == 'check' and set(data) == {'action'}:
                return self.reply(app.app_updates.check(manual=True))
            if action == 'startup' and set(data) == {'action'}:
                return self.reply(app.app_updates.check(startup=True))
            if action == 'configure' and set(data) == {'action', 'autoCheck'}:
                return self.reply(app.app_updates.configure(data['autoCheck']))
            if action == 'install' and set(data) == {'action', 'version'}:
                app.registration.prepare_update(data['version'])
                return self.reply(app.app_updates.install(data['version']))
            raise ValueError('업데이트 요청을 확인해 주세요.')
        if route == '/api/app-registration':
            if set(data) != {'employeeId'}:
                raise ValueError('등록할 사번만 입력해 주세요.')
            return self.reply(app.registration.save_employee(data['employeeId']))
        if route == '/api/app-update-history':
            if set(data) != {'action', 'force'} or data['action'] != 'check' or type(data['force']) is not bool:
                raise ValueError('업데이트 기록 요청을 확인해 주세요.')
            return self.reply(app.release_history.check(force=data['force']))
        if route == '/api/ui-health':
            return self.reply({'ok': True, 'recorded': app.ui_health.frontend(data)})
        if route == '/api/browse-paths':
            from .path_browser import browse_paths, validate_folder_selection
            if data.get('action') == 'select':
                if data.get('kind') not in {'files', 'folder'}:
                    raise ValueError('선택할 파일 또는 폴더 종류를 확인해 주세요.')
                paths = (app.validate_attachments(data.get('paths')) if data['kind'] == 'files'
                         else validate_folder_selection(data.get('paths')))
                return self.reply({'paths': paths})
            if data.get('action') is not None:
                raise ValueError('파일 선택 동작을 확인해 주세요.')
            return self.reply(browse_paths(data))
        if route == '/api/session/branch':
            return self.reply(app.fork_session(sid))
        if route == '/api/session/answer-branch-preview':
            if set(data) != {'id', 'entryId'}:
                raise ValueError('가져올 답변을 선택해 주세요.')
            return self.reply(app.answer_branch(sid, data['entryId'], preview=True))
        if route == '/api/session/answer-branch':
            if set(data) != {'id', 'entryId', 'confirmationToken'}:
                raise ValueError('가져올 대화를 확인한 뒤 새 업무를 시작해 주세요.')
            return self.reply(app.answer_branch(sid, data['entryId'], confirmation_token=data['confirmationToken']))
        if route == '/api/session/continue':
            if set(data) != {'id'}:
                raise ValueError('이어갈 업무를 선택해 주세요.')
            return self.reply(app.continue_work(sid))
        if route == "/api/create":
            return self.reply(app.create(data.get("workspace", ""), data.get("trusted"), managed=data.get('managed', False), title=data.get('title'), managed_root=data.get('managedRoot'), kind=data.get('kind', 'work')))
        if route == '/api/session/delete':
            if set(data) != {'id', 'confirmed'}:
                raise ValueError('삭제할 대화를 확인해 주세요.')
            return self.reply(app.delete_chat(sid, data['confirmed']))
        if route == '/api/session/update':
            return self.reply(app.update_session(sid, data))
        if route == '/api/session/workspace-recovery-check':
            if set(data) - {'id', 'expectedWorkspace', 'action', 'workspace'} or not {'id', 'expectedWorkspace', 'action'} <= set(data):
                raise ValueError('업무 폴더 복구 요청의 항목을 확인해 주세요.')
            return self.reply(app.check_workspace_recovery(sid, data['expectedWorkspace'], data['action'], data.get('workspace')))
        if route == '/api/session/recovery-handoff-preview':
            if ('id' not in data or set(data) - {'id', 'requestId', 'refresh'}
                    or 'requestId' in data and data['requestId'] is None):
                raise ValueError('인계할 업무를 다시 선택해 주세요.')
            return self.reply(app.preview_recovery_handoff(sid, refresh=data.get('refresh', False),
                                                          request_id=data.get('requestId')))
        if route == '/api/session/recovery-handoff-cancel':
            if set(data) != {'id', 'requestId'}:
                raise ValueError('취소할 인계문을 다시 확인해 주세요.')
            return self.reply(app.cancel_recovery_handoff(sid, data['requestId']))
        if route == '/api/session/recovery-handoff':
            if set(data) != {'id', 'confirmationToken'}:
                raise ValueError('인계 내용을 확인한 뒤 새 대화를 시작해 주세요.')
            return self.reply(app.commit_recovery_handoff(sid, data['confirmationToken']))
        if route == '/api/session/workspace-recover':
            if set(data) - {'id', 'expectedWorkspace', 'action', 'workspace', 'confirmationToken', 'trusted'} or not {'id', 'expectedWorkspace', 'action'} <= set(data):
                raise ValueError('업무 폴더 복구 요청의 항목을 확인해 주세요.')
            return self.reply(app.recover_workspace(sid, data['expectedWorkspace'], data['action'], data.get('workspace'), data.get('confirmationToken'), trusted=data.get('trusted', False)))
        if route == '/api/session/context-notice':
            if set(data) == {'id'}:
                return self.reply(app.claim_context_notice(sid))
            run_id = data.get('runId')
            if (set(data) != {'id', 'critical', 'runId'} or type(data['critical']) is not bool
                    or run_id is not None and (not isinstance(run_id, str) or not 0 < len(run_id) <= 64)):
                raise ValueError('컨텍스트 안내를 표시할 업무를 확인해 주세요.')
            return self.reply(app.claim_context_notice(sid, critical=data['critical'], run_id=run_id))
        if route == '/api/session/result-read':
            if set(data) != {'id', 'revision'}:
                raise ValueError('확인한 결과 요청의 항목을 확인해 주세요.')
            return self.reply(app.read_result(sid, data['revision']))
        if route == '/api/session/background-read':
            if set(data) != {'id', 'receiptIds'}:
                raise ValueError('확인한 백그라운드 결과 요청의 항목을 확인해 주세요.')
            return self.reply(app.read_background_results(sid, data['receiptIds']))
        if route == '/api/session/background-stop':
            if set(data) != {'id', 'connectionGeneration', 'taskId', 'stopToken'}:
                raise ValueError('중지할 작업 정보를 다시 확인해 주세요.')
            return self.reply(app.stop_background_task(sid, data['connectionGeneration'], data['taskId'], data['stopToken']))
        if route == '/api/session/hide':
            return self.reply(app.hide_session(sid, data.get('confirmed')))
        if route == '/api/session/reorder':
            return self.reply(app.reorder_session(sid, data.get('targetId'), data.get('position')))
        if route == '/api/reconnect':
            return self.reply(app.reconnect(sid))
        if route == '/api/restart-connection':
            if set(data) - {'id', 'stopRunning', 'replacementToken'}:
                raise ValueError('재시작 요청 형식을 확인해 주세요.')
            return self.reply(app.restart_connection(sid, stop_running=data.get('stopRunning', False), _offer_replacement=True, _replacement_token=data.get('replacementToken')))
        if route == '/api/connect':
            if type(data.get('catalog', False)) is not bool:
                raise ValueError('목록 연결 요청을 확인해 주세요.')
            return self.reply(app.connect(sid, _catalog=data.get('catalog', False),
                _offer_replacement=data.get('automatic') is not True, _replacement_token=data.get('replacementToken')))
        if route == '/api/control-restore':
            return self.reply(app.accept_current_control(sid, data.get('control'), data.get('action')))
        if route == '/api/window/hide':
            return self.reply(app.hide_window())
        if route == '/api/window/open':
            if not app._open_window_callback:
                raise ValueError('앱 창 연결을 준비하지 못했습니다.')
            return self.reply(app._open_window_callback())
        if route == '/api/table-reference':
            if 'action' in data:
                return self.reply(app.review_table_reference(sid, data))
            return self.reply(app.table_reference(sid, data.get('path'), data.get('version'), **app.table_coordinates(data)))
        if route == '/api/dispatch':
            app.require_work(sid)
            return self.reply(app.dispatch.action(sid, data))
        if route == '/api/claude-sessions/import':
            return self.reply(app.import_session(data.get('sessionId')))
        if route == '/api/session/import-status':
            if set(data) != {'id'}:
                raise ValueError('대화 내용 확인 요청을 확인해 주세요.')
            return self.reply(app.import_session_updates(sid, probe=True))
        if route == '/api/session/import-updates':
            if set(data) != {'id'}:
                raise ValueError('대화 내용 불러오기 요청을 확인해 주세요.')
            return self.reply(app.import_session_updates(sid))
        if route == '/api/notifications':
            action = data.get('action')
            if action == 'configure':
                app.desktop.configure(data.get('preferences', {}))
            elif action == 'read':
                if 'notificationIds' in data:
                    if 'notificationId' in data:
                        raise ValueError('읽음 처리할 알림 목록을 확인해 주세요.')
                    app.desktop.mark_read_many(data['notificationIds'])
                else:
                    app.desktop.mark_read(data.get('notificationId'))
            elif action == 'open':
                app.desktop.open(data.get('notificationId'))
            elif action == 'view':
                with app.lock:
                    if sid:
                        app.get(sid)
                    app._viewed_session = sid if data.get('visible') is True else None
                    app._viewed_until = time.monotonic() + 6
            else:
                raise ValueError('알림 동작을 확인해 주세요.')
            return self.reply({'ok': True, 'desktop': app.desktop.snapshot(archived=app.session_visibility.hidden)})
        if route == '/api/attention/bind':
            # Never accept a client-provided HWND, PID, title, or auth token as
            # native window identity. bind() examines the current OS window.
            return self.reply({'ok': True, 'native': app.notifier.bind()})
        if route == '/api/completions':
            if sid:
                app.require_work(sid)
            from .completions import complete
            if not sid:
                if data.get('kind') not in {'slash', 'command'}:
                    raise ValueError('파일을 찾을 업무 폴더를 먼저 선택해 주세요.')
                item = {}
                discovery = app.completion_discovery
            else:
                with app.lock:
                    item = dict(app.get(sid))
                    _, discovery, _ = app._session_metadata(item)
                    item['connection'] = dict(item.get('connection') or {})
                    item['attachments'] = list(item.get('attachments', []))
                item['workspace'] = str(workspace_folder(item))
            result = complete(item, data, safe_suffixes=REFERENCE_FILE_TYPES,
                              discovery=None if app.demo else discovery)
            if data.get('kind') in {'slash', 'command'}:
                result = workspace_commands(result, data.get('query', ''))
            return self.reply(result)
        if route == '/api/customizations':
            app.require_work(sid)
            if set(data) - {'id', 'scope', 'kind', 'name', 'value', 'revision'}:
                raise ValueError('설정 변경 요청을 확인해 주세요.')
            with app.lock:
                app._require_running()
                item = dict(app.get(sid))
                if app.demo or not app.command or not item.get('trusted'):
                    raise ValueError('확인한 업무 폴더에서 설정을 변경해 주세요.')
                _, _, settings = app._session_metadata(item)
            result = settings.change(str(workspace_folder(item)), data)
            # Common settings can affect every cached project.
            app.invalidate_completion_settings()
            return self.reply(result)
        if route == '/api/model':
            if 'model' not in data:
                raise ValueError('사용할 모델 또는 기본 모델 복원을 선택해 주세요.')
            return self.reply(app.set_model(sid, data['model']))
        if route == '/api/claude-shell/test-connection':
            if set(data) != {'id'} or not isinstance(sid, str) or not sid:
                raise ValueError('확인할 업무를 선택해 주세요.')
            return self.reply(app.check_work_connection(sid))
        if route == '/api/claude-shell':
            return self.reply(app.check_shell(data))
        if route == '/api/open-claude-settings':
            if set(data) != {'id'}:
                raise ValueError('현재 대화에서 Claude 설정 파일을 다시 열어 주세요.')
            return self.reply(app.open_claude_settings(sid))
        if route == '/api/effort':
            if 'effort' not in data:
                raise ValueError('추론 수준 또는 기존 설정 복원을 선택해 주세요.')
            return self.reply(app.set_effort(sid, data['effort']))
        if route == "/api/pick":
            return self.reply(app.pick(data.get("kind"), data.get('initialDirectory')))
        if route == '/api/trust':
            app.require_work(sid)
            if data.get('trusted') is not True:
                raise ValueError('작업 폴더 확인이 필요합니다.')
            app.trust_workspace(sid)
            return self.reply({'ok': True})
        if route == "/api/send":
            entry = app.send(sid, data.get("text"), data.get("attachments", []), data.get("trusted"),
                             _offer_replacement=True, _replacement_token=data.get("replacementToken"))
            return self.reply({"ok": True, "entryId": entry})
        elif route == "/api/respond":
            app.respond(sid, data.get("requestId"), data.get("allow"), data.get("answers"), data.get('permissionChoiceId'))
        elif route == '/api/permission-mode':
            if 'mode' not in data:
                raise ValueError('승인 모드 또는 기존 설정 복원을 선택해 주세요.')
            return self.reply(app.set_permission_mode(sid, data['mode'], bypass_confirmed=data.get('bypassConfirmed') is True))
        elif route == '/api/choice':
            return self.reply(app.answer_choice(sid, data.get('choiceId'), option_id=data.get('optionId'), text=data.get('text')))
        elif route == "/api/stop":
            if set(data) - {'id', 'disconnect'}:
                raise ValueError('중지 요청의 항목을 확인해 주세요.')
            return self.reply(app.stop(sid, disconnect=data.get('disconnect', False)))
        elif route == '/api/open-workspace-folder':
            if set(data) != {'id'} or app.demo:
                raise ValueError('실사용 모드에서 열 업무 폴더를 선택해 주세요.')
            from .external_apps import open_folder
            return self.reply(open_folder(workspace_folder(app.require_work(sid))))
        elif route == '/api/result-file-access':
            if set(data) != {'id', 'token'}:
                raise ValueError('열 파일의 확인 요청을 다시 진행해 주세요.')
            return self.reply(app.authorize_result_file(sid, data.get('token')))
        elif route == "/api/open":
            action = data.get('action', 'open')
            if action == 'reveal':
                return self.reply(app.reveal_file(sid, data.get('path', '')))
            path = app.allowed_file(sid, data.get("path", ""))
            from .external_apps import open_document
            result = open_document(path, action)
            if app.get(sid).get('observation'):
                app.get(sid)['observation']['fileOpened'] = True
            return self.reply(result)
        elif route == "/api/native":
            item = app.require_work(sid)
            app._check_import_context(item)
            if item.get("bridge") and getattr(item['bridge'], 'cleanup_complete', False) is not True:
                raise ValueError("같은 대화의 동시 실행을 막기 위해 먼저 연결을 중지해 주세요.")
            if not item.get("trusted") or not app.command or os.name != "nt" or app.demo:
                raise ValueError("원본 CLI는 폴더 동의 후 Windows 실사용 모드에서 열 수 있습니다.")
            args = app.command[:]
            resume_options = app._resume_options(item)
            if resume_options.get('resume'):
                args.append('--resume=' + str(uuid.UUID(resume_options['resume'])))
            if resume_options.get('answer_fork'):
                # The terminal entry point is interactive. The selected-message
                # constraint is only verified for the print/stream-json bridge.
                raise ValueError('AX에서 분기한 업무에 첫 질문을 보낸 뒤 터미널로 열어 주세요.')
            if resume_options.get('fork_session'):
                args.extend(['--fork-session', '--session-id', resume_options['new_session_id']])
            subprocess.Popen(args, cwd=workspace_folder(item), creationflags=subprocess.CREATE_NEW_CONSOLE)
        else:
            return self.reply({"error": "없는 요청입니다."}, 404)
        return self.reply({"ok": True})


def _installed_launcher():
    """Classify an installer entry without treating portable copies as installs."""
    entry = os.environ.get('COMPANY_WORKSPACE_RELAUNCH_ICON', '')
    if not entry:
        return False
    try:
        from .update_install import _safe
        executable = _safe(Path(entry))
        if executable.suffix.lower() != '.exe' or not executable.is_file():
            return False
        marker = _safe(executable.with_name('AX-Workspace.install-id'))
        if not marker.is_file() or marker.stat().st_size > 128:
            return False
        with marker.open('rb') as stream:
            return stream.read(128).strip() == b'AX.Workspace.Desktop'
    except (OSError, ValueError):
        return False


def quit_from_native_tray(app, window, server, serving, *, confirm=None, notice=None,
                          prepare_timeout=10, cleanup_timeout=30):
    """Native consent, then the existing draft-safe authenticated quit path.

    The tray message thread stays free. No app/session lock is held while the
    user decides or while the page saves its draft. A missing/late page response
    revokes the challenge; it never becomes permission to force a process exit.
    """
    from .tray import confirm_native_exit, notify_native_exit_failure
    confirm = confirm or (lambda: confirm_native_exit(appearance=app.appearance.snapshot()['theme']))
    notice = notice or (lambda message: notify_native_exit_failure(message, appearance=app.appearance.snapshot()['theme']))
    if not app._native_quit_lock.acquire(blocking=False):
        return None
    try:
        if not serving.wait(35):
            return False
        if confirm() is not True:
            return None
        if app._desktop_window is not None and app._shutdown_state == 'running':
            identifier = app.begin_quit_confirmation(replace=True)
            with app.lock:
                attempt = app._quit_confirmation
            delivered = window.shutdown_after_confirmation(identifier)
            if not delivered or not attempt['resolved'].wait(prepare_timeout):
                # Consume/revoke under the same lock as resolve(). If the page
                # crossed the commit boundary first, follow its actual result.
                if app.discard_quit_confirmation(identifier):
                    notice('화면에서 초안 저장과 종료 요청을 확인하지 못했어요. 앱을 자동으로 종료하지 않았습니다. '
                           '작성 중인 내용을 확인한 뒤 다시 시도해 주세요.')
                    return False
            if attempt['confirmed'] is not True:
                notice('종료 전에 초안 저장을 확인하지 못했어요. 앱을 종료하지 않았습니다. '
                       '작성 중인 내용을 확인한 뒤 다시 시도해 주세요.')
                return False
            if not attempt['completed'].wait(cleanup_timeout):
                notice('종료 요청은 전달됐지만 작업 정리가 아직 끝나지 않았어요. '
                       '강제로 종료하지 않았습니다. 잠시 후 상태를 확인해 주세요.')
                return None
            result = attempt['result'] or {}
        else:
            result = app.request_quit(confirmed=True)
        if result.get('closed') is not True:
            notice('앱에서 시작한 작업의 종료를 확인하지 못했어요. '
                   '앱과 작업 상태를 확인한 뒤 완전 종료를 다시 선택해 주세요.')
            return False
        server.shutdown()
        return True
    finally:
        app._native_quit_lock.release()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--state", type=Path, default=Path(os.environ.get("LOCALAPPDATA", Path.home())) / "CompanyAgent/local-ui")
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument('--execution-mode', choices=['auto', 'normal', 'administrator'], default='auto')
    parser.add_argument("--demo", action="store_true", help="Synthetic UI rehearsal; does not start Claude or read source documents")
    args = parser.parse_args()
    from .startup import StartupError, verify_process
    try:
        execution_mode = verify_process(execution_mode=args.execution_mode)
    except StartupError as exc:
        # Preserve the verified startup code through pythonw and the launcher.
        # No app services exist yet; do not replace this with a generic WS-40.
        raise SystemExit(exc.code) from None
    if args.demo:
        args.state = args.state / "demo"
    app = LocalApp(args.state, demo=args.demo, execution_mode=execution_mode)
    app._upgrade_headless = args.no_browser
    server = Server(app, args.port)
    url = server.origin + "/#token=" + app.token
    runtime = args.state / "runtime.json"
    from .native_window import DesktopHost, DesktopError
    if args.demo and not args.no_browser:
        app.notifier = AttentionNotifier(enabled=True)
    serving = threading.Event()
    def quit_from_tray():
        return quit_from_native_tray(app, window, server, serving)
    window = DesktopHost(app.notifier, url, args.state, on_close=quit_from_tray,
                         on_event=app.ui_health.native, admin_api_bridge=app.execution_mode == 'administrator',
                         appearance=app.appearance.snapshot()['theme'],
                         host_input_processing=app.input_compatibility.startup_enabled)
    def recover_from_tray(automatic=False):
        try:
            result = app.recover_input(automatic=automatic)
            if not automatic and result.get('saved') is False:
                from .tray import notify_native_exit_failure
                notify_native_exit_failure('이번 화면을 복구했지만 다음 실행 설정은 저장하지 못했어요.')
            return True
        except (OSError, ValueError, RuntimeError):
            if not automatic:
                from .tray import notify_native_exit_failure
                notify_native_exit_failure('기존 창을 유지했어요. 입력이나 첨부를 마친 뒤 다시 시도해 주세요. 진행 중인 업무는 종료하지 않았어요.')
            return False
    if not args.demo:
        window.on_input_stalled = lambda: recover_from_tray(automatic=True)
    def reopen():
        app.app_updates.check(startup=True)
        result = window.open()
        app._desktop_window = window
        return result
    app._open_window_callback = reopen
    if not args.no_browser and not args.demo:
        from .tray import WorkspaceTray
        app.tray = WorkspaceTray(str(args.state.resolve()), reopen, quit_from_tray, ASSETS / 'app-icon.ico',
                                 on_recover=recover_from_tray)
        app.tray.start()
        window.background = app.tray.available is True
    try:
        if not args.no_browser:
            reopen()
        # Publish readiness only after the desktop host passed initialization.
        runtime.write_text(json.dumps({"url": url, "pid": os.getpid(), "port": server.server_port}), encoding="utf-8")
        from .update_install import confirm_running_update
        try:
            confirmed_update = confirm_running_update(app.state, WORKSPACE_VERSION, demo=args.demo)
        except (ValueError, OSError):
            app.update_warning = '업데이트 실행 위치를 저장하지 못했어요. 다음 실행 때 최신 버전 파일을 사용해 주세요.'
        else:
            # Failed collection must never interrupt startup or an update.
            try:
                app.registration_ready(updated=confirmed_update)
            except (ValueError, OSError):
                pass
        app.dispatch.start()
        app.app_updates.start()
        serving.set()
        server.serve_forever(poll_interval=.3)
    except DesktopError as exc:
        # Startup is ending; persist the final failure before the asynchronous
        # native diagnostic queue closes. DesktopError exposes safe fields only.
        app.ui_health.native({'type': 'error', 'code': exc.code, **exc.diagnostic})
        raise SystemExit(exc.code)
    except KeyboardInterrupt:
        pass
    finally:
        closed = app.close()
        window.close()
        if app.tray is not None:
            app.tray.stop()
        server.server_close()
        try:
            if closed and json.loads(runtime.read_text(encoding="utf-8")).get("pid") == os.getpid():
                runtime.unlink()
        except (OSError, ValueError):
            pass


if __name__ == "__main__":
    main()
