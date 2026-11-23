#!/usr/bin/env python3
"""Delete finished Nextflow task directories once their results are safely stored.

A task directory is only removed when the write-back receipt confirms the database
commit and every output file of the task is present in the published results.
"""
import argparse
import json
import os
from pathlib import Path
import re
import shutil
import sys
import time

TASK_PREFIX = re.compile(r'[0-9a-f]{2}')
TASK_HASH = re.compile(r'[0-9a-f]{30}')
RECEIPT_ACTIONS = ('inserted', 'updated')


def task_directory(path, work_dir):
    """Return the resolved task directory, refusing anything that is not one."""
    task = Path(os.path.realpath(path))
    if (task.parent.parent != work_dir or not TASK_PREFIX.fullmatch(task.parent.name)
            or not TASK_HASH.fullmatch(task.name) or not (task / '.command.sh').is_file()):
        raise ValueError(f'Not a task directory directly below {work_dir}: {path}')
    return task


def output_path(relative):
    path = Path(relative)
    if path.is_absolute() or '..' in path.parts or not path.parts:
        raise ValueError(f'Output must be a relative path inside the task directory: {relative}')
    return path


def unpublished(task, publish_dir, outputs):
    """Return the output files of the task that are missing or incomplete in publish_dir."""
    problems = []
    for relative in outputs:
        source = task / output_path(relative)
        if not source.exists():
            problems.append(str(relative))
            continue
        files = [source] if source.is_file() else sorted(p for p in source.rglob('*') if p.is_file())
        for path in files:
            published = Path(publish_dir) / path.relative_to(task)
            if not published.is_file() or published.stat().st_size != path.stat().st_size:
                problems.append(str(path.relative_to(task)))
    return problems


def tree_size(path):
    total = 0
    for root, _directories, files in os.walk(path):
        for name in files:
            total += os.lstat(os.path.join(root, name)).st_size
    return total


def check_receipt(path):
    with open(path, encoding='utf-8') as handle:
        receipt = json.load(handle)
    if not isinstance(receipt, dict) or receipt.get('action') not in RECEIPT_ACTIONS:
        raise ValueError('Write-back receipt does not confirm a committed database write')


def clean(targets, work_dir, wait, interval=2.0):
    """Remove verified task directories. Returns (removed bytes, directories kept)."""
    removed, kept = 0, []
    deadline = time.monotonic() + wait
    for target in targets:
        task = task_directory(target['task_dir'], work_dir)
        publish_dir = target['publish_dir']
        if not Path(publish_dir).is_absolute():
            raise ValueError(f'Publish directory must be absolute: {publish_dir}')
        # Publishing can lag behind the task that produced the files.
        while True:
            problems = unpublished(task, publish_dir, target['outputs'])
            if not problems or time.monotonic() >= deadline:
                break
            time.sleep(interval)
        if problems:
            kept.append((task, problems))
            continue
        size = tree_size(task)
        shutil.rmtree(task)
        try:
            task.parent.rmdir()
        except OSError:
            pass
        removed += size
        print(f'Removed {task} ({size / 1e6:.1f} MB)')
    return removed, kept


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--work-dir', required=True, help='Nextflow work directory')
    parser.add_argument('--receipt', required=True, help='Write-back receipt confirming the commit')
    parser.add_argument('--targets', required=True,
                        help='JSON list of {task_dir, publish_dir, outputs} objects')
    parser.add_argument('--wait', type=float, default=120,
                        help='Seconds to wait for outputs to appear in the published results')
    args = parser.parse_args()
    try:
        check_receipt(args.receipt)
        targets = json.loads(args.targets)
        removed, kept = clean(targets, Path(os.path.realpath(args.work_dir)), args.wait)
    except Exception as error:
        print(f'Work directory cleanup refused: {error}', file=sys.stderr)
        return 1
    print(f'Freed {removed / 1e6:.1f} MB')
    for task, problems in kept:
        print(f'Kept {task}: not yet published: {", ".join(problems)}', file=sys.stderr)
    return 1 if kept else 0


if __name__ == '__main__':
    sys.exit(main())
