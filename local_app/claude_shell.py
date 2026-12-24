"""An optional, user-selected Windows shell for newly started Claude processes."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import threading
import time
import uuid

from .history import read, safe
from .owned_process import CancelledError, run_owned
from .windows_process import powershell_path

CHOICES = ('default', 'windows', 'pwsh')
WRAPPER = Path(__file__).with_name('Invoke-SelectedClaude.ps1')
REPLY_TIMEOUT = 45


def runtime_key(command, info):
    """Two shells can load different profiles for the very same npm entry."""
    from .bridge import runtime_context
    root = os.path.normcase(os.path.abspath(runtime_context(command)['configRoot']))
    identity = [command, root, info.get('version', '')]
    return hashlib.sha256(json.dumps(identity).encode()).hexdigest()


def _reply_failure(code, ambiguous=False, *, submitted=False):
    if ambiguous or code == 'authentication_failed':
        return 'failed', '요청이 거절됐어요. 모델 권한과 로그인을 확인해 주세요.'
    # Only a model error on the submitted test turn permits manual selection.
    # A failed initialize never establishes that the connection is usable.
    if code == 'model_permission':
        if submitted:
            return code, '연결됐지만 기본 모델을 사용할 권한이 없어요. 이 환경을 사용하려면 허용된 모델을 선택해 주세요.'
        return 'failed', '연결 준비 중 기본 모델 사용이 거절됐어요. 모델 설정과 권한을 확인해 주세요.'
    if code == 'model_not_found':
        if submitted:
            return code, '연결됐지만 기본 모델을 찾지 못했어요. 이 환경을 사용하려면 다른 모델을 선택해 주세요.'
        return 'failed', '연결 준비 중 기본 모델을 찾지 못했어요. 모델 설정을 확인해 주세요.'
    if code == 'cli_authentication':
        return 'failed', 'Claude Code 로그인을 확인해 주세요.'
    if code in ('chat_runtime_unavailable', 'chat_tools_disabled'):
        return 'unsupported', '도구를 차단한 상태에서 응답을 확인할 수 없어요.'
    return 'failed', 'Claude의 연결 준비를 확인하지 못했어요.'


def _test_reply(probe, done, outcome, cancel):
    from .bridge import BridgeError
    try:
        probe.prepare()
    except BridgeError as exc:
        return _reply_failure(exc.code, getattr(exc, 'diagnostic', {}).get('authAmbiguous'))
    except (ValueError, OSError, subprocess.SubprocessError):
        return _reply_failure(None)
    if cancel.is_set():
        raise CancelledError()
    if done.is_set() or not probe._initialized:
        return _reply_failure(outcome.get('code'), outcome.get('ambiguous'))
    probe.send('Reply only with AX_OK_TEST')
    deadline = time.monotonic() + REPLY_TIMEOUT
    while not done.wait(.1):
        if cancel.is_set():
            raise CancelledError()
        if time.monotonic() >= deadline or probe.closed:
            return 'uncertain', '응답이 끝났는지 알 수 없어 추가 요청을 멈췄어요.'
    # Do not pass through CLI text, provider errors, credentials or usage payloads.
    result = probe.last_result or {}
    if outcome.get('kind') != 'result':
        if outcome.get('code') in ('model_permission', 'model_not_found', 'authentication_failed',
                                    'cli_authentication', 'chat_runtime_unavailable', 'chat_tools_disabled'):
            return _reply_failure(outcome['code'], outcome.get('ambiguous'), submitted=probe._turn_submitted is True)
        if result.get('is_error') is True:
            return 'failed', '연결됐지만 시험 요청에 실패했어요.'
    elif (probe._turn_submitted is True and result.get('subtype') == 'success'
          and result.get('is_error') is False and not result.get('isReplay')
          and not result.get('error') and not result.get('errors') and not result.get('parent_tool_use_id')
          and probe.session_id and result.get('session_id') == probe.session_id
          and result.get('user_message_uuid') in (None, probe._turn_message_uuid)
          and type(result.get('num_turns')) is int and result['num_turns'] == 1
          and isinstance(result.get('result'), str) and result['result'].strip() == 'AX_OK_TEST'):
        if outcome.get('fallback'):
            return 'verified', '대체 모델이 응답했어요. 기본 모델 사용 여부는 따로 확인해 주세요.'
        return 'verified', '연결과 기본 모델 응답을 확인했어요.'
    return 'uncertain', '시험 응답을 확인하지 못해 추가 요청을 멈췄어요.'


def check_model_response(app, command, info, skip):
    """Only for explicit auto-discovery. No task, restoration, tool use or auto-apply."""
    from .bridge import CHAT_RUNTIME_PROFILE, ClaudeSession, chat_runtime_capability, restricted_cli_options
    key = runtime_key(command, info)

    def report(state, message):
        return dict(state=state, key=key, message=message)

    if key in skip:
        return report('skipped', '이미 확인한 실행 환경이라 시험 요청을 생략했어요.')
    if not (chat_runtime_capability(info)['available'] and
            restricted_cli_options(info.get('help', ''), ('--no-session-persistence', '--system-prompt'))):
        return report('unsupported', '실행만 확인했어요. 이 버전에서는 임시 응답 검사를 지원하지 않아요.')
    cancel = app.customizations.cancel
    done = threading.Event()
    outcome = {}

    def observe(kind, data):
        if done.is_set():
            return
        if kind == 'notice' and data.get('code') == 'model_fallback':
            outcome['fallback'] = True
        elif kind in ('result', 'error') or kind == 'notice' and data.get('code') == 'chat_tools_disabled':
            outcome.update(kind=kind, code=data.get('code'), ambiguous=bool((data.get('diagnostic') or {}).get('authAmbiguous')))
            done.set()

    try:
        with tempfile.TemporaryDirectory(prefix='ax-reply-') as folder:
            with app.lock:
                app._require_running()
                if app._shell_response_probe is not None or not app.connection_capacity_available({}):
                    return report('uncertain', '점검용 연결을 열 수 없어요. 다른 연결이 끝난 뒤 다시 시도해 주세요.')
                probe = ClaudeSession(command, info, Path(folder), observe, runtime_profile=CHAT_RUNTIME_PROFILE,
                                      response_probe=True)
                app._shell_response_probe = probe
            try:
                result = _test_reply(probe, done, outcome, cancel)
            finally:
                stopped = probe.close() is True and probe.cleanup_complete
                if stopped:
                    with app.lock:
                        app._shell_response_probe = None
            if not stopped:
                return report('uncertain', '점검용 연결의 종료를 확인하지 못해 추가 요청을 멈췄어요.')
            return report(*result)
    except CancelledError:
        raise
    except (ValueError, OSError, subprocess.SubprocessError):
        return report('uncertain', '응답 검사를 마치지 못해 추가 요청을 멈췄어요.')


def installed_shell(choice):
    if os.name != 'nt' or choice not in ('windows', 'pwsh'):
        return None
    if choice == 'windows':
        try:
            return powershell_path()
        except OSError:
            return None
    # If AX itself was started from an explicitly verified PowerShell host,
    # retain that user's working portable/MSIX installation.
    current = Path(os.environ.get('COMPANY_WORKSPACE_SHELL', ''))
    if current.is_absolute() and current.name.lower() == 'pwsh.exe' and current.is_file():
        return str(current)
    # Do not resolve pwsh.exe relative to a task folder or an editable PATH.
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r'SOFTWARE\Microsoft\Windows\CurrentVersion',
                            0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as key:
            base, kind = winreg.QueryValueEx(key, 'ProgramFilesDir')
        if kind != winreg.REG_SZ or not Path(base).is_absolute():
            return None
        path = Path(base) / 'PowerShell/7/pwsh.exe'
        return str(path) if path.is_file() else None
    except OSError:
        return None


class ShellPreference:
    def __init__(self, state):
        self.path = state / 'claude-shell.json'
        self.choice = 'default'
        self.config_dir = self.executable = ''
        self.configured = False
        try:
            value = read(self.path, 512 * 1024)
            if isinstance(value, str):
                value = {'choice': value}  # Preferences saved before optional paths.
            if isinstance(value, dict) and value.get('choice') in CHOICES:
                self.config_dir, self.executable = _paths(value.get('configDir', ''), value.get('executable', ''))
                self.choice = value['choice']
                self.configured = True
        except (OSError, ValueError):
            pass

    def save(self, choice, *, config_dir='', executable=''):
        if choice not in CHOICES:
            raise ValueError('Claude를 실행할 셸을 목록에서 선택해 주세요.')
        config_dir, executable = _paths(config_dir, executable)
        if (choice, config_dir, executable) != (self.choice, self.config_dir, self.executable):
            path = safe(self.path)
            temporary = safe(path.with_name('.claude-shell-' + uuid.uuid4().hex + '.tmp'))
            try:
                value = {'choice': choice, 'configDir': config_dir, 'executable': executable} if config_dir or executable else choice
                with temporary.open('x', encoding='utf-8') as output:
                    json.dump(value, output, ensure_ascii=False)
                os.replace(safe(temporary), safe(path))
            finally:
                temporary.unlink(missing_ok=True)
            self.choice, self.config_dir, self.executable = choice, config_dir, executable
            self.configured = True


def _absolute_path(value):
    return (isinstance(value, str) and 0 < len(value) <= 32767
            and all(ord(char) >= 32 and char != '"' for char in value) and Path(value).is_absolute())


def _path_text(value, label):
    if not isinstance(value, str):
        raise ValueError(f'{label}의 전체 경로를 입력해 주세요.')
    value = value.strip()
    if not value:
        return ''
    if value.startswith('"') and value.endswith('"'):
        value = value[1:-1]  # Windows Explorer's “Copy as path”.
    path = Path(value)
    if (not _absolute_path(value) or '..' in path.parts
            or value.replace('/', '\\').startswith(('\\\\?\\', '\\\\.\\'))
            or any(':' in part or '?' in part or '*' in part for part in path.parts[1:])):
        raise ValueError(f'{label}의 전체 경로를 입력해 주세요.')
    return str(path)


def _paths(config_dir, executable):
    root = _path_text(config_dir, 'Claude 설정 폴더')
    entry = _path_text(executable, 'Claude 실행 파일')
    if entry and Path(entry).suffix.lower() not in {'.exe', '.cmd', '.bat', '.ps1'}:
        raise ValueError('Claude를 실행하는 .exe, .cmd, .bat 또는 .ps1 파일을 선택해 주세요.')
    return root, entry


def checked_paths(config_dir, executable):
    """Check only the locations the user supplied; never open credentials or walk a folder."""
    root, entry = _paths(config_dir, executable)
    if root and not Path(root).is_dir():
        raise ValueError('Claude 설정 폴더를 찾지 못했어요. settings.json이 들어 있는 폴더의 위치를 확인해 주세요.')
    if entry and not Path(entry).is_file():
        raise ValueError('Claude 실행 파일을 찾지 못했어요. 터미널에서 확인한 파일의 위치를 확인해 주세요.')
    return root, entry


def selected_command(choice, *, config_dir='', executable='', cancel_event=None):
    from .bridge import HIDDEN, LaunchDiagnosticError, bind_config_dir, launch_marker_error, resolve_cli
    # The bounded child checks the settings folder after restoring its profile.
    # The settings form already verifies file types before requesting a probe.
    config_dir, executable = _paths(config_dir, executable)
    if choice == 'default':
        command = resolve_cli(executable or None)
        profiles = '-LoadProfiles' in command
        entry = command[8] if '-Entry' in command else command[0]
        kind = 'Function' if profiles else ('ExternalScript' if Path(entry).suffix.lower() == '.ps1' else 'Application')
        return bind_config_dir(command, config_dir), {'stage': 'help', 'commandType': kind, 'loadProfiles': profiles}
    shell = installed_shell(choice)
    if not shell:
        raise ValueError('선택한 PowerShell 설치를 찾을 수 없습니다. 사용 가능한 셸을 선택해 주세요.')
    prefix = [shell, '-NoLogo', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', str(WRAPPER)]
    # Only the private wrapper receives these switches. Paths stay out of diagnostics.
    overrides = []
    if config_dir:
        overrides += ['-AxConfigDir', config_dir]
    if executable:
        overrides += ['-AxExecutable', executable]
    try:
        result = run_owned(prefix + ['-Discover'] + overrides, capture_output=True, encoding='utf-8', errors='strict',
                           timeout=12, output_limit=192 * 1024, creationflags=HIDDEN, cancel_event=cancel_event)
        if result.returncode == 78:
            error = launch_marker_error(result.stderr)
            if error:
                raise error
        if result.returncode:
            raise LaunchDiagnosticError('cli_start', 'command_resolution')
        evidence = json.loads(result.stdout)
    except CancelledError:
        raise
    except (OSError, subprocess.SubprocessError, UnicodeError, json.JSONDecodeError) as exc:
        raise LaunchDiagnosticError('cli_start', 'command_resolution') from exc
    if not isinstance(evidence, dict):
        raise LaunchDiagnosticError('cli_start', 'command_resolution')
    entry, kind = evidence.get('entry'), evidence.get('commandType')
    identity, root = evidence.get('identity'), evidence.get('configRoot')
    version = evidence.get('shellVersion')
    file_command = kind in ('Application', 'ExternalScript') and _absolute_path(entry) and identity in ('file', 'coworkFile')
    function = (kind == 'Function' and entry == 'claude' and isinstance(identity, str)
                and re.fullmatch(r'[A-F0-9]{64}', identity))
    if (not (file_command or function) or not _absolute_path(root) or not isinstance(version, str)
            or not re.fullmatch(r'[0-9]{1,4}(?:\.[0-9]{1,6}){1,3}', version)):
        raise LaunchDiagnosticError('cli_start', 'command_resolution')
    if executable and (not file_command or Path(executable) != Path(entry)):
        raise LaunchDiagnosticError('command_not_found', 'command_resolution')
    if config_dir and Path(config_dir) != Path(root):
        raise LaunchDiagnosticError('config_root', 'command_resolution')
    return prefix + ['-Entry', entry, kind, identity, root] + overrides, {
        'stage': 'help', 'shellVersion': version, 'commandType': kind, 'loadProfiles': True}
