"""Exercise discovery with a local, disposable Claude protocol child. No credentials."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from local_app import bridge, claude_shell
from local_app.server import AppClosing, LocalApp


REQUEST = dict(choice='default', checkOnly=True, configDir='', executable='', testResponse=True, skipRuntimes=[])
INFO = dict(version='2.1.348 (Claude Code)', help=' '.join((
    *bridge.CHAT_REQUIRED_FLAGS, '--no-session-persistence', '--system-prompt', '--system-prompt-snapshot')))
CHILD = r"""
import json, os, sys, uuid
from pathlib import Path
log, mode = Path(sys.argv[1]), sys.argv[2]
sid = str(uuid.uuid4())
def emit(**data):
    print(json.dumps(dict(session_id=sid, **data)), flush=True)
def record(data):
    with log.open('a', encoding='utf-8') as stream:
        print(json.dumps(data), file=stream)
record(dict(cwd=os.getcwd(), args=sys.argv[3:], safe=os.environ.get('CLAUDE_CODE_SAFE_MODE')))
for line in sys.stdin.buffer:
    msg = json.loads(line)
    if msg['type'] == 'control_request':
        kind = msg['request']['subtype']
        record(kind)
        if mode == 'hang': continue
        if mode in ('refuse','refuse_model','refuse_missing'):
            error = {'refuse_model':'model_access_denied ', 'refuse_missing':'model_not_found '}.get(mode,'') + 'PRIVATE'
            emit(type='control_response', response=dict(request_id=msg['request_id'],subtype='error',error=error))
            continue
        detail = {'tools':['Write']} if mode == 'unexpected' else {}
        emit(type='control_response', response=dict(request_id=msg['request_id'], subtype='success', response=detail))
    elif msg['type'] == 'user':
        record(msg)
        if mode == 'timeout': continue
        emit(type='system', subtype='init', cwd=os.getcwd(), model='fixture')
        if mode == 'fallback':
            emit(type='system',subtype='model_fallback',original_model='fixture',fallback_model='alternative',
                 trigger='permission_denied')
        if mode in ('assistant_denied', 'assistant_mixed', 'assistant_missing'):
            denial = 'model_not_found' if mode=='assistant_missing' else 'model_access_denied'
            if mode=='assistant_mixed': denial += ' invalid API key'
            emit(type='assistant', error='authentication_failed',
                 message={'content':[dict(type='text',text=denial+' PRIVATE')]})
            emit(type='result',subtype='error_during_execution',is_error=True,result='authentication_failed')
            continue
        errors = {'auth':'Invalid API key','ambiguous':'authentication_failed',
                  'missing':'model_not_found', 'mixed':'model_permission_denied: expired API key',
                  'missing_mixed':'model_not_found: invalid API key',
                  'missing_or_denied':'Issue with the selected model (Fixture). It may not exist or you may not have access to it.',
                  'model':'authentication_failed: not allowed to use this model', 'wrong_turn':'model_access_denied'}
        if mode in errors:
            emit(type='result',subtype='error_during_execution',is_error=True,errors=[errors[mode]+' PRIVATE'],
                 user_message_uuid='wrong' if mode=='wrong_turn' else msg['uuid'])
            continue
        text = {'empty':'','different':'PRIVATE'}.get(mode,'AX_OK_TEST')
        emit(type='assistant', message={'id':'id','role':'assistant','content':[dict(type='text',text=text)]})
        emit(type='result',subtype='success',is_error=False,result=text,num_turns=1,isReplay=mode=='replay',
             user_message_uuid='wrong' if mode=='foreign' else msg.get('uuid'))
"""


class TestShellResponse(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.dict(os.environ, {'CLAUDE_CONFIG_DIR': str(self.root / 'config')}))
        self.log = self.root / 'log'
        script = self.root / 'fixture.py'
        script.write_text(CHILD, encoding='utf-8')
        self.command = [sys.executable, '-B', str(script), str(self.log), 'ok']
        self.app = LocalApp(self.root / 'state', command=self.command, info=INFO, managed_workspace_root=self.root / 'new')
        self.addCleanup(self.app.close)
        self.probe = self.enterContext(patch.object(self.app, '_probe_shell', return_value=(self.command, INFO, {})))

    def run_check(self, mode='ok', **kwargs):
        self.command[-1] = mode
        result = self.app.check_shell({**REQUEST, **kwargs})
        self.assertNotIn('PRIVATE', json.dumps(result))
        return result['responseCheck']

    def test_separate_fixed_request_no_persistence_no_replay_on_apply(self):
        sid = self.app.create(str(self.root), True, title='PRIVATE')['id']
        current = self.app.get(sid)
        current.update(messages=[{'role':'user','text':'PRIVATE'}], state='running')
        plain = {k: v for k, v in REQUEST.items() if k not in ('testResponse', 'skipRuntimes')}
        self.assertNotIn('responseCheck', self.app.check_shell(plain))
        self.assertFalse(self.log.exists())
        verified = self.run_check()
        self.assertEqual('verified', verified['state'])
        self.assertIsNone(self.app._shell_response_probe)
        self.assertFalse(self.app.shell_preference.path.exists())
        self.assertEqual([{'role':'user','text':'PRIVATE'}], current['messages'])
        self.assertEqual('running', current['state'])
        log = self.log.read_text(encoding='utf-8')
        self.assertNotIn('PRIVATE', log)
        launch, init, *rest = map(json.loads, log.splitlines())
        self.assertEqual('initialize', init)
        self.assertFalse(Path(launch['cwd']).exists())
        self.assertEqual('1', launch['safe'])
        args = launch['args']
        for flag in ('--safe-mode','--tools=','--disallowedTools=*','--no-session-persistence',
                     '--strict-mcp-config','--disable-slash-commands','--no-chrome','--system-prompt'):
            self.assertIn(flag, args)
        self.assertEqual('1', args[args.index('--max-turns') + 1])
        self.assertEqual('off', args[args.index('--system-prompt-snapshot') + 1])
        self.assertFalse(any(x.startswith(('--resume','--model','--allow-dangerously')) for x in args))
        prompts = [x for x in rest if isinstance(x,dict)]
        self.assertEqual(1, len(prompts))
        self.assertTrue(prompts[0]['client_composed'])
        self.assertEqual('Reply only with AX_OK_TEST', prompts[0]['message']['content'])
        self.assertEqual('skipped',self.run_check(skipRuntimes=[verified['key']])['state'])
        with patch.object(self.app, '_apply_shell') as apply:
            save = dict(plain, checkOnly=False, verifiedRuntime=verified['key'])
            self.app.check_shell(save)
            apply.assert_called_once()
            self.probe.return_value = (['different.exe'], INFO, {})
            with self.assertRaisesRegex(ValueError,'환경이 바뀌'):
                self.app.check_shell(save)
            apply.assert_called_once()
        self.assertEqual(log,self.log.read_text(encoding='utf-8'))

    def test_reject_unrequested_prompt_paths_and_unsafe_flags(self):
        for bad in [dict(checkOnly=False),dict(testResponse=1),dict(prompt='private'),dict(configDir='X'),
                    dict(executable='claude.cmd'),dict(skipRuntimes=['bad']),dict(verifiedRuntime='f'*64),
                    dict(skipRuntimes=['a'*64]*3),dict(choice='other')]:
            with self.assertRaises(ValueError):
                self.app.check_shell({**REQUEST, **bad})
        self.probe.assert_not_called()
        for flag in ('--tools','--safe-mode','--no-session-persistence','--system-prompt '):
            self.probe.return_value = (self.command,dict(INFO,help=INFO['help'].replace(flag,' ')),{})
            self.assertEqual('unsupported',self.run_check()['state'])
        self.assertFalse(self.log.exists())

    def test_failed_init_and_unexpected_tools_never_send(self):
        for mode in ('refuse','refuse_model','refuse_missing','unexpected'):
            self.assertIn(self.run_check(mode)['state'], ('failed','unsupported'))
        self.assertNotIn('AX_OK_TEST',self.log.read_text())

    def test_explicit_model_errors_allow_manual_choice_without_retest(self):
        for mode in ('model','assistant_denied','missing','assistant_missing','missing_or_denied'):
            result = self.run_check(mode)
            if 'missing' in mode:
                self.assertEqual('model_not_found', result['state'], mode)
                self.assertIn('모델을 찾지 못했어요', result['message'])
                self.assertIn('다른 모델', result['message'])
            else:
                self.assertEqual('model_permission', result['state'], mode)
                self.assertIn('모델을 사용할 권한', result['message'])
                self.assertIn('허용된 모델', result['message'])
            self.assertFalse(self.app.shell_preference.path.exists())
            initial_log = self.log.read_bytes()
            self.assertEqual('skipped', self.run_check(mode, skipRuntimes=[result['key']])['state'])
            save = dict(choice='default', checkOnly=False, configDir='', executable='', verifiedRuntime=result['key'])
            with patch.object(self.app, '_apply_shell') as apply:
                self.app.check_shell(save)
                apply.assert_called_once()
                self.command[-1] = 'changed'
                with self.assertRaisesRegex(ValueError, '환경이 바뀌'):
                    self.app.check_shell(save)
                apply.assert_called_once()
            self.assertEqual(initial_log, self.log.read_bytes())

    def test_model_error_requires_submitted_turn_and_clear_cause(self):
        for code in ('model_not_found', 'model_permission'):
            self.assertEqual('failed', claude_shell._reply_failure(code, submitted=False)[0])
            self.assertEqual('failed', claude_shell._reply_failure(code, ambiguous=True, submitted=True)[0])

    def test_classification_and_no_raw_output(self):
        for mode, explanation in [('auth','로그인'),('ambiguous','로그인'),('mixed','로그인'),
                                  ('assistant_mixed','로그인'),('missing_mixed','로그인')]:
            result = self.run_check(mode)
            self.assertEqual('failed', result['state'])
            self.assertIn(explanation,result['message'])
        fallback = self.run_check('fallback')
        self.assertEqual('verified', fallback['state'])
        self.assertIn('대체 모델', fallback['message'])
        for mode in ('empty','different','replay','foreign','wrong_turn','timeout'):
            with patch.object(claude_shell,'REPLY_TIMEOUT',.45 if mode=='timeout' else 6):
                self.assertEqual('uncertain',self.run_check(mode)['state'])
            self.assertIsNone(self.app._shell_response_probe)

    def test_capacity_and_shutdown_during_initialize(self):
        with patch.object(self.app,'connection_capacity_available',return_value=False):
            self.assertEqual('uncertain',self.run_check()['state'])
        self.assertFalse(self.log.exists())
        with ThreadPoolExecutor(max_workers=1) as pool:
            result = pool.submit(self.run_check, 'hang')
            deadline = time.monotonic() + 6
            while not self.log.exists() and time.monotonic() < deadline:
                time.sleep(.01)
            self.assertTrue(self.log.exists())
            with self.assertRaisesRegex(ValueError,'이미 연결'):
                self.app.check_shell(REQUEST)
            self.assertTrue(self.app.close())
            with self.assertRaises(AppClosing):
                result.result(4)
        self.assertIsNone(self.app._shell_response_probe)
        self.assertNotIn('AX_OK_TEST',self.log.read_text())
