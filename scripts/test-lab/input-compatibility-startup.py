"""Bounded real production-server startup check using an isolated demo state."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, ProxyHandler, build_opener

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from local_app.native_window import desktop_executable
from local_app.input_compatibility import input_environment
from local_app.history import safe


class CheckFailure(RuntimeError):
    pass


def require(condition, label):
    if not condition:
        raise CheckFailure(label)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def isolated_environment(state):
    excluded = {'AX_WORKSPACE_INPUT_COMPATIBILITY', 'WEBVIEW2_USER_DATA_FOLDER',
                'CLAUDE_CONFIG_DIR', 'LLMOPS_DEMO', 'PYTHONPATH'}
    environment = {key: value for key, value in os.environ.items() if key.upper() not in excluded}
    environment.update(CLAUDE_CONFIG_DIR=str(state / 'claude-config'), LLMOPS_DEMO='1',
                       PYTHONPATH=str(ROOT), WEBVIEW2_USER_DATA_FOLDER=str(state / 'webview2'))
    return environment


class OwnedRun:
    def __init__(self, state_base, environment):
        self.state = state_base / 'demo'
        self.process = subprocess.Popen([sys.executable, '-X', 'utf8', '-B', '-m', 'local_app.server',
            '--demo', '--state', str(state_base)], cwd=ROOT, env=environment,
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        self.origin = self.token = None
        self.forced_cleanup = False
        self.opener = build_opener(ProxyHandler({}))

    def wait_ready(self):
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            require(self.process.poll() is None, 'server_exited_before_ready')
            try:
                path = safe(self.state / 'runtime.json')
                require(path.stat().st_size <= 8192, 'runtime_metadata_too_large')
                value = json.loads(path.read_text('utf-8'))
                require(value.get('pid') == self.process.pid, 'runtime_not_owned')
                url = urlsplit(value['url'])
                require(url.scheme == 'http' and url.hostname == '127.0.0.1'
                        and url.port == value.get('port') and url.path == '/' and not url.query
                        and re.fullmatch(r'token=[A-Za-z0-9_-]{32,128}', url.fragment) is not None,
                        'invalid_runtime_endpoint')
                self.origin, self.token = 'http://127.0.0.1:' + str(url.port), url.fragment[6:]
                status, snapshot = self.api('/api/input-compatibility')
                require(status == 200 and snapshot.get('available') is True, 'native_ready_unverified')
                return snapshot
            except (FileNotFoundError, json.JSONDecodeError, URLError):
                time.sleep(.1)
        raise CheckFailure('startup_timeout')

    def request(self, route, value=None):
        require(self.origin is not None and self.token is not None, 'endpoint_not_ready')
        request = Request(self.origin + route,
            data=None if value is None else json.dumps(value).encode('utf-8'),
            headers={'Authorization': 'Bearer ' + self.token, 'Content-Type': 'application/json'})
        try:
            response = self.opener.open(request, timeout=15)
        except HTTPError as error:
            response = error
        with response:
            body = response.read(4 * 1024 * 1024 + 1)
            require(len(body) <= 4 * 1024 * 1024, 'oversized_response')
            return response.status, body

    def api(self, route, value=None):
        status, body = self.request(route, value)
        return status, json.loads(body)

    def stop(self):
        if self.process.poll() is None and self.origin is not None:
            try:
                status, result = self.api('/api/quit', {})
                require(status == 200 and result.get('closed') is True, 'owned_shutdown_not_confirmed')
                self.process.wait(timeout=30)
            except (OSError, ValueError, CheckFailure, subprocess.TimeoutExpired):
                self.forced_cleanup = True
        if self.process.poll() is None:
            self.forced_cleanup = True
            # Only this exact Popen process. Closing its private pipes also ends
            # its owned DesktopWindow; never discover/kill other AX processes.
            self.process.terminate()
            self.process.wait(timeout=10)
        require(not self.forced_cleanup and self.process.returncode == 0, 'owned_shutdown_failed')
        require(not (self.state / 'runtime.json').exists(), 'runtime_cleanup_not_confirmed')


def public_snapshot(value):
    keys = ('enabled', 'applied', 'requested', 'restartRequired', 'available', 'canEnable',
            'override', 'source', 'reasonCode', 'automatic', 'requestedKnown')
    return {**{key: value.get(key) for key in keys}, 'environment': input_environment(value.get('environment'))}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--desktop-executable', required=True, type=Path)
    parser.add_argument('--expect-build', default='26300')
    parser.add_argument('--pause-seconds', type=int, default=0)
    parser.add_argument('--default-on', action='store_true',
                        help='Check fresh default-on startup, persistent opt-out and re-enabling.')
    args = parser.parse_args(argv)
    require(os.name == 'nt', 'windows_required')
    require(0 <= args.pause_seconds <= 180, 'pause_out_of_range')
    require(re.fullmatch(r'[0-9]{4,8}', args.expect_build) is not None, 'invalid_expected_build')
    output = safe(args.output.absolute()).resolve()
    require(output.is_relative_to(ROOT / 'outputs') and not output.exists(), 'fresh_repo_output_required')
    executable = safe(args.desktop_executable.absolute()).resolve(strict=True)
    require(executable == desktop_executable().resolve() and executable.is_file(), 'explicit_production_host_not_selected')
    output.mkdir(parents=True, exist_ok=False)
    state_base, state = output / 'state', output / 'state' / 'demo'
    state.mkdir(parents=True)
    # Compare a previously saved on choice with the normal missing-file default.
    if not args.default_on:
        (state / 'input-compatibility.json').write_text('{"enabled":true}', encoding='utf-8')
    environment = isolated_environment(state)
    parent_environment = dict(os.environ)
    executable_sha = digest(executable)
    report = {'complete': False, 'passed': False, 'productionHostSha256': executable_sha,
              'fixture': 'fresh_default_on' if args.default_on else 'previously_enabled_choice',
              'realProductionServer': True, 'demo': True, 'claudeRequested': False,
              'installedAppChanged': False, 'steps': [], 'error': None}
    run = None
    try:
        run = OwnedRun(state_base, environment)
        first = run.wait_ready()
        require(first['environment']['buildNumber'] == args.expect_build, 'unexpected_developer_build')
        require(first['enabled'] is True and first['applied'] is True and first['requested'] is True
                and first['automatic'] is args.default_on and first['requestedKnown'] is True
                and first['canEnable'] is True and first['override'] is None,
                'default_or_saved_on_not_applied')
        if args.default_on:
            require(not (state / 'input-compatibility.json').exists(), 'default_policy_wrote_preference')
        report['steps'].append({'name': 'default_on_startup' if args.default_on else 'saved_true_startup',
                                **public_snapshot(first)})
        for name in ('input-compatibility.js', 'input-compatibility.css'):
            status, body = run.request('/' + name)
            require(status == 200 and hashlib.sha256(body).hexdigest() == digest(ROOT / 'local_app' / 'web' / name), 'static_asset_mismatch')
        report['staticAssetsVerified'] = True
        if args.pause_seconds:
            (output / 'observation-ready.json').write_text(json.dumps({'phase': 'saved_true_startup', 'ownedServerPid': run.process.pid}), encoding='utf-8')
            deadline = time.monotonic() + args.pause_seconds
            while time.monotonic() < deadline and not (output / 'continue.signal').exists():
                require(run.process.poll() is None, 'server_exited_during_observation')
                time.sleep(.2)
        status, off = run.api('/api/input-compatibility', {'enabled': False})
        require(status == 200 and off['enabled'] is False and off['applied'] is True
                and off['requested'] is False and off['restartRequired'] is True
                and off['automatic'] is False, 'save_recreated_or_failed')
        require(json.loads((state / 'input-compatibility.json').read_text('utf-8')) == {'enabled': False, 'mode': 'off'},
                'explicit_opt_out_not_saved')
        report['steps'].append({'name': 'saved_off_current_unchanged', **public_snapshot(off)})
        run.stop(); report['firstShutdownVerified'] = True; run = None
        require(digest(executable) == executable_sha, 'production_host_changed_during_check')
        run = OwnedRun(state_base, environment)
        second = run.wait_ready()
        require(second['enabled'] is False and second['applied'] is False and second['requested'] is False
                and second['restartRequired'] is False and second['canEnable'] is True
                and second['override'] is None and second['automatic'] is False,
                'restart_did_not_apply_saved_off')
        report['steps'].append({'name': 'restart_applied_off', **public_snapshot(second)})
        status, enabled = run.api('/api/input-compatibility', {'enabled': True})
        require(status == 200 and enabled['enabled'] is True and enabled['requested'] is True
                and enabled['applied'] is False and enabled['automatic'] is False
                and enabled['restartRequired'] is True, 're_enable_recreated_or_failed')
        status, unchanged = run.api('/api/input-compatibility')
        require(status == 200 and unchanged['enabled'] is True and unchanged['applied'] is False
                and unchanged['requested'] is True, 're_enable_did_not_persist')
        report['steps'].append({'name': 're_enabled_current_unchanged', **public_snapshot(unchanged)})
        report['reEnableVerified'] = True
        run.stop(); report['secondShutdownVerified'] = True; run = None
        require(digest(executable) == executable_sha, 'production_host_changed_during_check')
        require(dict(os.environ) == parent_environment, 'parent_environment_changed')
        report.update(complete=True, passed=True, parentEnvironmentUnchanged=True)
    except Exception as error:
        report['error'] = str(error) if isinstance(error, CheckFailure) else type(error).__name__
    finally:
        if run is not None:
            try:
                run.stop()
            except Exception:
                report['cleanupFailed'] = True
        (output / 'startup-integration-result.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({'passed': report['passed'], 'steps': len(report['steps']), 'error': report['error']}))
    return 0 if report['passed'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
