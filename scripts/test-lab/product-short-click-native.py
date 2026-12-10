"""Isolated real LocalApp/API fixture for native product input tests. No Claude."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from local_app.server import LocalApp, Server


def runtime_folder(value):
    """Resolve only an explicitly supplied directory; never discover/install a runtime."""
    if value is None:
        return None
    folder = Path(value).resolve(strict=True)
    if not folder.is_dir():
        raise ValueError('Browser executable folder must be an existing directory.')
    return folder


def child_environment(base, browser_folder, profile):
    """Keep runtime/profile overrides inside the owned child process."""
    # An inherited override must never redirect either the baseline or comparison
    # into the user's normal WebView profile.
    env = {key: value for key, value in base.items() if key.upper() != 'WEBVIEW2_USER_DATA_FOLDER'}
    env['WEBVIEW2_USER_DATA_FOLDER'] = str(profile)
    if browser_folder is not None:
        # Windows environment names are case-insensitive. Remove alternate casing
        # before assigning the explicit values; never mutate os.environ here.
        env = {key: value for key, value in env.items() if key.upper() != 'WEBVIEW2_BROWSER_EXECUTABLE_FOLDER'}
        env['WEBVIEW2_BROWSER_EXECUTABLE_FOLDER'] = str(browser_folder)
    return env


def require_completed_result(output, child_exit_code):
    """Exit zero alone is insufficient: recovery probes can leave passed=false."""
    if child_exit_code != 0:
        raise RuntimeError('Native input harness failed or did not exit; see the isolated result files.')
    try:
        report = json.loads((Path(output) / 'product-click-result.json').read_text(encoding='utf-8-sig'))
    except (OSError, ValueError) as error:
        raise RuntimeError('Final native input result is missing or malformed.') from error
    if not isinstance(report, dict) or report.get('complete') is not True or report.get('passed') is not True:
        raise RuntimeError('Native input test was incomplete or failed; recovery/probe success is not a natural-input pass.')
    return report


def configure_keyboard_transition(args):
    """One fresh process, one allowed key, identical before/after mouse schedule."""
    key = args.keyboard_transition_key
    if key is not None:
        if key not in ('Escape', 'Shift', 'Enter'):
            raise ValueError('Keyboard transition key must be Escape, Shift or Enter.')
        incompatible = ('regression_checks', 'internal_drag_checks', 'conversation_drag_checks', 'native_drop_bridge_probe',
                        'cancel_drag_probe', 'custom_drag_first', 'repeat_custom_after_cancel',
                        'accept_internal_noop_drop', 'external_drop_disabled_only',
                        'reregister_drop_after_cancel_probe')
        if any(getattr(args, name, False) for name in incompatible):
            raise ValueError('Keyboard transition requires a fresh run without prior keyboard/drag regressions or interventions.')
    if args.hold_ms is None:
        args.hold_ms = [10, 20, 30, 50, 100, 150, 300] if key else [20, 30, 40, 50, 60, 70, 80]
    return args.per_interval * len(args.hold_ms) * (2 if key else 5)


def regression_plan(args, matrix_clicks):
    repeats = getattr(args, 'regression_repeats', 1)
    enabled = getattr(args, 'regression_checks', False) or getattr(args, 'internal_drag_checks', False) or getattr(args, 'conversation_drag_checks', False)
    if type(repeats) is not int or not 1 <= repeats <= 3:
        raise ValueError('Regression repeats must be an integer from 1 to 3.')
    if repeats != 1 and (not enabled or args.keyboard_transition_key is not None):
        raise ValueError('Repeated regressions require the regression suite and cannot precede a fresh keyboard transition.')
    followup = ((20 if getattr(args, 'internal_drag_checks', False) else 0)
                + (16 if getattr(args, 'conversation_drag_checks', False) else 0)
                + (4 if getattr(args, 'repeat_custom_after_cancel', False) else 0)
                + (4 if getattr(args, 'reregister_drop_after_cancel_probe', False) else 0))
    return matrix_clicks + repeats * followup


def seed_fixture(app, keyboard_transition_key):
    ids = []
    for index in range(3):
        row = app.create(trusted=True, managed=True, title='Native input fixture ' + str(index + 1))
        ids.append(row['id'])
        if not keyboard_transition_key:
            with app.lock:
                item = app.sessions[row['id']]
                item['lastRunId'] = 'native-fixture-' + str(index)
                item['messages'] = [{'role': 'assistant', 'text': 'Synthetic product input fixture. No AI or personal data.'}]
            app.emit(row['id'], 'status', {'state': 'running'})
    return ids


def fixture_summary(app, ids):
    with app.lock:
        return [{'id': sid, 'messageCount': len(app.sessions[sid].get('messages') or []),
                 'lastRunIdPresent': bool(app.sessions[sid].get('lastRunId')),
                 'requestCount': len(app.sessions[sid].get('requests') or {}),
                 'state': app.sessions[sid].get('state')} for sid in ids]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--per-interval', type=int, default=2)
    parser.add_argument('--hold-ms', type=int, nargs='+', default=None)
    parser.add_argument('--keyboard-transition-key', choices=('Escape', 'Shift', 'Enter'),
                        help='Fresh mouse-only task-switch baseline, then one native key and the identical mouse schedule. No earlier keyboard regressions.')
    parser.add_argument('--shuffle-seed', type=int, default=None)
    parser.add_argument('--click-gap-ms', type=int, default=1000)
    parser.add_argument('--admin-api-bridge', action='store_true')
    parser.add_argument('--host-input-processing', action='store_true')
    parser.add_argument('--browser-executable-folder', type=Path,
                        help='Explicit existing Fixed Version runtime directory, child process only.')
    parser.add_argument('--regression-checks', action='store_true')
    parser.add_argument('--regression-repeats', type=int, default=1,
                        help='Run the enabled regression suite 1..3 times in the same process; default 1. No click recovery or replay.')
    parser.add_argument('--internal-drag-checks', action='store_true')
    parser.add_argument('--conversation-drag-checks', action='store_true',
                        help='Native conversation selection, canceled text/link/image drags and preserved custom MIME drop; no recovery intervention.')
    parser.add_argument('--no-native-trace', action='store_true')
    parser.add_argument('--native-drop-bridge-probe', action='store_true')
    parser.add_argument('--cancel-drag-probe', action='store_true')
    parser.add_argument('--custom-drag-first', action='store_true')
    parser.add_argument('--repeat-custom-after-cancel', action='store_true')
    parser.add_argument('--accept-internal-noop-drop', action='store_true')
    parser.add_argument('--external-drop-disabled-only', action='store_true')
    parser.add_argument('--reregister-drop-after-cancel-probe', action='store_true')
    args = parser.parse_args()
    if args.conversation_drag_checks and (not args.host_input_processing or args.internal_drag_checks or args.keyboard_transition_key or any((args.native_drop_bridge_probe,args.cancel_drag_probe,args.custom_drag_first,args.repeat_custom_after_cancel,args.accept_internal_noop_drop,args.external_drop_disabled_only,args.reregister_drop_after_cancel_probe))):
        raise ValueError('Conversation guard checks require host input and unchanged external drop, without other drag probes.')
    planned_clicks = regression_plan(args, configure_keyboard_transition(args))
    out = args.output.resolve()
    browser_folder = runtime_folder(args.browser_executable_folder)
    if args.cancel_drag_probe and (not args.internal_drag_checks or args.native_drop_bridge_probe):
        raise ValueError('Cancel-drag probe requires internal checks and the original external-drop path.')
    if args.custom_drag_first and not args.cancel_drag_probe:
        raise ValueError('Custom-first ordering requires the explicit cancel-drag probe suite.')
    if args.repeat_custom_after_cancel and not args.custom_drag_first:
        raise ValueError('Repeated custom drop requires custom-first ordering.')
    if args.accept_internal_noop_drop and (not args.internal_drag_checks or args.cancel_drag_probe or args.native_drop_bridge_probe or args.custom_drag_first or args.repeat_custom_after_cancel):
        raise ValueError('No-op drop probe requires internal checks without other drag interventions.')
    if args.external_drop_disabled_only and (not args.internal_drag_checks or args.native_drop_bridge_probe or args.cancel_drag_probe or args.accept_internal_noop_drop or args.custom_drag_first or args.repeat_custom_after_cancel):
        raise ValueError('External-drop-only probe requires internal checks without other drag interventions.')
    if args.reregister_drop_after_cancel_probe and (not args.cancel_drag_probe or not args.custom_drag_first or not args.repeat_custom_after_cancel):
        raise ValueError('Drop re-registration probe requires cancel, custom-first and repeat-custom probes.')
    if (not 1 <= args.per_interval <= 20 or not args.hold_ms
            or len(set(args.hold_ms)) != len(args.hold_ms)
            or any(not 10 <= n <= 300 for n in args.hold_ms)
            or not 1000 <= args.click_gap_ms <= 3000
            or (args.shuffle_seed is not None and not 0 <= args.shuffle_seed <= 2147483647)
            or planned_clicks > 150):
        raise ValueError('Use distinct 10..300 ms holds, 1000..3000 ms gaps, a nonnegative Int32 seed, 1..20 rounds, at most 150 total clicks.')
    exe = out / 'Product.ShortClick.Native.exe'
    if not exe.is_file():
        raise ValueError('Build the native harness first.')
    state = out / 'state'
    state.mkdir(exist_ok=False)
    # The child and all package discovery inherit isolated test locations.
    os.environ['CLAUDE_CONFIG_DIR'] = str(state / 'claude-config')
    os.environ['LLMOPS_DEMO'] = '1'
    app = LocalApp(state, demo=True)
    server = Server(app, 0)
    serving = threading.Thread(target=server.serve_forever, daemon=True)
    serving.start()
    stopped = threading.Event()
    emitted = {'ticks': 0, 'deltas': 0, 'error': None}
    child = None
    ids = []
    try:
        ids = seed_fixture(app, args.keyboard_transition_key)
        config = {'output': str(out), 'url': server.origin + '/#token=' + app.token,
                  'profile': str(state / 'webview2'), 'ids': ids, 'perInterval': args.per_interval,
                  'holdMs': args.hold_ms, 'shuffleSeed': args.shuffle_seed,
                  'keyboardTransitionKey': args.keyboard_transition_key,
                  'clickGapMs': args.click_gap_ms, 'adminApiBridge': args.admin_api_bridge,
                  'hostInputProcessing': args.host_input_processing,
                  'browserExecutableFolder': str(browser_folder) if browser_folder is not None else None,
                  'regressionChecks': args.regression_checks or args.internal_drag_checks or args.conversation_drag_checks,
                  'conversationDragChecks': args.conversation_drag_checks,
                  'regressionRepeats': args.regression_repeats,
                  'internalDragChecks': args.internal_drag_checks,
                  'nativeTraceEnabled': not args.no_native_trace,
                  'nativeDropBridgeProbe': args.native_drop_bridge_probe,
                  'cancelDragProbe': args.cancel_drag_probe,
                  'customDragFirst': args.custom_drag_first,
                  'repeatCustomAfterCancel': args.repeat_custom_after_cancel,
                  'acceptInternalNoopDrop': args.accept_internal_noop_drop,
                  'externalDropDisabledOnly': args.external_drop_disabled_only,
                  'reregisterDropAfterCancelProbe': args.reregister_drop_after_cancel_probe}
        if args.keyboard_transition_key:
            config['keyboardTransitionFixture'] = fixture_summary(app, ids)
        (out / 'product-run.json').write_text(json.dumps(config), encoding='utf-8')

        def stream():
            try:
                while not stopped.wait(.1):
                    # Bounded synthetic chunks pass through the real event API/rendering.
                    # A/B are actual displayed tasks; C exercises background status.
                    for i, sid in enumerate(ids):
                        app.emit(sid, 'assistant_delta', {'messageId': 'native-fixture-stream-' + str(i), 'index': 0, 'text': 'x '})
                        emitted['deltas'] += 1
                    emitted['ticks'] += 1
                    if emitted['ticks'] % 20 == 0:
                        app.emit(ids[2], 'status', {'state': 'running'})
            except Exception as exc:
                emitted['error'] = repr(exc)
        if not args.keyboard_transition_key:
            producer = threading.Thread(target=stream, daemon=True)
            producer.start()
        startup = subprocess.STARTUPINFO()
        startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        startup.wShowWindow = 0
        child = subprocess.Popen([str(exe)], cwd=out, startupinfo=startup,
                                 env=child_environment(os.environ, browser_folder, state / 'webview2'))
        (out / 'runner-ready.json').write_text(json.dumps({'hostPid': child.pid, 'state': str(state), 'claudeStarted': False}), encoding='utf-8')
        child.wait(timeout=420)
    finally:
        stopped.set()
        if 'producer' in locals():
            producer.join(3)
        if child is not None and child.poll() is None:
            # C# requests all releases in finally. Allow its close deadline first.
            (out / 'cancel.signal').write_text('cancel', encoding='ascii')
            try:
                child.wait(timeout=8)
            except subprocess.TimeoutExpired:
                child.terminate()
                child.wait(timeout=5)
        final_fixture = fixture_summary(app, ids)
        (out / 'server-result.json').write_text(json.dumps({'syntheticEvents': emitted, 'syntheticStreamEnabled': not bool(args.keyboard_transition_key),
            'keyboardTransitionKey': args.keyboard_transition_key, 'finalFixture': final_fixture,
            'sessionCount': len(ids), 'claudeStarted': False, 'hostExitCode': child.returncode if child else None,
            'runtimeProbe': {'requested': browser_folder is not None,
                             'requestedFolderName': browser_folder.name if browser_folder is not None else None,
                             'overrideScope': 'owned_child_process_only' if browser_folder is not None else 'runtime_inherited_profile_isolated',
                             'effectEvidence': 'product-click-result.json/runtimeProbe; requested folder alone is not proof of loaded runtime'}}), encoding='utf-8')
        app.close()
        server.shutdown()
        server.server_close()
        serving.join(3)
    require_completed_result(out, child.returncode if child is not None else None)


if __name__ == '__main__':
    main()
