"""CLI-help drift must not discard old app history or weaken summary isolation."""
import copy
import json
import subprocess
import unittest
from unittest.mock import patch

from local_app import recovery_handoff as recovery
from local_app import task_handoff
from local_app.owned_process import CancelledError
from tests import test_workspace_recovery_handoff as fixture


class HistorySummaryCompatibilityTests(unittest.TestCase):
    # Reuse the isolated app fixture without inheriting or collecting its tests.
    setUp = fixture.RecoveryHandoffTests.setUp
    open_app = fixture.RecoveryHandoffTests.open_app
    wait = fixture.RecoveryHandoffTests.wait
    preview = fixture.RecoveryHandoffTests.preview

    def summarize(self, info):
        text, _, _ = recovery._messages(self.item)
        import threading
        result = task_handoff.summarize_history(
            self.app.command, info, self.target, text, None, threading.Event(), str(self.config))
        call = json.loads((self.config / 'summary-calls.jsonl').read_text(encoding='utf-8').splitlines()[-1])
        return result, call

    def assert_isolated(self, args):
        for value in ('--safe-mode', '--no-session-persistence', '--strict-mcp-config',
                      '--tools=', '--disable-slash-commands', '--no-chrome'):
            self.assertIn(value, args)
        self.assertTrue(any(value in args for value in ('--disallowedTools=*', '--disallowed-tools=*')))
        self.assertEqual('1', args[args.index('--max-turns') + 1])
        self.assertTrue(any(value.startswith('--session-id=') for value in args))
        self.assertFalse(any(value.startswith('--resume') or value == '--fork-session' for value in args))

    def test_documented_aliases_are_selected_from_public_help(self):
        for print_option, denied_option in (('-p', '--disallowed-tools'), ('--print', '--disallowedTools')):
            with self.subTest(print_option=print_option, denied_option=denied_option):
                info = {'help': f'Options:\n  {print_option} <prompt>\n  {denied_option} <tools...>\n'}
                summary, call = self.summarize(info)
                self.assertIn('합계를 검증', summary)
                self.assertIn(print_option, call['args'])
                self.assertIn(denied_option + '=*', call['args'])
                self.assert_isolated(call['args'])

    def test_lookalike_option_names_do_not_select_an_alias(self):
        for help_text in ('--disallowed-tools-extra --print-extra',
                          '--not-disallowed-tools --not-p',
                          'prefix--disallowed-tools prefix-p'):
            with self.subTest(help_text=help_text):
                _, call = self.summarize({'help': help_text})
                self.assertIn('--disallowedTools=*', call['args'])
                self.assertIn('--print', call['args'])
                self.assertNotIn('--disallowed-tools=*', call['args'])
                self.assertNotIn('-p', call['args'])
                self.assert_isolated(call['args'])

    def test_missing_help_is_not_unsupported_and_all_guards_are_sent(self):
        for info in ({}, {'help': ''}, {'help': None}, {'help': [], 'version': '9.0.0 (Claude Code)'}):
            with self.subTest(info=info):
                summary, call = self.summarize(info)
                self.assertIn('합계를 검증', summary)
                self.assert_isolated(call['args'])

    def test_old_record_metadata_and_missing_native_file_do_not_affect_current_summary(self):
        self.item['messages'][0].update(createdAt=1, claudeVersion='1.0.0')
        self.item['messages'][1].update(createdAt=2, claudeVersion='1.0.0')
        before = copy.deepcopy(self.item)
        self.assertFalse(self.config.exists())
        result = self.preview()
        self.assertEqual('claude', result['summaryMethod'])
        call = json.loads((self.config / 'summary-calls.jsonl').read_text(encoding='utf-8').splitlines()[0])
        self.assert_isolated(call['args'])
        self.assertNotIn(self.native, str(call['args']))
        self.assertEqual(before, self.item)
        self.assertEqual([self.sid], list(self.app.sessions))

    def test_unsupported_cli_prepares_a_labeled_bounded_redacted_excerpt_once(self):
        token = 'sk-ant-' + 'A' * 48
        self.item['messages'] = [
            {'role': 'user', 'text': '첫 요청 password="local-secret" ' + token},
            {'role': 'assistant', 'text': '완료했다고 이전 답변에 적었지만 실제 파일 확인은 필요합니다.'},
            *[{'role': 'user', 'text': f'최근 요청 {n}: ' + '검토할 내용 ' * 1200} for n in range(25)],
        ]
        # Place credentials in a message that survives both the input byte cap
        # and excerpt selection; absence from discarded history proves nothing.
        self.item['messages'][-1]['text'] = (
            '최근 요청 24: password="local-secret" ' + token + ' 검토할 내용 ' * 1200)
        before = copy.deepcopy(self.item)
        unavailable = subprocess.CompletedProcess([], 1, b'', b"error: unknown option '--safe-mode'")
        with patch.object(task_handoff, 'run_owned', return_value=unavailable) as run:
            result = self.preview()
        run.assert_called_once()
        self.assert_isolated(run.call_args.args[0])
        self.assertEqual('app-excerpt', result['summaryMethod'])
        self.assertIn('발췌', result['summary'])
        self.assertLessEqual(len(result['summary']), task_handoff.MAX_NOTE)
        self.assertNotIn(token, result['summary'])
        self.assertNotIn('local-secret', result['summary'])
        self.assertIn('[인증 정보 숨김]', result['summary'])
        self.assertIn('최근 요청 24', result['summary'])
        self.assertNotIn('### 진행한 일', result['summary'])
        self.assertNotIn('### 결정 사항', result['summary'])
        self.assertEqual(before, self.item)
        self.assertEqual([self.sid], list(self.app.sessions))
        self.assertEqual({}, self.app._handoff_jobs)

    def test_direct_excerpt_redacts_a_credential_crossing_the_text_cutoff(self):
        token = 'sk-ant-' + 'B' * 48
        raw = json.dumps({'messages': [
            {'role': 'user', 'text': '내용 ' * 140 + token + ' 다음 확인 내용 ' * 100},
        ]}, ensure_ascii=False)
        summary = task_handoff.history_excerpt(raw)
        self.assertIn('[인증 정보 숨김]', summary)
        self.assertNotIn('sk-ant-', summary)
        self.assertNotIn('B' * 8, summary)
        self.assertIn('[일부 생략]', summary)
        self.assertLessEqual(len(summary), task_handoff.MAX_NOTE)

    def test_excerpt_fallback_requires_confirmation_and_survives_restart_and_first_request(self):
        before = copy.deepcopy(self.item)
        displayed = self.app.public(self.item)['messages']
        with patch.object(task_handoff, 'summarize_history',
                          side_effect=task_handoff.HistorySummaryUnavailable('unsupported')) as summarize:
            draft = self.preview()
        summarize.assert_called_once()
        self.assertEqual([self.sid], list(self.app.sessions))
        self.assertEqual(before, self.item)
        child = recovery.commit(self.app, self.sid, draft['confirmationToken'])['session']
        sid = child['id']
        self.assertIsNone(child['sessionId'])
        self.assertEqual([], child['messages'])
        self.assertEqual('app-excerpt', self.app.get(sid)['handoff']['summaryMethod'])
        self.app.close()
        self.app = self.open_app()
        self.item = self.app.get(self.sid)
        with patch.object(task_handoff, 'summarize_history', side_effect=AssertionError('duplicate summary')):
            repeated = self.preview()
        self.assertEqual('app-excerpt', repeated['summaryMethod'])
        self.assertEqual(draft['summary'], repeated['summary'])
        self.assertEqual(sid, recovery.commit(self.app, self.sid, repeated['confirmationToken'])['session']['id'])
        self.app.send(sid, '남은 일을 확인해 주세요.', [])
        self.wait(lambda: self.app.get(sid)['state'] == 'done')
        native = self.app.get(sid)['sessionId']
        self.assertNotEqual(self.native, native)
        self.app.send(sid, '다음 요청입니다.', [])
        self.wait(lambda: self.app.get(sid)['state'] == 'done')
        rows = [json.loads(row) for row in (self.config / (native + '.jsonl')).read_text(encoding='utf-8').splitlines()]
        self.assertEqual(2, len(rows))
        self.assertIn(draft['summary'], rows[0]['prompt'])
        self.assertEqual('다음 요청입니다.', rows[1]['prompt'])
        self.assertEqual(self.native, self.item['sessionId'])
        # Reloading legacy records adds stable IDs, without changing the original content or folder isolation.
        self.assertEqual([dict(row, entryId=shown['entryId']) for row, shown in
                          zip(before['messages'], displayed, strict=True)], self.item['messages'])

    def test_cancel_without_flag_does_not_become_a_successful_excerpt(self):
        before = copy.deepcopy(self.item)
        with patch.object(task_handoff, 'run_owned', side_effect=CancelledError()):
            with patch.object(task_handoff, 'history_excerpt') as fallback:
                with self.assertRaises((ValueError, CancelledError)):
                    self.preview()
        fallback.assert_not_called()
        self.assertEqual({}, self.app._handoff_jobs)
        self.assertEqual({}, self.app._recovery_handoff_previews)
        self.assertEqual(before, self.item)

    def test_source_changed_during_unavailable_summary_cannot_create_excerpt_preview(self):
        def unavailable(*args, **kwargs):
            self.item['messages'].append({'role': 'user', 'text': '새롭게 변경한 요청'})
            raise task_handoff.HistorySummaryUnavailable('unsupported')
        with patch.object(task_handoff, 'summarize_history', side_effect=unavailable):
            with self.assertRaisesRegex(ValueError, '바뀌었어요'):
                self.preview()
        self.assertEqual({}, self.app._handoff_jobs)
        self.assertEqual({}, self.app._recovery_handoff_previews)
        self.assertEqual([self.sid], list(self.app.sessions))


if __name__ == '__main__':
    unittest.main()
