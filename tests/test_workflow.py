import copy
import unittest

from twinlane import workflow


NOW = '2026-01-02T10:00:00Z'


def task(id='t1', **changes):
    return {'id': id, 'project_id': 'p1', 'title': 'Prepare sample',
            'state': 'active', 'owner': 'reviewer', 'tool': 'editor',
            'next_step': 'Check sample', 'heartbeat_at': '2026-01-02T09:45:00Z',
            'due_at': NOW, **changes}


def snapshot(*tasks):
    return {'version': 1, 'projects': [{'id': 'p1', 'title': 'Demo'}], 'tasks': list(tasks)}


class Workflow(unittest.TestCase):
    def test_health_uses_explicit_time_and_does_not_modify_input(self):
        value = snapshot(task(), task('t2', heartbeat_at='2026-01-02T11:45:00+02:00', tool='terminal'))
        saved = copy.deepcopy(value)
        self.assertEqual(workflow.inspect(value, now=NOW), {'version': 1, 'findings': []})
        self.assertEqual(value, saved)

    def test_exact_stale_and_deadline_boundaries(self):
        result = workflow.inspect(snapshot(task(heartbeat_at='2026-01-02T11:00:00+02:00'),
                                          task('t2', due_at='2026-01-02T09:59:59.999999Z')),
                                  now=NOW)
        self.assertEqual([(r['task_id'], r['code']) for r in result['findings']],
                         [('t1', 'stale'), ('t2', 'overdue')])

    def test_flags_missing_and_future_data_in_stable_order(self):
        rows = [task('z', heartbeat_at='2026-01-02T10:01:00Z', next_step=None),
                task('a', owner=None, tool=None, next_step=None, heartbeat_at=None),
                task('b', state='blocked', owner=None, heartbeat_at=None),
                task('d', state='done', owner=None, next_step=None, tool=None,
                     heartbeat_at=None, due_at='2026-01-01T00:00:00Z')]
        result = workflow.inspect(snapshot(*rows), now=NOW)
        self.assertEqual(result, workflow.inspect(snapshot(*reversed(rows)), now=NOW))
        self.assertEqual([(r['task_id'], r['code']) for r in result['findings']], [
            ('a', 'missing_heartbeat'), ('a', 'missing_next_step'),
            ('a', 'missing_tool'), ('a', 'unassigned'),
            ('b', 'blocked'), ('b', 'missing_blocker'), ('b', 'unassigned'),
            ('z', 'future_heartbeat'), ('z', 'missing_next_step')])

    def test_blocked_task_remains_open_without_an_active_tool(self):
        result = workflow.inspect(snapshot(task(state='blocked', tool=None, heartbeat_at=None,
                                                blocker='Awaiting review', repo_ref='example/topic',
                                                test_note='Offline tests passed')), now=NOW)
        self.assertEqual(result['findings'], [{'project_id': 'p1', 'task_id': 't1', 'code': 'blocked'}])

    def test_rejects_duplicates_across_projects_and_invalid_ownership(self):
        value = snapshot(task(), task(project_id='p2'))
        value['projects'].append({'id': 'p2', 'title': 'Second'})
        with self.assertRaisesRegex(ValueError, 'duplicate tasks ID'):
            workflow.inspect(value, now=NOW)
        with self.assertRaisesRegex(ValueError, 'unknown project'):
            workflow.inspect(snapshot(task(project_id='p2')), now=NOW)
        value = snapshot()
        value['projects'] *= 2
        with self.assertRaisesRegex(ValueError, 'duplicate projects ID'):
            workflow.inspect(value, now=NOW)

    def transfer(self, value, **changes):
        args = {'task_id': 't1', 'expected_revision': 0, 'expected_owner': 'reviewer',
                'owner': 'maintainer', 'tool': 'cursor', 'next_step': 'Review the diff',
                'confirmed': True, 'now': NOW, **changes}
        return workflow.handoff(value, **args)

    def test_confirmed_handoff_preserves_identity_and_resets_heartbeat(self):
        old = snapshot(task(), task('t2'))
        updated = self.transfer(old)
        self.assertEqual(updated['tasks'][1], old['tasks'][1])
        self.assertEqual(updated['tasks'][0], task(owner='maintainer', tool='cursor',
                         next_step='Review the diff', heartbeat_at=None, revision=1))
        self.assertEqual(old, snapshot(task(), task('t2')))
        self.assertEqual(workflow.inspect(updated, now=NOW)['findings'],
                         [{'project_id': 'p1', 'task_id': 't1', 'code': 'missing_heartbeat'}])

    def test_no_second_claim_using_old_revision_or_wrong_owner(self):
        updated = self.transfer(snapshot(task()))
        for revision, owner in ((0, 'reviewer'), (1, 'reviewer'), (0, 'maintainer')):
            with self.subTest(revision=revision, owner=owner), self.assertRaisesRegex(ValueError, 'conflict'):
                self.transfer(updated, expected_revision=revision, expected_owner=owner, tool='codex')
        resumed = self.transfer(updated, expected_revision=1, expected_owner='maintainer', tool='codex')
        self.assertEqual(resumed['tasks'][0]['revision'], 2)
        self.assertEqual(resumed['tasks'][0]['tool'], 'codex')

    def test_refuses_completed_unconfirmed_or_invalid_handoffs(self):
        for value, options, error in (
            (snapshot(task(state='done')), {}, 'completed'),
            (snapshot(task()), {'confirmed': 1}, 'confirmation'),
            (snapshot(task()), {'task_id': 'unknown'}, 'unknown task'),
            (snapshot(task()), {'next_step': ''}, 'next_step'),
            (snapshot(task()), {'expected_revision': True}, 'revision'),
            (snapshot(task(revision=-1)), {}, 'revision'),
        ):
            with self.subTest(error=error), self.assertRaisesRegex(ValueError, error):
                self.transfer(value, **options)

    def test_handoff_preserves_a_blocked_state_and_its_reason(self):
        old = snapshot(task(state='blocked', blocker='Waiting for a decision', owner=None))
        updated = self.transfer(old, expected_owner=None)
        self.assertEqual(updated['tasks'][0]['blocker'], 'Waiting for a decision')
        self.assertEqual(workflow.inspect(updated, now=NOW)['findings'][0]['code'], 'blocked')

    def test_rejects_invalid_schema_and_timestamps_even_for_done_tasks(self):
        for value in ([], {'version': True}, {'version': 2}, {'version': 1, 'projects': []}):
            with self.subTest(value=value), self.assertRaises(ValueError):
                workflow.inspect(value, now=NOW)
        for value in ('2026-01-02T10:00:00', 'bad', 17, '2026-01-02Z'):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, 'ISO 8601'):
                workflow.inspect(snapshot(task(state='done', heartbeat_at=value)), now=NOW)
        with self.assertRaisesRegex(ValueError, 'stale_after_seconds'):
            workflow.inspect(snapshot(), now=NOW, stale_after_seconds=False)
        with self.assertRaisesRegex(ValueError, 'state'):
            workflow.inspect(snapshot(task(state='launched')), now=NOW)


if __name__ == '__main__':
    unittest.main()
