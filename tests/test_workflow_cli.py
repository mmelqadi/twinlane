import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
from threading import Barrier
import unittest

from twinlane import workflow, workflow_cli


NOW = '2026-01-02T10:00:00Z'


class WorkflowCLI(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='twinlane-workflow-test-')
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / ('board ? #.sqlite3' if sys.platform != 'win32' else 'board #.sqlite3')

    def cli(self, *args, code=0):
        result = subprocess.run([sys.executable, '-B', '-m', 'twinlane.workflow_cli',
                                 '--db', str(self.path), *args], capture_output=True, text=True,
                                timeout=12)
        self.assertEqual(result.returncode, code, result)
        return result

    def create(self):
        self.cli('init')
        self.cli('add-project', 'p1', 'Demo', '--now', NOW)
        self.cli('add-task', 'p1', 't1', 'Show examples', '--now', NOW)

    def test_cli_end_to_end_and_rejected_changes_do_not_commit(self):
        self.cli('list', code=2)
        self.assertFalse(self.path.exists())
        self.create()
        self.cli('init', code=2)
        self.cli('add-task', 'p1', 't1', 'Duplicate', '--now', NOW, code=2)
        args = ('handoff', 't1', '--unassigned', '--revision', '0', '--owner', 'reviewer',
                '--tool', 'editor', '--next-step', 'Read examples', '--now', NOW)
        self.cli(*args, code=2)
        self.cli(*args, '--confirm')
        self.cli(*args, '--confirm', code=2)
        self.cli('update', 't1', '--revision', '0', '--state', 'done', '--now', NOW, code=2)
        self.cli('update', 't1', '--revision', '1', '--state', 'blocked', '--blocker',
                 'Needs decision', '--now', NOW)
        task = json.loads(self.cli('list').stdout)['tasks'][0]
        self.assertEqual((task['id'], task['owner'], task['revision']), ('t1', 'reviewer', 2))
        findings = json.loads(self.cli('check', '--now', NOW).stdout)['findings']
        self.assertEqual([r['code'] for r in findings], ['blocked'])

    def test_init_does_not_touch_an_existing_file(self):
        self.path.write_bytes(b'synthetic existing contents')
        self.cli('init', code=2)
        self.assertEqual(self.path.read_bytes(), b'synthetic existing contents')

    @unittest.skipUnless(os.name == 'posix', 'Windows files inherit their parent ACL')
    def test_init_does_not_grant_group_or_public_permissions(self):
        self.cli('init')
        mode = stat.S_IMODE(self.path.stat().st_mode)
        self.assertEqual(mode & 0o077, 0)

    def test_concurrent_claimants_get_only_one_success(self):
        import concurrent.futures

        self.create()
        barrier = Barrier(2)

        def claim(owner):
            def transfer(value):
                return workflow.handoff(value, task_id='t1', expected_owner=None,
                                        expected_revision=0, owner=owner, tool='terminal',
                                        next_step='Check the board', confirmed=True, now=NOW)
            barrier.wait(timeout=5)
            try:
                workflow_cli.change(self.path, transfer, now=NOW)
            except ValueError as exc:
                self.assertIn('conflict', str(exc))
                return False
            return True

        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            results = dict(zip(('a', 'b'), pool.map(claim, ('a', 'b'))))
        self.assertEqual(sum(results.values()), 1)
        task = workflow_cli.read(self.path)['tasks'][0]
        self.assertTrue(results[task['owner']])
        self.assertEqual(task['revision'], 1)


if __name__ == '__main__':
    unittest.main()
