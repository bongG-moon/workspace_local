"""CLI aliases are resolved per live work connection, never by version."""
from types import SimpleNamespace
import unittest

from local_app.completions import command_aliases, complete, route_command
from local_app.recovery_handoff import current_conversation


def live(*commands, **details):
    return dict(connected=True, reported={'commands': True}, slashCommands=list(commands), **details)


def suggestions(connection, query):
    bridge = SimpleNamespace(closed=False, process=SimpleNamespace(poll=lambda: None))
    return complete({'bridge': bridge, 'connection': connection}, {'kind': 'slash', 'query': query})['items']


class CommandRoutingTests(unittest.TestCase):
    def test_old_new_and_exact_invocations_preserve_arguments(self):
        for group in (('usage', 'stats', 'cost'), ('clear', 'new', 'reset'), ('loop', 'proactive'),
                      ('changelog', 'release-notes'), ('usage-credits', 'extra-usage'),
                      ('config', 'settings'), ('doctor', 'checkup'), ('rename', 'name'),
                      ('list-agents', 'peers')):
            for name in group:
                for available in group:
                    with self.subTest(name=name, available=available):
                        args = '  한글 인자 /keep\n두 번째 줄'
                        self.assertEqual('/' + available + args, route_command('/' + name + args, live(available)))
                        self.assertEqual('/' + name, route_command('/' + name, live(*group)))

    def test_dynamic_aliases_require_unambiguous_builtin_metadata(self):
        one = {'name': 'future', 'aliases': ['previous', 'config', 'branch', '/old', 'x y', 12], 'builtin': True}
        self.assertEqual({'previous': 'future', 'old': 'future'}, command_aliases(live(one)))
        self.assertEqual('/future arg', route_command('/previous arg', live(one)))
        self.assertEqual('/old', route_command('/old', live(one, 'old')))
        for connection in [live(one, dict(one, name='other')), live(one, one), live(dict(one, builtin=False)),
                           live(one, skills=['previous']), live(one, skills=[{'name': '/previous'}])]:
            with self.assertRaises(ValueError):
                route_command('/previous', connection)

    def test_no_implicit_tool_substitution_or_assumptions_about_skills(self):
        for name, connection in [('branch', live('fork')), ('fork', live('branch')),
                                 ('simplify', live('code-review')), ('code-review', live('review')),
                                 ('cost', live({'name': 'usage', 'builtin': False})),
                                 ('cost', live('usage', skills=['usage'])),
                                 ('clear', live('new', skills=['new']))]:
            with self.subTest(name=name), self.assertRaises(ValueError):
                route_command('/' + name, connection)
        self.assertEqual('/code-review 42', route_command('/review 42', live('code-review')))
        self.assertEqual('/apps/web:deploy dev', route_command('/apps/web:deploy dev', live('apps/web:deploy')))

    def test_reject_terminal_disabled_unreported_and_obsolete_names(self):
        for connection in [None, {}, live(), live('unrelated'), dict(live('usage'), connected=False),
                           dict(live('usage'), reported={'commands': False}),
                           live('usage', terminalSlashCommands=['usage']),
                           live('usage', terminalSlashCommands=['cost']),
                           live({'name': 'cost', 'supported': False}, 'usage'),
                           live({'name': 'usage', 'supported': False}, 'usage')]:
            with self.subTest(connection=connection), self.assertRaises(ValueError):
                route_command('/cost', connection)
        for text in ['/permissions', '/allowed-tools', '/btw', '/new --help', '/clear --help', '/stats --help']:
            with self.assertRaises(ValueError):
                route_command(text, live('clear', 'usage', 'btw', 'permissions'))

    def test_fast_is_excluded_even_if_reported_or_aliased(self):
        for state in [None, live(), live('fast'), live({'name': '/FAST', 'builtin': True, 'aliases': ['speed']})]:
            for text in ['/fast', '/fast on', '/FAST OFF', '  /fast --help', '/speed']:
                with self.subTest(text=text, state=state), self.assertRaises(ValueError):
                    route_command(text, state)
            if state:
                self.assertEqual([], suggestions(state, '/fast'))
        self.assertNotIn('fast', command_aliases(live({'name':'other', 'builtin':True, 'aliases':['fast']})))
        for name in ('fast-report', 'company:fast'):
            self.assertEqual('/' + name, route_command('/' + name, live(name)))
        self.assertEqual('설명 /fast', route_command('설명 /fast', None))

    def test_terminal_alias_cannot_be_selected_as_executable(self):
        state = live('usage', terminalSlashCommands=['stats'])
        self.assertFalse(suggestions(state, '/stats')[0]['supported'])
        self.assertTrue(suggestions(state, '/cost')[0]['supported'])

    def test_all_reset_spellings_bound_recovery_and_disallow_attached_paths(self):
        for name in ('clear', 'new', 'reset'):
            command = '/' + name
            with self.assertRaisesRegex(ValueError, '첨부'):
                route_command(command, live('clear'), has_attachments=True)
            rows = [{'role': 'user', 'text': text} for text in ('이전 기록', command, '새 기록')]
            self.assertEqual(rows[-1:], current_conversation({'messages': rows}))
        self.assertEqual('/inspect', route_command('/inspect', live('inspect'), has_attachments=True))

    def test_alias_search_only_and_no_cached_permission_after_change(self):
        state = live('usage', 'clear')
        self.assertNotIn('/stats', [row['invocation'] for row in suggestions(state, '')])
        self.assertEqual('usage', suggestions(state, '/stats')[0]['aliasFor'])
        state['commandAliases'] = command_aliases(state)
        state['slashCommands'] = ['clear']
        self.assertEqual([], suggestions(state, '/stats'))
        with self.assertRaises(ValueError):
            route_command('/stats', state)

    def test_non_commands_pass_through_without_a_connection(self):
        for text in ['일반 대화', '예시 /new', '', ' / ', '/tmp/test.txt 확인', 'https://example.org', '//share/file']:
            self.assertEqual(text, route_command(text, None))
