"""Local project board. Run python -m twinlane.workflow_cli --help."""
import argparse
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import sys

from twinlane import workflow


def _connect(path, mode):
    return sqlite3.connect(Path(path).resolve().as_uri() + '?mode=' + mode, uri=True, timeout=5)


def _load(conn):
    row = conn.execute('SELECT snapshot FROM workflow_board WHERE singleton = 1').fetchone()
    if row is None:
        raise ValueError('not an initialized workflow board')
    return json.loads(row[0])


def read(path):
    with closing(_connect(path, 'ro')) as conn:
        return _load(conn)


def initialize(path):
    # Refuse to initialize in any existing file, including unrelated databases.
    # Set restrictive permissions at creation (POSIX); Windows inherits the parent ACL.
    flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, 'O_BINARY', 0)
    os.close(os.open(path, flags, 0o600))
    with closing(_connect(path, 'rw')) as conn, conn:
        conn.execute('BEGIN IMMEDIATE')
        conn.execute('CREATE TABLE workflow_board (singleton INTEGER PRIMARY KEY CHECK(singleton = 1),'
                     ' snapshot TEXT NOT NULL)')
        conn.execute('INSERT INTO workflow_board VALUES (1, ?)',
                     (json.dumps({'version': 1, 'projects': [], 'tasks': []}),))


def change(path, transform, *, now):
    """Serialize read/validate/write across independently opened connections."""
    with closing(_connect(path, 'rw')) as conn, conn:
        conn.execute('BEGIN IMMEDIATE')
        previous = _load(conn)
        workflow.inspect(previous, now=now)
        updated = transform(previous)
        workflow.inspect(updated, now=now)
        conn.execute('UPDATE workflow_board SET snapshot = ? WHERE singleton = 1',
                     (json.dumps(updated, ensure_ascii=False),))
        return updated


def _apply(snapshot, args):
    if args.action == 'handoff':
        return workflow.handoff(snapshot, task_id=args.task_id,
                                expected_revision=args.revision, expected_owner=args.expected_owner,
                                owner=args.owner, tool=args.tool, next_step=args.next_step,
                                confirmed=args.confirm, now=args.now)
    if args.action == 'add-project':
        snapshot['projects'].append({'id': args.project_id, 'title': args.title})
        return snapshot
    if args.action == 'add-task':
        snapshot['tasks'].append({'id': args.task_id, 'project_id': args.project_id,
                                  'title': args.title, 'state': 'todo', 'revision': 0})
        return snapshot
    for task in snapshot['tasks']:
        if task['id'] != args.task_id:
            continue
        if task.get('revision', 0) != args.revision:
            raise ValueError('update conflict: task revision changed')
        updates = {key: getattr(args, key) for key in
                   ('state', 'heartbeat_at', 'due_at', 'next_step', 'repo_ref', 'test_note', 'blocker')
                   if hasattr(args, key)}
        if not updates:
            raise ValueError('supply at least one field to update')
        task.update(updates, revision=args.revision + 1)
        return snapshot
    raise ValueError('unknown task ID')


def _parser():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--db', required=True, help='explicit local SQLite board file')
    commands = parser.add_subparsers(dest='action', required=True)
    commands.add_parser('init', help='initialize a new empty board')
    commands.add_parser('list', help='print the local board as JSON')
    commands.add_parser('check', help='print board notices as JSON').add_argument('--now', required=True)
    add_project = commands.add_parser('add-project')
    add_project.add_argument('project_id')
    add_project.add_argument('title')
    add_project.add_argument('--now', required=True)
    add_task = commands.add_parser('add-task')
    add_task.add_argument('project_id')
    add_task.add_argument('task_id')
    add_task.add_argument('title')
    add_task.add_argument('--now', required=True)
    update = commands.add_parser('update', argument_default=argparse.SUPPRESS)
    update.add_argument('task_id')
    update.add_argument('--revision', type=int, required=True)
    update.add_argument('--now', required=True)
    update.add_argument('--state', choices=('todo', 'active', 'blocked', 'done'))
    for flag in ('heartbeat-at', 'due-at', 'next-step', 'repo-ref', 'test-note', 'blocker'):
        update.add_argument('--' + flag)
    handoff = commands.add_parser('handoff')
    handoff.add_argument('task_id')
    handoff.add_argument('--revision', type=int, required=True)
    expected = handoff.add_mutually_exclusive_group(required=True)
    expected.add_argument('--expected-owner')
    expected.add_argument('--unassigned', dest='expected_owner', action='store_const', const=None)
    handoff.add_argument('--owner', required=True)
    handoff.add_argument('--tool', required=True)
    handoff.add_argument('--next-step', required=True)
    handoff.add_argument('--now', required=True)
    handoff.add_argument('--confirm', action='store_true')
    return parser


def main(argv=None):
    args = _parser().parse_args(argv)
    try:
        if args.action == 'init':
            initialize(args.db)
        elif args.action == 'list':
            print(json.dumps(read(args.db), indent=2))
        elif args.action == 'check':
            print(json.dumps(workflow.inspect(read(args.db), now=args.now), indent=2))
        else:
            change(args.db, lambda snapshot: _apply(snapshot, args), now=args.now)
    except (ValueError, OSError, sqlite3.Error) as exc:
        print(f'workflow: {exc}', file=sys.stderr)
        return 2
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
