"""Read-only health checks for a caller-provided workflow snapshot.

Schema v1 is a mapping with projects and tasks arrays:
projects: id (stable), title (display).
tasks: id (globally unique), project_id, title, state (todo/active/blocked/done),
       owner, tool, next_step, heartbeat_at, due_at, repo_ref, test_note, blocker.
The last eight fields are optional strings; tool is a neutral display label,
not an executable name. Each task optionally has a nonnegative integer revision
(default 0). Times are ISO 8601 offsets; naive times are rejected.
No native sessions, provider credentials, or automatic actions are involved.
"""
from copy import deepcopy
from datetime import datetime, timedelta, timezone


_STATES = {'todo', 'active', 'blocked', 'done'}


def _time(value, field):
    if not isinstance(value, str) or 'T' not in value:
        raise ValueError(f'{field}: expected an ISO 8601 timestamp with an offset')
    try:
        timestamp = datetime.fromisoformat(value.replace('Z', '+00:00'))
        if timestamp.utcoffset() is None:
            raise ValueError('timestamp lacks an offset')
        return timestamp.astimezone(timezone.utc)
    except (ValueError, OverflowError) as exc:
        raise ValueError(f'{field}: expected an ISO 8601 timestamp with an offset') from exc


def _text(row, key, where, optional=False):
    value = row.get(key)
    if value is None and optional:
        return None
    if not isinstance(value, str) or not value or value.strip() != value:
        raise ValueError(f'{where}.{key}: expected nonempty text with no outer whitespace')
    return value


def _records(snapshot, field):
    records = snapshot.get(field)
    if not isinstance(records, list):
        raise ValueError(f'{field}: expected an array')
    result = {}
    for index, row in enumerate(records):
        where = f'{field}[{index}]'
        if not isinstance(row, dict):
            raise ValueError(f'{where}: expected an object')
        identifier = _text(row, 'id', where)
        if identifier in result:
            raise ValueError(f'{where}.id: duplicate {field} ID')
        _text(row, 'title', where)
        result[identifier] = (row, where)
    return result


def _revision(row, where):
    value = row.get('revision', 0)
    if type(value) is not int or value < 0:
        raise ValueError(f'{where}.revision: expected a nonnegative integer')
    return value


def inspect(snapshot, *, now, stale_after_seconds=3600):
    """Return schema v1 findings sorted by project ID, task ID, and code.

    All rows are validated, even completed tasks. Overdue means due strictly
    before now; stale means active heartbeat age at least the chosen threshold.
    A missing active heartbeat is reported separately; done tasks never alert.
    Unknown fields are ignored. The supplied snapshot is not changed.
    """
    if not isinstance(snapshot, dict) or type(snapshot.get('version')) is not int or snapshot['version'] != 1:
        raise ValueError('expected workflow snapshot version 1')
    if type(stale_after_seconds) is not int or not 1 <= stale_after_seconds <= 31_536_000:
        raise ValueError('stale_after_seconds: expected an integer from 1 to 31536000')
    current = _time(now, 'now')
    stale_after = timedelta(seconds=stale_after_seconds)
    projects = _records(snapshot, 'projects')
    findings = []
    for identifier, (row, where) in _records(snapshot, 'tasks').items():
        _revision(row, where)
        project = _text(row, 'project_id', where)
        if project not in projects:
            raise ValueError(f'{where}.project_id: unknown project')
        state = _text(row, 'state', where)
        if state not in _STATES:
            raise ValueError(f'{where}.state: expected todo, active, blocked, or done')
        owner, tool, next_step = (_text(row, field, where, optional=True)
                                  for field in ('owner', 'tool', 'next_step'))
        blocker = _text(row, 'blocker', where, optional=True)
        for field in ('repo_ref', 'test_note'):
            _text(row, field, where, optional=True)
        heartbeat, due = (None if row.get(field) is None else _time(row[field], f'{where}.{field}')
                          for field in ('heartbeat_at', 'due_at'))
        if state == 'done':
            continue
        codes = []
        if owner is None:
            codes.append('unassigned')
        if next_step is None:
            codes.append('missing_next_step')
        if state == 'blocked':
            codes.append('blocked')
            if blocker is None:
                codes.append('missing_blocker')
        if due is not None and due < current:
            codes.append('overdue')
        if state == 'active':
            if tool is None:
                codes.append('missing_tool')
            if heartbeat is None:
                codes.append('missing_heartbeat')
            elif heartbeat > current:
                codes.append('future_heartbeat')
            elif current - heartbeat >= stale_after:
                codes.append('stale')
        findings.extend({'project_id': project, 'task_id': identifier, 'code': code}
                        for code in codes)
    return {'version': 1, 'findings': sorted(
        findings, key=lambda row: (row['project_id'], row['task_id'], row['code']))}


def handoff(snapshot, *, task_id, expected_revision, expected_owner,
            owner, tool, next_step, confirmed, now):
    """Return a new snapshot after a confirmed handoff of one unfinished task.

    Pass the latest snapshot at the time of transfer. This pure function does
    not persist anything; a shared store must check the expected revision and
    save the result atomically (or serialize writers). Replaying against the
    updated snapshot fails, but independent callers on the same old snapshot
    cannot know about each other. The new owner must record a new heartbeat.
    """
    if confirmed is not True:
        raise ValueError('handoff requires explicit confirmation')
    inspect(snapshot, now=now)  # validate even unrelated rows before proposing a change
    proposed = {'task_id': task_id, 'expected_owner': expected_owner, 'owner': owner,
                'tool': tool, 'next_step': next_step, 'revision': expected_revision}
    for field in ('task_id', 'owner', 'tool', 'next_step'):
        _text(proposed, field, 'handoff')
    _text(proposed, 'expected_owner', 'handoff', optional=True)
    _revision(proposed, 'expected')
    updated = deepcopy(snapshot)
    for row in updated['tasks']:
        if row['id'] != task_id:
            continue
        if row['state'] == 'done':
            raise ValueError('cannot hand off a completed task')
        if _revision(row, 'task') != expected_revision or row.get('owner') != expected_owner:
            raise ValueError('handoff conflict: task revision or owner changed')
        row.update(owner=owner, tool=tool, next_step=next_step,
                   heartbeat_at=None, revision=expected_revision + 1)
        return updated
    raise ValueError('unknown task ID')
