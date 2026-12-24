"""Foreground delegation and native background ownership must stay independent."""
import unittest
from unittest.mock import patch

from local_app.background_tasks import (
    BackgroundTaskRegistry, completion_unread, normalize_snapshot, terminal_transitions,
)


def block(identifier, name='Agent', **inputs):
    return {'type': 'tool_use', 'name': name, 'id': identifier, 'input': inputs}


def event(subtype, task='task', **values):
    return {'type': 'system', 'subtype': subtype, 'task_id': task, **values}


class AgentActivityTests(unittest.TestCase):
    def setUp(self):
        self.now = 10.
        self.updates = []
        self.registry = BackgroundTaskRegistry(self.updates.append, clock=lambda: self.now,
                                               generation='connection')

    def agents(self):
        return self.registry.snapshot().get('agents', [])

    def launch(self, identifier, *, background=False):
        self.registry.request(block(identifier, description='검토', subagent_type='Explore',
                                    prompt='PRIVATE', run_in_background=background), 'run')
        self.registry.handle(event('task_started', 'task-' + identifier, run_id='native-' + identifier,
                                   tool_use_id=identifier, task_type='local_agent',
                                   is_backgrounded=background), run_id='run')

    def test_parallel_agents_share_one_turn_but_keep_their_own_evidence(self):
        self.launch('a')
        self.launch('b')
        self.assertFalse(self.registry.active)
        self.assertEqual([], self.registry.snapshot()['tasks'])
        self.registry.request(block('c', description='검토', run_in_background=True), 'run')
        # The initial background snapshot may be ahead of the explicit tool receipt.
        self.registry.handle(event('background_tasks_changed', tasks=[
            {'task_id': 'task-c', 'run_id': 'native-c', 'task_type': 'local_agent'}]))
        self.assertEqual(3, len(self.agents()))
        self.registry.handle(event('task_started', 'task-c', task_type='local_agent', run_id='native-c',
                                   tool_use_id='c', is_backgrounded=True), run_id='run')
        self.registry.result({'tool_use_id': 'c'}, {'status': 'async_launched', 'agentId': 'task-c'})
        self.assertEqual(['a','b','c'], [a['toolUseId'] for a in self.agents()])
        self.assertEqual(['foreground', 'foreground', 'background'], [a['mode'] for a in self.agents()])
        self.assertTrue(self.registry.active)
        for i, identifier in enumerate('abc'):
            self.now += .1
            progress = event('task_progress', 'task-' + identifier, last_tool_name='Read')
            if i == 0:
                self.registry.handle(progress)
            self.registry.request(block('read-' + identifier, 'Read', file_path='PRIVATE/' + identifier + '.csv'),
                                  'another-run', parent=identifier)
            self.registry.handle(progress)
        before = self.registry.snapshot()
        self.registry.handle(event('task_updated', 'task-a', patch={'status': 'completed'}))
        self.registry.handle(event('task_notification', 'task-a', status='completed'))
        self.registry.result({'tool_use_id': 'a', 'content': 'PRIVATE'},
                             {'agentId': 'task-a', 'status': 'completed', 'output': 'PRIVATE'})
        self.registry.result({'tool_use_id': 'b', 'is_error': True}, None)
        self.registry.finish_turn('run')
        self.assertEqual(['completed','error','running'], [a['state'] for a in self.agents()])
        self.assertEqual(['run'] * 3, [a['runId'] for a in self.agents()])
        for agent in self.agents():
            self.assertEqual(1, len(agent['activities']))
            self.assertIn(agent['toolUseId'] + '.csv', agent['activities'][0]['label'])
        self.assertNotIn('PRIVATE', repr(self.updates))
        self.assertEqual([], list(terminal_transitions(before, self.registry.snapshot())))
        self.registry.handle(event('task_notification', 'task-c', status='completed'))
        self.assertEqual(['task-c'], [r['taskId'] for r in terminal_transitions(before, self.registry.snapshot())])
        self.assertTrue(all(a['finishedAt'] >= a['startedAt'] for a in self.agents()))
        self.assertFalse(self.registry.active)

    def test_foreground_promotion_does_not_move_to_newer_turn(self):
        self.launch('a')
        self.registry.handle(event('task_updated', 'task-a', patch={'is_backgrounded': True}), run_id='later')
        self.registry.finish_turn('run', cancelled=True)
        self.registry.result({'tool_use_id': 'a'}, None)
        self.registry.request(block('file', 'Read', file_path='report.csv'), None, parent='a')
        only, = self.agents()
        self.assertEqual(('background', 'run', 'running'), (only['mode'], only['runId'], only['state']))
        self.assertTrue(only['activities'])
        self.registry.handle(event('task_notification', 'task-a', status='stopped'))
        self.assertEqual('cancelled', self.agents()[0]['state'])

    def test_sparse_snapshot_before_promotion_keeps_the_agent_and_receipt_together(self):
        self.launch('a')
        self.registry.handle(event('background_tasks_changed', tasks=[
            {'task_id': 'task-a', 'task_type': 'local_agent'}]))
        before = self.registry.snapshot()
        self.registry.handle(event('task_updated', 'task-a', patch={'is_backgrounded': True}), run_id='later')
        self.assertEqual(before, self.registry.snapshot())
        agent, = before['agents']
        task, = before['tasks']
        self.assertEqual('background', agent['mode'])
        for field, value in [('runId', 'run'), ('toolUseId', 'a'), ('nativeRunId', 'native-a')]:
            self.assertEqual(value, task[field])
            self.assertEqual(value, agent[field])
        self.registry.handle(event('task_notification', 'task-a', status='completed', run_id='native-a'))
        self.assertEqual('completed', self.agents()[0]['state'])
        self.assertEqual(['run'], [r['runId'] for r in terminal_transitions(before, self.registry.snapshot())])

    def test_snapshot_for_reused_task_id_never_inherits_an_earlier_owner(self):
        self.launch('a')
        self.registry.handle(event('background_tasks_changed', tasks=[
            {'task_id': 'task-a', 'task_type': 'local_agent', 'run_id': 'native-z'}]))
        task, = self.registry.snapshot()['tasks']
        self.assertIsNone(task['runId'])
        self.assertIsNone(task['toolUseId'])
        self.assertEqual('native-z', task['nativeRunId'])

    def test_legacy_agent_without_native_task_events_does_not_hold_connection(self):
        self.registry.request(block('fg', 'Task'), None)
        self.registry.attribute_tools(['fg'], 'owned')
        self.registry.result({'tool_use_id': 'fg'}, None)
        self.registry.request(block('cancel'), 'other')
        self.registry.request(block('no-result'), 'owned')
        self.registry.finish_turn('owned')
        self.assertEqual(['completed','running','unknown'], [a['state'] for a in self.agents()])
        self.registry.finish_turn('other', cancelled=True)
        self.assertEqual('cancelled', self.agents()[1]['state'])
        self.assertEqual('owned', self.agents()[0]['runId'])
        self.assertEqual([], self.registry.snapshot()['tasks'])
        self.assertFalse(self.registry.active)

    def test_task_only_legacy_agent_and_stale_native_id(self):
        self.registry.handle(event('task_started', task_type='local_agent', subagent_type='Explore',
                                   run_id='native1'), run_id='run1')
        self.registry.handle(event('task_notification', status='failed', run_id='native1'))
        self.assertEqual('error', self.agents()[0]['state'])
        self.assertEqual('Explore', self.agents()[0]['agentType'])
        self.registry.handle(event('task_started', task_type='local_agent', run_id='native2'), run_id='run2')
        before = self.registry.snapshot()
        self.registry.handle(event('task_started', task_type='local_agent', run_id='native1'), run_id='run1')
        self.registry.handle(event('task_notification', status='completed', run_id='native1'))
        self.registry.handle(event('task_notification', status='completed', run_id='native2', isReplay=True))
        self.registry.handle(event('task_started', 'ignored', task_type='local_agent', ambient=True))
        self.registry.handle(event('task_progress', last_tool_name='Read', run_id='native1'))
        self.assertEqual(before, self.registry.snapshot())
        self.registry.handle(event('task_notification', status='completed', run_id='native2'))
        only, = self.agents()
        self.assertEqual(('run2', 'completed'), (only['runId'], only['state']))
        self.registry.handle(event('task_started', task_type='local_agent', run_id='native2'), run_id='run3')
        self.registry.handle(event('task_updated', patch={'is_backgrounded': True}, run_id='native2'))
        self.assertFalse(self.registry.active)
        self.assertEqual([], self.registry.snapshot()['tasks'])

    def test_async_reuse_rejects_old_task_updates_and_unmatched_parents(self):
        self.launch('old', background=True)
        self.registry.handle(event('task_notification', 'task-old', status='completed'))
        self.registry.request(block('fresh', run_in_background=True), 'later')
        self.registry.handle(event('task_started', 'task-old', task_type='local_agent',
                                   tool_use_id='fresh', run_id='native-z', is_backgrounded=True), run_id='later')
        before = self.registry.snapshot()
        self.registry.handle(event('task_updated', 'task-old', run_id='native-old', patch={'status':'failed'}))
        self.registry.handle(event('task_progress', 'task-old', tool_use_id='old', last_tool_name='Bash'))
        self.registry.handle(event('task_notification', 'task-old', tool_use_id='old', status='failed'))
        self.registry.handle(event('task_started', 'task-old', task_type='local_agent', is_backgrounded=True,
                                   tool_use_id='old', run_id='native-old'), run_id='later')
        self.registry.handle(event('task_notification', 'orphan', status='completed'))
        for parent in ('old', 'missing', 'task-old'):
            self.registry.request(block('nested-' + parent, 'Agent', description='ORPHAN'), None, parent=parent)
        self.assertEqual(before, self.registry.snapshot())
        self.assertNotIn('ORPHAN', repr(self.registry.tools))
        self.registry.handle(event('task_notification', 'task-old', run_id='native-z', status='completed'))
        only, = self.agents()
        self.assertEqual(('later','fresh','completed'), (only['runId'],only['toolUseId'],only['state']))

    def test_idle_children_require_explicit_live_owner_and_exclude_paths_prompts_and_commands(self):
        self.registry.handle(event('task_started', task_type='local_agent', is_backgrounded=True,
                                   tool_use_id='agent', description='검토'), run_id='original')
        self.registry.request(block('sh', 'Bash', command='SECRET', description='SECRET'), None, parent='agent')
        self.now += 1
        self.registry.request(block('file', 'Read', file_path=r'C:\SECRET\ship.csv'), 'new', parent='agent')
        self.now += 1
        self.registry.request(block('search', 'Grep', path=r'\\SECRET\share\orders', pattern='SECRET'),
                              None, parent='agent')
        only, = self.agents()
        self.assertEqual('original',only['runId'])
        self.assertEqual(['명령 실행','ship.csv 자료 읽기','orders 내용 검색'],
                         [a['label'] for a in only['activities']])
        self.registry.handle(event('task_notification', status='completed'))
        self.registry.request(block('late', 'Agent', description='SECRET'), 'new', parent='agent')
        self.assertNotIn('SECRET', repr((self.registry.tools,self.updates)))
        self.assertNotIn('share', repr(self.updates))
        self.assertNotIn('late', self.registry.tools)

    def test_snapshot_does_not_end_foreground_or_promote_an_unlaunched_agent(self):
        self.launch('a')
        self.launch('b', background=True)
        self.registry.handle(event('background_tasks_changed', tasks=[]))
        self.assertEqual(['running','unknown'], [a['state'] for a in self.agents()])
        self.registry.handle(event('background_tasks_changed', tasks=[
            {'task_id': 'task-b', 'task_type': 'local_agent', 'run_id': 'native-b'}]))
        self.assertEqual(['running','running'], [a['state'] for a in self.agents()])
        self.registry.handle(event('task_notification','task-a',tool_use_id='b',status='failed'))
        self.assertEqual('running', self.agents()[0]['state'])
        self.registry.handle(event('task_notification','task-a',tool_use_id='a',status='completed'))
        self.assertEqual('completed', self.agents()[0]['state'])
        self.assertEqual(['task-b'], [b['taskId'] for b in self.registry.snapshot()['tasks']])

    def test_ambiguous_or_skipped_launch_never_appears_as_success(self):
        for key in ('missing', 'staged', 'cancelled'):
            self.registry.request(block(key, run_in_background=True), 'run')
        self.assertEqual([], self.agents())
        self.registry.result({'tool_use_id':'missing'}, {'status':'async_launched'})
        self.registry.result({'tool_use_id':'staged'}, {'status':'completed'}, metadata={'non_execution_kind':'staged'})
        self.registry.result({'tool_use_id':'cancelled'}, {'cancelled': True})
        self.assertEqual(['unknown','unknown','cancelled'], [a['state'] for a in self.agents()])
        self.assertEqual([], self.registry.snapshot()['tasks'])
        self.assertFalse(self.registry.active)

    def test_native_parent_without_tool_id_owns_nested_work_during_a_later_request(self):
        self.launch('a', background=True)
        self.registry.handle(event('task_started', 'child', task_type='local_agent', run_id='native-child',
                                   parent_task_id='task-a', is_backgrounded=True), run_id='later')
        self.registry.handle(event('task_started', 'nested', task_type='local_agent', run_id='native-nested',
                                   parent_task_id='child', is_backgrounded=False), run_id='later')
        self.registry.handle(event('task_updated', 'nested', patch={'is_backgrounded': True}), run_id='later')
        before = self.registry.snapshot()
        for key in ('tasks', 'agents'):
            self.assertEqual({'task-a':'run', 'child':'run', 'nested':'run'},
                             {item['taskId']:item['runId'] for item in before[key]})
        self.registry.handle(event('task_notification', 'child', status='completed'))
        self.assertEqual(['run'], [r['runId'] for r in terminal_transitions(before, self.registry.snapshot())])

    def test_sparse_native_snapshot_can_identify_the_parent_after_the_initial_snapshot(self):
        self.launch('a', background=True)
        parent = {'task_id':'task-a', 'task_type':'local_agent', 'run_id':'native-a'}
        child = {'task_id':'child', 'task_type':'local_agent', 'run_id':'native-child'}
        self.registry.handle(event('background_tasks_changed', tasks=[child, parent]), run_id='later')
        self.assertIsNone(self.agents()[-1]['runId'])
        self.registry.handle(event('background_tasks_changed', tasks=[
            {**child, 'parent_task_id':'task-a'}, parent]), run_id='later')
        self.assertEqual('run', self.agents()[-1]['runId'])
        self.assertEqual('run', self.registry.snapshot()['tasks'][-1]['runId'])

    def test_snapshot_does_not_take_a_superseded_parent_even_if_child_is_first(self):
        self.launch('a', background=True)
        self.registry.handle(event('background_tasks_changed', tasks=[
            {'task_id':'child', 'task_type':'local_agent', 'parent_task_id':'task-a'},
            {'task_id':'task-a', 'task_type':'local_agent', 'run_id':'native-z'}]), run_id='later')
        for key in ('tasks', 'agents'):
            self.assertIsNone(next(item for item in self.registry.snapshot()[key] if item['taskId']=='child')['runId'])

    def test_nested_command_keeps_matching_tool_and_parent_without_adding_an_agent(self):
        self.launch('a', background=True)
        self.registry.request(block('cmd', 'Bash', run_in_background=True), 'later', parent='a')
        self.registry.handle(event('task_started', 'nested', task_type='local_bash', tool_use_id='cmd',
                                   parent_task_id='task-a', is_backgrounded=True), run_id='later')
        command = self.registry.snapshot()['tasks'][-1]
        self.assertEqual(('run','cmd'), (command['runId'],command['toolUseId']))
        self.assertEqual(1, len(self.agents()))

    def test_parent_conflict_disconnect_and_orphan_promotion_never_inherit_current_turn(self):
        self.launch('a', background=True)
        self.registry.request(block('other', run_in_background=True), 'later')
        self.registry.handle(event('task_started', 'conflict', task_type='local_agent', tool_use_id='other',
                                   parent_task_id='task-a', is_backgrounded=True), run_id='later')
        self.assertIsNone(self.registry.snapshot()['tasks'][-1]['runId'])
        self.assertIsNone(self.registry.snapshot()['tasks'][-1]['toolUseId'])
        self.registry.disconnect()
        self.registry = BackgroundTaskRegistry(self.updates.append, generation='replacement')
        self.registry.handle(event('task_started', 'orphan', task_type='local_agent',
                                   parent_task_id='task-a', is_backgrounded=False), run_id='later')
        self.registry.handle(event('task_updated', 'orphan', patch={'is_backgrounded': True}), run_id='later')
        self.assertIsNone(self.agents()[-1]['runId'])
        self.assertIsNone(self.registry.snapshot()['tasks'][-1]['runId'])

    def test_child_of_active_workflow_only_belongs_to_its_current_turn(self):
        self.registry.request(block('workflow', 'Workflow'), 'run')
        self.registry.request(block('agent'), 'run', parent='workflow')
        self.registry.request(block('orphan'), None, parent='workflow')
        self.registry.request(block('wrong'), 'other', parent='workflow')
        self.registry.result({'tool_use_id': 'workflow'}, {})
        self.registry.request(block('late'), 'run', parent='workflow')
        self.assertEqual(['agent'], [agent['toolUseId'] for agent in self.agents()])

    def test_generic_progress_tail_does_not_displace_specific_child_file(self):
        self.launch('a')
        self.registry.request(block('read','Read',file_path='values.csv'), 'run', parent='a')
        before = self.registry.snapshot()
        for name in ('', 'unknown', 'none', None):
            self.now += 2
            self.registry.handle(event('task_progress', 'task-a', last_tool_name=name))
        self.assertEqual(before, self.registry.snapshot())
        self.registry.handle(event('task_started','bg',task_type='local_agent', is_backgrounded=True,
                                   subagent_type='general-purpose'), run_id='run')
        self.assertEqual('general-purpose', self.agents()[-1]['agentType'])

    def test_history_projection_excludes_sensitive_fields_and_is_immutable_to_consumers(self):
        self.launch('a')
        self.registry.request(block('shell', 'Bash', command='PRIVATE', description='token=PRIVATE'),
                              'run', parent='a')
        snapshot = self.registry.snapshot()
        row = snapshot['agents'][0]
        row.update(prompt='PRIVATE', agentType='bearer PRIVATE', summary='PRIVATE',
                   completionReceipt={'id': 'a' * 64, 'seen': False})
        row['activities'][0].update(label='token=PRIVATE', command='PRIVATE')
        self.assertNotIn('PRIVATE', repr(self.registry.snapshot()))
        snapshot['agents'] += [None, {}, {**row, 'state': []}]
        offline = normalize_snapshot(snapshot, disconnected=True)
        self.assertNotIn('PRIVATE', repr(offline))
        self.assertNotIn('completionReceipt', repr(offline))
        self.assertEqual(0, sum(completion_unread(offline).values()))
        self.assertEqual(['unknown'], [a['state'] for a in offline['agents']])
        self.registry.disconnect()
        self.assertEqual('unknown', self.agents()[0]['state'])
        self.registry.request(block('late'), 'later')
        self.assertEqual(1, len(self.agents()))

    def test_burst_bounded_for_child_tools_and_terminal_rows(self):
        with patch('local_app.background_tasks.MAX_TOOLS', 8), patch('local_app.background_tasks.MAX_AGENTS', 3):
            self.launch('a')
            before = len(self.updates)
            for i in range(1000):
                self.registry.request(block('read-' + str(i), 'Read', file_path=str(i)+'.csv'), 'run', parent='a')
            self.assertEqual(1, len(self.updates)-before)
            self.assertEqual(8, len(self.registry.tools))
            self.registry.result({'tool_use_id':'a'}, {'status':'completed', 'agentId':'task-a'})
            actions = self.agents()[0]['activities']
            self.assertEqual(3, len(actions))
            self.assertIn('999.csv', actions[-1]['label'])
            self.launch('waiting')
            for i in range(10):
                name = 'next-' + str(i)
                self.registry.request(block(name), 'run')
                self.registry.result({'tool_use_id': name}, {'status': 'completed'})
            self.assertEqual(3, len(self.agents()))
            self.assertEqual('waiting', self.agents()[0]['toolUseId'])
            self.assertEqual('running', self.agents()[0]['state'])
