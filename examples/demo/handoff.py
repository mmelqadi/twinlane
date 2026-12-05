"""Exercise a real Twinlane handoff with disposable state and fake engines only."""
from __future__ import annotations

from contextlib import redirect_stderr, redirect_stdout
import io
import json
import os
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / 'tests'), str(ROOT)]

# Imports test_support before Twinlane: no user's policy, vendor home or routes.
from test_jobs import ContinueLostJob, JobsBase  # noqa: E402
from twinlane.cli import main as twinlane  # noqa: E402


class PublicCli:
    def cli(self, command, *args):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = twinlane([command, *args])
        return rc, out.getvalue(), err.getvalue()

class HandoffDemo(PublicCli, JobsBase):
    def test_one_job_continues_after_a_limit(self):
        folder = Path(self.work)
        (folder / 'notes.txt').write_text('Synthetic fixture only.\n', encoding='utf-8')
        before = {p.name: p.read_bytes() for p in folder.iterdir()}
        Path(self.brief).write_text(
            'Review a sample text file and report the remaining check.\n'
            'ECHO: sample rows checked; validate summary next\n', encoding='utf-8')
        os.environ['FAKE_LIMIT'] = '1'
        os.environ['FAKE_CODEX_FINAL'] = 'Remaining check: sample summary validated.\n'
        rc, _, _ = self.cli('run', '--brief', self.brief, '--cd', self.work, '--kind', 'intel')
        self.assertEqual(rc, 0, 'offline run did not complete')
        job = self.only_job()
        rc, out, _ = self.cli('result', job, '--json')
        self.assertEqual(rc, 0, 'offline result command failed')
        receipt = json.loads(out)
        self.assertEqual(receipt['status'], 'done')
        self.assertEqual(receipt['failover'], {'from': 'claude', 'to': 'codex', 'reason': 'limit_hit'})
        attempts = [(a['engine'], a['status']) for a in receipt['attempts']]
        self.assertEqual(attempts, [('claude', 'limit_hit'), ('codex', 'done')])
        seen = self.read_json_file(self.codex_argv_out)
        self.assertIn('sample rows checked; validate summary next', seen['brief_head'])
        self.assertIn('stopped at its usage limit', seen['brief_head'])
        self.assertNotIn('--resume', seen['argv'])
        self.assertNotIn('--write', seen['argv'])
        self.assertNotIn('--allow-credits', seen['argv'])
        self.assertIn('sample summary validated', Path(receipt['final_path']).read_text(encoding='utf-8'))
        self.assertEqual({p.name: p.read_bytes() for p in folder.iterdir()}, before)
        # Print only known synthetic facts; never dump engine logs, argv or absolute paths.
        print('One job: Claude fixture hit its limit; Codex fixture completed the remaining check.')
        print('The second attempt received the original brief and the limit result. No native chat was resumed.')
        print('The fixture workspace was unchanged; no model calls or charges.')


class RecoveryDemo(PublicCli, ContinueLostJob):
    def test_explicit_recovery_carries_prior_progress(self):
        progress = 'Synthetic checkpoint: sample rows checked; validate summary next'
        jid = self.prior('claude', files={'events.jsonl': self.claude_events('demo-claude', progress)})
        Path(self.brief).write_text('Continue the sample task.\n', encoding='utf-8')
        rc, _, _ = self.cli('run', '--brief', self.brief, '--continue-job', jid, '--engine', 'codex')
        self.assertEqual(rc, 0, 'offline continuation did not complete')
        seen = self.read_json_file(self.codex_argv_out)
        self.assertIn(progress, seen['brief_head'])
        self.assertNotIn('--resume', seen['argv'])
        print('Explicit recovery carried the stopped Claude fixture\'s checkpoint to Codex.')


if __name__ == '__main__':
    sys.dont_write_bytecode = True
    suite = unittest.TestSuite([
        HandoffDemo('test_one_job_continues_after_a_limit'),
        RecoveryDemo('test_explicit_recovery_carries_prior_progress'),
        RecoveryDemo('test_live_running_prior_is_refused'),
    ])
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    if result.wasSuccessful():
        print('Duplicate continuation of a still-running job was refused.')
    sys.exit(0 if result.wasSuccessful() else 1)
