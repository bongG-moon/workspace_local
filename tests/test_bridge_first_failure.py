"""A refusal must survive the child's exit without exposing its output."""
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
import uuid

from local_app.bridge import BridgeError, ClaudeSession


# An isolated stdio child. It never runs Claude, reads credentials or contacts a service.
FIXTURE = r"""
import json, pathlib, sys, uuid
mode, text = sys.argv[1:3]
def read():
    request = json.loads(sys.stdin.buffer.readline())
    with pathlib.Path('wire').open('a') as f:
        f.write(request['type'] + '\n')
    return request
def emit(**frame):
    print(json.dumps(frame), flush=True)
def refusal():
    emit(type='result', subtype='error_during_execution', session_id=str(uuid.uuid4()),
         is_error=True, errors=[text])
if mode == 'immediate':
    refusal()
    sys.exit(1)
request = read()
if mode == 'stderr':
    print(text, file=sys.stderr, flush=True)
    print('warning\n' * 40, file=sys.stderr, flush=True)
    sys.exit(1)
if mode == 'assistant':
    emit(type='assistant', error='authentication_failed',
         message={'content': [{'type':'text', 'text':text}]})
elif mode == 'initialize':
    emit(type='control_response', response=dict(subtype='error', request_id=request['request_id'],
         error=dict(message=text)))
elif mode in ('mcp_status', 'get_settings'):
    models = [{'supportedEffortLevels': ['high']}] if mode == 'get_settings' else []
    emit(type='control_response', response=dict(subtype='success', request_id=request['request_id'],
         response={'models':models}))
    assert read()['request']['subtype'] == mode
    refusal()
else:
    refusal()
    emit(type='control_response', response=dict(subtype='error', request_id=request['request_id'],
         error='not logged in'))
sys.exit(1)
"""


class FirstFailure(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.sid = str(uuid.uuid4())
        self.events = []
        self.failed = threading.Event()

    def bridge(self, mode, text, *, strict=False, resume=True):
        def emit(kind, data):
            self.events.append((kind, data))
            if kind == 'error':
                self.failed.set()
        session = ClaudeSession([sys.executable, '-B', '-c', FIXTURE, mode, text + ' PRIVATE'],
            {}, self.root, emit, self.sid if resume else None, require_resume_identity=strict)
        self.addCleanup(session.close)
        return session

    def check_failure(self, session, code, *, resume=True):
        self.assertTrue(self.failed.wait(6))
        for reader in session._readers:
            reader.join(3)
            self.assertFalse(reader.is_alive())
        self.assertTrue(session.cleanup_complete)
        self.assertEqual([code], [data.get('code') for kind, data in self.events if kind == 'error'])
        self.assertEqual(code, session._launch_failure.code)
        self.assertNotIn('PRIVATE', json.dumps(self.events))
        self.assertNotIn('PRIVATE', str(session._launch_failure))
        self.assertNotIn('user', (self.root / 'wire').read_text() if (self.root / 'wire').exists() else '')
        if resume:
            self.assertEqual(self.sid, session.session_id)
            self.assertEqual(self.sid, session.resume_id)
            self.assertEqual(self.sid, next(d for k, d in self.events if k == 'error')['resumeSessionId'])

    def test_missing_history_with_new_id_and_followup_auth_refusal_or_eof(self):
        for mode in ('immediate', 'result', 'initialize', 'stderr', 'get_settings', 'mcp_status'):
            with self.subTest(mode=mode):
                self.events.clear()
                self.failed.clear()
                session = self.bridge(mode, 'No conversation found with session ID:', strict=mode == 'initialize')
                with self.assertRaises(BridgeError) as caught:
                    session.prepare()
                self.assertIs(session._launch_failure, caught.exception)
                self.check_failure(session, 'resume_session_not_found')

    def test_send_does_not_write_prompt_or_override_first_error(self):
        for reason, code in [('No conversation found', 'resume_session_not_found'),
                             ('Invalid API key', 'cli_authentication'),
                             ('authentication_failed: not allowed to use this model', 'model_permission'),
                             ('Unknown model', 'model_not_found'),
                             ('MCP session not found', 'launch_cli_initialize')]:
            with self.subTest(reason=reason):
                self.events.clear()
                self.failed.clear()
                session = self.bridge('result', reason, strict=True)
                session.send('unsent message')
                self.check_failure(session, code)

    def test_new_work_never_offers_an_unrequested_resume(self):
        session = self.bridge('stderr', 'No conversation found', resume=False)
        with self.assertRaises(BridgeError) as caught:
            session.prepare()
        self.assertEqual('launch_cli_initialize', caught.exception.code)
        self.check_failure(session, caught.exception.code, resume=False)

    def test_provider_refusals_from_stderr_and_assistant_do_not_become_session_errors(self):
        for mode, text, code in [('stderr', 'not logged in', 'cli_authentication'),
                                 ('initialize', 'authentication_error: API key does not have access to the model',
                                  'model_permission'),
                                 ('stderr', 'Token does not have permission to use this model', 'model_permission'),
                                 ('assistant', 'not allowed to use this model', 'model_permission')]:
            with self.subTest(mode=mode):
                self.events.clear()
                self.failed.clear()
                session = self.bridge(mode, text)
                with self.assertRaises(BridgeError) as caught:
                    session.prepare()
                self.assertEqual(code, caught.exception.code)
                self.check_failure(session, code)

    def test_ack_before_first_send_cannot_mask_late_missing_history(self):
        session = self.bridge('unused', '', strict=True)
        session.handle({'type': 'control_response', 'response': {
            'request_id': session.initialize_id, 'subtype': 'success', 'response': {}}})
        self.assertTrue(session._resume_pending)
        session.busy = session._turn_submitted = True
        session.handle({'type': 'result', 'is_error': True, 'session_id': str(uuid.uuid4()),
                        'errors': ['Session not found: PRIVATE']})
        self.check_failure(session, 'resume_session_not_found')

    def test_replay_child_and_successful_text_are_not_refusals(self):
        session = self.bridge('unused', '')
        reason = 'No conversation found with session ID: example'
        failure = {'type': 'result', 'is_error': True, 'errors': [reason]}
        session.handle(dict(failure, isReplay=True))
        session.handle(dict(failure, parent_tool_use_id='child'))
        session.handle({'type': 'result', 'is_error': False, 'result': reason})
        self.assertFalse(session.closed)
        self.assertFalse(self.failed.is_set())
        self.assertTrue(any(k == 'result' for k, _ in self.events))

    def test_real_turn_errors_after_confirmed_resume_remain_turn_errors(self):
        session = self.bridge('unused', '')
        session._initialized = True
        session.handle({'type': 'system', 'subtype': 'init', 'session_id': self.sid})
        session.busy = session._turn_submitted = True
        session.handle({'type': 'result', 'session_id': self.sid, 'is_error': True,
                        'errors': ['Session not found']})
        self.assertFalse(session.closed)
        self.assertEqual('task_failed', self.events[-1][1]['code'])


if __name__ == '__main__':
    unittest.main()
