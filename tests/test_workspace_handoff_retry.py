"""Exercise regular Handoff against an isolated app and controlled CLI results."""
import json
import subprocess
import unittest
from unittest.mock import patch

from local_app import task_handoff as handoff
from local_app.owned_process import CancelledError
from tests import test_workspace_task_handoff as fixture


OK = json.dumps({'progress': ['작업 확인'], 'decisions': [], 'remaining': ['검토']})


def response(args, text=OK, **updates):
    temp = next(s.split('=', 1)[1] for s in args if s.startswith('--session-id='))
    value = dict(type='result', is_error=False, subtype='success', session_id=temp, num_turns=1, result=text)
    value.update(updates)
    return subprocess.CompletedProcess(args, 0, json.dumps(value).encode(), b'')


class HandoffRetryTests(unittest.TestCase):
    open_app = fixture.TaskHandoffTests.open_app

    def setUp(self):
        fixture.TaskHandoffTests.setUp(self)
        self.sid = fixture.TaskHandoffTests.source(self)
        self.parent = self.app.get(self.sid)

    def test_format_retry_is_fresh_and_reuses_child(self):
        self.app.info['help'] = (self.app.info['help'].replace('--disallowedTools', '--disallowed-tools')
                                 + ' -p --system-prompt-snapshot <on|off>')
        answers = iter(['unusable PRIVATE', '요약입니다.\n' + OK])
        with patch.object(handoff, 'run_owned', side_effect=lambda args, **kw: response(args, next(answers))) as run:
            result = self.app.continue_work(self.sid)
            self.assertEqual(['format'], result['summaryPreviousFailures'])
            self.assertTrue(self.app.continue_work(self.sid)['reused'])
        self.assertEqual(2, run.call_count)
        sessions = set()
        for call in run.call_args_list:
            args = call.args[0]
            self.assertIn('--fork-session', args)
            self.assertIn('--resume=' + self.parent['sessionId'], args)
            self.assertEqual(1, args.count('--system-prompt-snapshot'))
            self.assertEqual('off', args[args.index('--system-prompt-snapshot') + 1])
            self.assertEqual(handoff.SYSTEM, args[args.index('--system-prompt') + 1])
            for option in ('-p', '--safe-mode', '--tools=', '--disallowed-tools=*',
                           '--strict-mcp-config', '--no-session-persistence'):
                self.assertIn(option, args)
            sessions.update(s for s in args if s.startswith('--session-id='))
            self.assertNotIn(b'PRIVATE', call.kwargs['input'])
        self.assertEqual(2, len(sessions))
        self.assertIn(b'progress', run.call_args.kwargs['input'])
        self.assertNotIn('요약입니다', result['session']['handoff']['summary'])
        self.assertEqual(2, len(self.app.sessions))

    def test_regular_fallback_is_bounded_scoped_and_durable(self):
        self.app.info['help'] += ' --system-prompt-snapshot <on|off>'
        self.parent['messages'] = [
            {'role':'user', 'text':'retired'}, {'role':'user', 'text':'/clear'},
            {'role':'user', 'text':'detached', 'workspaceDetached':True},
            {'role':'user', 'text':'current password="local-secret"', 'metadata':'private metadata'},
            {'role':'assistant', 'text':'계산 완료'}]
        def run(args, **kw):
            if '--fork-session' in args:
                return response(args, 'invalid')
            self.assertNotIn('--system-prompt-snapshot', args)
            self.assertFalse(any(a.startswith('--resume') for a in args))
            self.assertNotIn('원래 폴더가 없어져', str(args))
            self.assertEqual(str(self.config), kw['env']['CLAUDE_CONFIG_DIR'])
            self.assertIn('--safe-mode', args)
            self.assertIn('--no-session-persistence', args)
            self.assertIn('--tools=', args)
            self.assertIn('--disallowedTools=*', args)
            text = kw['input'].decode()
            self.assertLessEqual(len(kw['input']), 48000)
            self.assertIn('current', text)
            for private in ('local-secret', 'private metadata', 'retired', 'detached', '/clear'):
                self.assertNotIn(private, text)
            return response(args)
        with patch.object(handoff, 'run_owned', side_effect=run) as calls:
            result = self.app.continue_work(self.sid)
        self.assertEqual(3, calls.call_count)
        self.assertEqual(['format', 'format'], result['summaryPreviousFailures'])
        child = result['session']
        self.assertEqual('history-summary', child['handoff']['summaryMethod'])
        self.assertFalse(child['messages'])
        self.assertNotIn('source', child['handoff'])
        self.assertIn('앱에 남은 일부 기록의 요약', handoff.seed_prompt(child['handoff'], 'next'))
        self.app.close()
        self.app = self.open_app()
        with patch.object(handoff, 'run_owned', side_effect=AssertionError('extra generation')):
            again = self.app.continue_work(self.sid)
        self.assertTrue(again['reused'])
        self.assertEqual(child['handoff'], again['session']['handoff'])

    def test_snapshot_option_cannot_stand_in_for_a_missing_prompt_flag(self):
        self.app.info['help'] = self.app.info['help'].replace('--system-prompt', '--system-prompt-snapshot')
        with patch.object(handoff, 'run_owned') as run, self.assertRaisesRegex(ValueError, 'Claude Code'):
            self.app.continue_work(self.sid)
        run.assert_not_called()
        self.assertEqual([self.sid], list(self.app.sessions))

    def test_unavailable_resume_uses_history_directly_without_raw_excerpt(self):
        def run(args, **kw):
            if '--fork-session' in args:
                return subprocess.CompletedProcess(args, 1, b'', b'No conversation found PRIVATE')
            return response(args, 'wrong')
        with patch.object(handoff, 'run_owned', side_effect=run) as calls:
            with self.assertRaisesRegex(handoff.SummaryError, '앱 기록.*형식') as err:
                self.app.continue_work(self.sid)
        self.assertEqual('handoff_format', err.exception.code)
        self.assertNotIn('PRIVATE', str(err.exception))
        self.assertEqual(2, calls.call_count)
        self.assertEqual([self.sid], list(self.app.sessions))

    def test_cancel_mismatch_and_access_failure_do_not_retry(self):
        for reason, side_effect in (
            ('cancelled', CancelledError()), ('timeout', subprocess.TimeoutExpired(['PRIVATE'], 90)),
            ('launch', OSError('PRIVATE')),
            ('session', lambda args, **kw: response(args, session_id='PRIVATE')),
            ('response', lambda args, **kw: response(args, num_turns=True)),
            ('response', lambda args, **kw: subprocess.CompletedProcess([], 0, b'PRIVATE {}', b'')),
            ('auth', lambda args, **kw: subprocess.CompletedProcess([], 1, b'', b'Invalid API key PRIVATE')),
            ('limit', lambda args, **kw: subprocess.CompletedProcess([], 1, b'', b'Rate limit PRIVATE'))):
            with self.subTest(reason=reason), patch.object(handoff, 'run_owned', side_effect=side_effect) as calls:
                with self.assertRaises(handoff.SummaryError) as err:
                    self.app.continue_work(self.sid)
                self.assertEqual('handoff_' + reason, err.exception.code)
                self.assertNotIn('PRIVATE', str(err.exception))
                calls.assert_called_once()
                self.assertEqual({}, self.app._handoff_jobs)
                self.assertEqual([self.sid], list(self.app.sessions))

    def test_cleared_records_do_not_cross_boundary(self):
        def run(args, **kw):
            return subprocess.CompletedProcess([], 1, b'', b'prompt is too long')
        saved = self.parent['messages'][:]
        for ack in (dict(role='user', text='/clear'),
                    dict(role='assistant', text='Claude 대화 문맥을 초기화했습니다. 이전 기록은 앱에 남습니다.')):
            self.parent['messages'] = saved + [ack]
            with patch.object(handoff, 'run_owned', side_effect=run) as calls:
                with self.assertRaises(handoff.SummaryError):
                    self.app.continue_work(self.sid)
                calls.assert_called_once()

    def test_history_changes_while_summarizing_prevent_creation(self):
        def run(args, **kw):
            if '--fork-session' in args:
                return subprocess.CompletedProcess([], 1, b'', b'No conversation found')
            self.parent['messages'][-1]['text'] = 'updated'
            return response(args)
        with patch.object(handoff, 'run_owned', side_effect=run):
            with self.assertRaisesRegex(ValueError, '변경'):
                self.app.continue_work(self.sid)
        self.assertEqual([self.sid], list(self.app.sessions))

    def test_changed_source_prevents_retry(self):
        def run(args, **kw):
            self.parent['lastRunId'] = 'changed'
            return response(args, 'invalid')
        with patch.object(handoff, 'run_owned', side_effect=run) as calls:
            with self.assertRaisesRegex(ValueError, '변경'):
                self.app.continue_work(self.sid)
            calls.assert_called_once()
        self.assertEqual([self.sid], list(self.app.sessions))
