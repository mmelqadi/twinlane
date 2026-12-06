import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
import stat
import subprocess
from types import SimpleNamespace
import sys
import tempfile
import unittest
from unittest.mock import patch

from twinlane import share


class ShareBoardTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.jobs = self.root / 'home' / 'jobs'
        self.now = datetime(2026, 1, 1, tzinfo=timezone.utc)

    def put(self, name, file, **values):
        path = self.jobs / name / file
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(values), encoding='utf-8')
        return path

    def snapshot(self):
        return share.collect(self.jobs, self.now)

    def test_terminal_precedence_age_bands_and_allowlist(self):
        marker = 'PRIVATE_SYNTHETIC_SENTINEL'
        self.put(marker, 'status.json', status='running', updated_at=self.now.isoformat())
        self.put(marker, 'result.json', status='done', ended_at='2025-12-31T00:00:00Z',
                 path=marker, args=[marker], error=marker)
        self.put('a', 'status.json', status='running', updated_at=self.now.isoformat())
        self.put('b', 'status.json', status='queued',
                 updated_at=(self.now - timedelta(hours=1)).isoformat())
        self.put('c', 'status.json', status='failed', updated_at=marker)
        self.put('d', 'status.json', status=marker)
        obj = self.snapshot()
        self.assertEqual(list(obj['record_age'].values()), [1, 1, 1, 1])
        self.assertEqual(obj['recorded_states']['done'], 1)
        self.assertEqual(obj['recorded_states']['running'], 1)
        self.assertEqual(obj['input_issues']['malformed'], 1)
        self.assertNotIn(marker, json.dumps(obj))

    def test_damage_and_caps_have_distinct_counts(self):
        self.put('oversize', 'result.json', status='done', extra='x' * share.MAX_BYTES)
        self.put('malformed', 'status.json', status='queued').write_bytes(b'not json')
        (self.jobs / 'missing').mkdir()
        self.assertEqual(self.snapshot()['input_issues'],
                         {'missing': 1, 'malformed': 2, 'unavailable': 0})
        with patch.object(share, 'MAX_ENTRIES', 2):
            obj = self.snapshot()
        self.assertEqual(obj['scan'], 'capped')
        self.assertEqual(obj['entries_seen'], 2)
        self.assertIsNone(obj['recorded_states'])
        self.assertIsNone(obj['record_age'])
        self.assertIsNone(obj['input_issues'])

    def test_symlink_record_and_symlink_directory_skipped(self):
        reference = self.root / 'reference'
        reference.mkdir()
        (reference / 'status.json').write_text('{"status":"done"}', encoding='utf-8')
        self.jobs.mkdir(parents=True)
        (self.jobs / 'plain').mkdir()
        try:
            (self.jobs / 'linked_job').symlink_to(reference, target_is_directory=True)
            (self.jobs / 'plain' / 'status.json').symlink_to(reference / 'status.json')
        except (OSError, NotImplementedError):
            self.skipTest('creating symlinks is unavailable')
        obj = self.snapshot()
        self.assertEqual(obj['input_issues']['unavailable'], 2)
        self.assertEqual(sum(obj['recorded_states'].values()), 0)

    def test_hardlinked_file_is_not_read(self):
        original = self.root / 'record.json'
        original.write_text('{"status":"done"}', encoding='utf-8')
        folder = self.jobs / 'sample'
        folder.mkdir(parents=True)
        try:
            os.link(original, folder / 'result.json')
        except (OSError, NotImplementedError):
            self.skipTest('creating hardlinks is unavailable')
        self.assertEqual(self.snapshot()['input_issues']['unavailable'], 1)

    def test_ineligible_root_is_rejected_before_lstat(self):
        with patch.object(share, '_local_root', return_value=False), patch.object(
                Path, 'lstat', side_effect=AssertionError('read outside state')):
            self.assertEqual(self.snapshot()['scan'], 'unavailable')

    def test_symlink_ancestor_is_not_scanned(self):
        actual = self.root / 'actual'
        target = actual / 'home' / 'jobs'
        target.mkdir(parents=True)
        alias = self.root / 'alias'
        try:
            alias.symlink_to(actual, target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest('creating symlinks is unavailable')
        out = share.collect(alias / 'home' / 'jobs', self.now)
        self.assertEqual(out['scan'], 'unavailable')
        self.assertEqual(out['entries_seen'], 0)

    def test_windows_reparse_metadata_is_unavailable(self):
        meta = SimpleNamespace(st_mode=stat.S_IFDIR, st_file_attributes=share._REPARSE)
        self.assertFalse(share._safe_type(meta, stat.S_ISDIR))
        meta = SimpleNamespace(st_mode=stat.S_IFREG, st_file_attributes=share._REPARSE)
        self.assertFalse(share._safe_type(meta, stat.S_ISREG))

    def test_cli_on_absent_state_is_read_only(self):
        env = dict(os.environ, TWINLANE_HOME=str(self.jobs.parent))
        command = [sys.executable, '-B', '-m', 'twinlane', 'board', '--share']
        result = subprocess.run(command, env=env, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, '')
        self.assertEqual(json.loads(result.stdout)['scan'], 'missing')
        self.assertFalse(self.jobs.parent.exists())
        invalid = subprocess.run(command + ['--all'], env=env, capture_output=True, text=True)
        self.assertEqual(invalid.returncode, 2)
        self.assertEqual(invalid.stdout, '')
        self.assertFalse(self.jobs.parent.exists())

    def test_cli_on_synthetic_state_only_prints_allowlisted_values(self):
        marker = 'PRIVATE_SYNTHETIC_SENTINEL'
        record = self.put(marker, 'result.json', status='done', ended_at='2025-01-01T00:00:00Z',
                          private_data=marker)
        before = record.read_bytes()
        env = dict(os.environ, TWINLANE_HOME=str(self.jobs.parent))
        command = [sys.executable, '-B', '-m', 'twinlane', 'board', '--share']
        result = subprocess.run(command, env=env, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)['recorded_states']['done'], 1)
        self.assertNotIn(marker, result.stdout)
        self.assertEqual(result.stderr, '')
        self.assertEqual(record.read_bytes(), before)
        invalid = subprocess.run(command + [marker], env=env, capture_output=True, text=True)
        self.assertEqual(invalid.returncode, 2)
        self.assertEqual(invalid.stdout, '')
        self.assertNotIn(marker, invalid.stderr)
        restricted = command[:-1]
        for arg in ('--s', '--sha', '--shar', '--share=' + marker):
            with self.subTest(argument=arg):
                invalid = subprocess.run(restricted + [arg, marker], env=env,
                                         capture_output=True, text=True)
                self.assertEqual(invalid.returncode, 2)
                self.assertEqual(invalid.stdout, '')
                self.assertNotIn(marker, invalid.stderr)


if __name__ == '__main__':
    unittest.main()
