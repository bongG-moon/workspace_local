"""Side questions may run during a turn but must never mutate or resume it."""
import json
import threading
import unittest
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import patch
import uuid

from local_app import side_question
from local_app.server import Handler
from tests.test_workspace_answer_branch import turn
from tests import test_workspace_task_handoff as fixture


class SideQuestionTests(unittest.TestCase):
    def setUp(self):
        f = fixture.TaskHandoffTests()
        f.setUp()
        self.addCleanup(f.doCleanups)
        self.app = f.app
        self.sid = f.app.create(str(f.work), True, title='원래 업무')['id']
        self.item = f.app.get(self.sid)
        self.item.update(state='running', lastRunId='live', sessionId=str(uuid.uuid4()),
                         messages=turn('done', '요청 원문 제외', '이전 답변') + turn('live', '진행 중', '아직 작성 중'))
        self.item['messages'][2].pop('runTiming')
        self.item['messages'][1]['files'] = ['private.txt']
        self.handler = SimpleNamespace(server=SimpleNamespace(app=f.app), reply=lambda value: value)
        self.req = uuid.uuid4().hex

    def route(self, action, **kwargs):
        return Handler.dispatch_post(self.handler, '/api/session/side-question',
                                     dict(id=self.sid, action=action, **kwargs))

    def ask(self, source='', **kw):
        return self.route('ask', source=source, requestId=self.req, question='질문', **kw)

    def test_source_bound_to_turn_and_scope_no_mutation(self):
        before = deepcopy(self.item['messages'])
        rows = self.route('sources')['sources']
        self.assertEqual([r['label'] for r in rows], ['이전 답변'])
        def fake(cmd, **kwargs):
            payload = json.loads(kwargs['input'])
            self.assertEqual(payload, {'question': '질문', 'reference': '이전 답변'})
            self.assertNotIn('--resume', cmd)
            for x in ('--safe-mode', '--tools=', '--strict-mcp-config', '--disallowedTools=*',
                      '--no-session-persistence', '--disable-slash-commands', '--no-chrome'):
                self.assertIn(x, cmd)
            self.assertNotIn(self.item['sessionId'], ' '.join(cmd))
            sid = next(s for s in cmd if s.startswith('--session-id=')).split('=')[1]
            return SimpleNamespace(returncode=0, stdout=json.dumps(dict(type='result', subtype='success',
                       is_error=False, session_id=sid, num_turns=1, result='별도 답변')).encode())
        with patch.object(side_question, 'run_owned', side_effect=fake):
            self.assertEqual(self.ask(rows[0]['key'])['answer'], '별도 답변')
        self.assertEqual(self.item['messages'], before)
        self.assertEqual(self.item['state'], 'running')
        self.assertIsNone(self.app._side_question)

    def test_changed_or_cleared_answer_not_sent(self):
        key = self.route('sources')['sources'][0]['key']
        with patch.object(side_question, 'run_owned', side_effect=AssertionError('must not run')):
            self.item['messages'][1]['text'] = '변경됨'
            with self.assertRaises(ValueError):
                self.ask(key)
            self.item['messages'][2]['text'] = '/clear'
            self.assertEqual(self.route('sources')['sources'], [])
            with self.assertRaises(ValueError):
                self.ask(key)
            with self.assertRaises(ValueError):
                self.ask(files=['outside.txt'])

    def test_only_one_request_and_scoped_cancellation(self):
        def run(*args):
            event = args[-1]
            self.assertIsInstance(event, threading.Event)
            self.assertFalse(self.app.lock._is_owned())
            with self.assertRaises(ValueError):
                self.ask()
            self.route('cancel', requestId=uuid.uuid4().hex)
            self.assertFalse(event.is_set())
            self.route('cancel', requestId=self.req)
            self.assertTrue(event.is_set())
            return '무시할 응답'
        with patch.object(side_question, 'ask', side_effect=run), self.assertRaises(ValueError):
            self.ask()
        self.assertIsNone(self.app._side_question)
        self.assertEqual(self.item['state'], 'running')

    def test_missing_restriction_or_wrong_session_never_retries(self):
        flags = self.app.info['help']
        with patch.object(side_question, 'run_owned') as run:
            self.app.info['help'] = flags.replace('--tools', '--tools-extra')
            with self.assertRaises(ValueError):
                self.ask()
            run.assert_not_called()
            self.app.info['help'] = flags
            run.return_value = SimpleNamespace(returncode=0, stdout=json.dumps(dict(
                type='result', subtype='success', is_error=False, session_id=self.item['sessionId'],
                num_turns=1, result='오래된 결과')).encode())
            with self.assertRaises(ValueError):
                self.ask()
            run.assert_called_once()
            self.assertIsNone(self.app._side_question)

    def test_require_trusted_workspace_and_reject_chat(self):
        with patch.object(side_question, 'run_owned', side_effect=AssertionError('must not run')):
            self.item['trusted'] = False
            with self.assertRaises(ValueError):
                self.ask()
            self.item.update(kind='chat', trusted=True)
            with self.assertRaises(ValueError):
                self.ask()

    def test_recent_eight_only_exclude_background_and_interrupted(self):
        rows = []
        for i in range(12):
            rows += turn(str(i), '질문', '답변'+str(i))
        rows[-1]['backgroundReply'] = True
        rows[-3]['interrupted'] = True
        rows[-5]['text'] = '가' * 8000
        self.item['messages'] = rows
        visible = self.route('sources')['sources']
        self.assertEqual(len(visible), 8)
        self.assertTrue(visible[0]['clipped'])
        self.assertEqual(visible[-1]['label'], '답변2')
