import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / 'bin/cleanup_workdirs.py'
spec = importlib.util.spec_from_file_location('cleanup_workdirs', SCRIPT)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)

HASH = 'a' * 30


class CleanupTests(unittest.TestCase):
    def setUp(self):
        self._directory = tempfile.TemporaryDirectory()
        self.addCleanup(self._directory.cleanup)
        root = Path(os.path.realpath(self._directory.name))
        self.work = root / 'work'
        self.published = root / 'results' / 'hela' / 'run1'
        self.task = self.work / 'ab' / HASH
        (self.task / 'maxquant' / 'txt').mkdir(parents=True)
        (self.task / '.command.sh').write_text('#!/bin/bash\n')
        (self.task / 'maxquant' / 'txt' / 'evidence.txt').write_text('evidence')
        (self.task / 'maxquant' / 'maxquant.log').write_text('log')
        self.published.mkdir(parents=True)
        self.receipt = root / 'qc_writeback.json'
        self.receipt.write_text(json.dumps({'action': 'inserted'}))

    def publish(self):
        (self.published / 'maxquant' / 'txt').mkdir(parents=True)
        (self.published / 'maxquant' / 'txt' / 'evidence.txt').write_text('evidence')
        (self.published / 'maxquant' / 'maxquant.log').write_text('log')

    def target(self, **changes):
        return {'task_dir': str(self.task), 'publish_dir': str(self.published),
                'outputs': ['maxquant/txt', 'maxquant/maxquant.log'], **changes}

    def test_published_task_directory_is_removed_with_empty_parent(self):
        self.publish()
        removed, kept = module.clean([self.target()], self.work, wait=0)
        self.assertEqual(kept, [])
        self.assertEqual(removed, len('evidence') + len('log') + len('#!/bin/bash\n'))
        self.assertFalse(self.task.exists())
        self.assertFalse(self.task.parent.exists())

    def test_unpublished_outputs_keep_the_directory(self):
        removed, kept = module.clean([self.target()], self.work, wait=0)
        self.assertEqual(removed, 0)
        self.assertTrue(self.task.exists())
        self.assertEqual(kept[0][0], self.task)
        self.assertIn('maxquant/txt/evidence.txt', kept[0][1])

    def test_incomplete_published_file_keeps_the_directory(self):
        self.publish()
        (self.published / 'maxquant' / 'txt' / 'evidence.txt').write_text('evid')
        _removed, kept = module.clean([self.target()], self.work, wait=0)
        self.assertEqual(kept[0][1], ['maxquant/txt/evidence.txt'])
        self.assertTrue((self.task / 'maxquant' / 'txt' / 'evidence.txt').exists())

    def test_missing_task_output_keeps_the_directory(self):
        self.publish()
        _removed, kept = module.clean([self.target(outputs=['maxquant/other'])], self.work, wait=0)
        self.assertEqual(kept[0][1], ['maxquant/other'])
        self.assertTrue(self.task.exists())

    def test_only_verified_targets_are_removed(self):
        self.publish()
        other = self.work / 'cd' / ('b' * 30)
        other.mkdir(parents=True)
        (other / '.command.sh').write_text('')
        (other / 'result.json').write_text('{}')
        removed, kept = module.clean(
            [self.target(), {'task_dir': str(other), 'publish_dir': str(self.published),
                             'outputs': ['result.json']}], self.work, wait=0)
        self.assertFalse(self.task.exists())
        self.assertTrue(other.exists())
        self.assertEqual([task for task, _ in kept], [other])

    def test_refuses_paths_that_are_not_task_directories(self):
        self.publish()
        for path in (self.work, self.work / 'ab', self.task / 'maxquant', self.task.parent / 'zz',
                     self.work.parent, Path('/')):
            with self.subTest(path=path), self.assertRaises(ValueError):
                module.task_directory(path, self.work)
        elsewhere = Path(self._directory.name) / 'other' / 'ab' / HASH
        elsewhere.mkdir(parents=True)
        (elsewhere / '.command.sh').write_text('')
        with self.assertRaises(ValueError):
            module.task_directory(elsewhere, self.work)
        self.assertTrue(self.task.exists())

    def test_refuses_directory_without_command_script(self):
        (self.task / '.command.sh').unlink()
        with self.assertRaises(ValueError):
            module.task_directory(self.task, self.work)

    def test_refuses_outputs_outside_the_task_directory(self):
        for output in ('/etc', '../ab', 'maxquant/../..', ''):
            with self.subTest(output=output), self.assertRaises(ValueError):
                module.unpublished(self.task, self.published, [output])

    def test_receipt_must_confirm_commit(self):
        module.check_receipt(self.receipt)
        for content in ('{"action": "failed"}', '[]', '{}'):
            self.receipt.write_text(content)
            with self.subTest(content=content), self.assertRaises(ValueError):
                module.check_receipt(self.receipt)

    def run_cli(self, targets):
        return subprocess.run(
            [sys.executable, str(SCRIPT), '--work-dir', str(self.work), '--receipt', str(self.receipt),
             '--targets', json.dumps(targets), '--wait', '0'], capture_output=True, text=True)

    def test_cli_success_and_failure_exit_codes(self):
        result = self.run_cli([self.target()])
        self.assertEqual(result.returncode, 1)
        self.assertTrue(self.task.exists())
        self.assertIn('not yet published', result.stderr)
        self.publish()
        result = self.run_cli([self.target()])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('Freed', result.stdout)
        self.assertFalse(self.task.exists())

    def test_cli_refuses_unconfirmed_receipt(self):
        self.publish()
        self.receipt.write_text('{}')
        result = self.run_cli([self.target()])
        self.assertEqual(result.returncode, 1)
        self.assertTrue(self.task.exists())


if __name__ == '__main__':
    unittest.main()
