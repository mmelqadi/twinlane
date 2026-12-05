# Workflow visibility

This local Python API checks a caller-provided snapshot. It does not read your
AI sessions, send messages, retain a database, or start work. The `tool` field is
just a label. Use a stable task ID when an owner or tool changes so a handoff
stays one task. You can use manual labels such as `claude-code`,
`github-copilot`, `codex`, `cursor`, `antigravity`, `gemini-code-assist`, or
`opencode`. These labels don't connect to or infer activity in those apps.

```python
from twinlane import workflow

snapshot = {
    "version": 1,
    "projects": [{"id": "docs", "title": "Documentation"}],
    "tasks": [{
        "id": "docs-1",
        "project_id": "docs",
        "title": "Review getting-started guide",
        "state": "active",
        "owner": "reviewer",
        "tool": "editor",
        "next_step": "Run the example commands",
        "heartbeat_at": "2026-01-02T09:00:00Z",
        "due_at": "2026-01-02T09:30:00Z",
    }],
}

print(workflow.inspect(snapshot, now="2026-01-02T10:00:00Z"))
# Findings: overdue and stale, sorted by project, task, and code.
```

Mark work as `todo`, `active`, `blocked`, or `done`. Completed tasks are
validated but produce no findings. Missing owners or next steps are flagged
for all unfinished tasks. Active tasks are also checked for a tool label and
heartbeat. An overdue deadline is strictly before the supplied time. A heartbeat
is stale at an hour by default; pass `stale_after_seconds` to configure it.
Timestamps require an explicit UTC offset. Duplicate task IDs are rejected,
including across projects. For a manual handoff, the same task record can
carry the new owner and tool plus a next step, optional `repo_ref`, `test_note`,
and `blocker`. A blocked task remains open without a heartbeat or active tool;
missing blocker notes are flagged separately.

## Confirm a handoff in memory

```python
updated = workflow.handoff(
    snapshot, task_id="docs-1", expected_revision=0,
    expected_owner="reviewer", owner="maintainer", tool="terminal",
    next_step="Check the example on a clean checkout", confirmed=True,
    now="2026-01-02T10:00:00Z",
)
```

The task keeps its ID, deadline, state, and notes. Its revision increases by one
and its old heartbeat is cleared. A completed task, a mismatched owner or
revision, or a missing confirmation refuses the transfer. This API does not
persist the change, sync records, or open provider sessions. For concurrent
writers, the shared store must compare the expected revision and save the
result in one transaction, or serialize handoffs. The function alone cannot
prevent simultaneous claims made against separate copies of an old snapshot.

## Use a local SQLite board

The standard-library CLI requires an explicit path. It never looks for a
board in your home directory. Use only a trusted database in a private directory
outside any repository, on a local filesystem. Do not put it on a synced folder
or network share. It is not a cross-machine sync service or an authorization
system for AI accounts. New databases are created with owner-only permissions
on POSIX; on Windows they inherit the private directory's ACL. Protect the
SQLite journal and any backups the same way.

Keep all workflow command output private, including `list`, `check`, task
IDs, and error messages. It is separate from and not protected by any
`board --share` output sanitization. Store only task metadata and short
operator notes, not credentials, customer data, or AI transcripts. No
tools are launched.

```text
python -m twinlane.workflow_cli --db board.sqlite init
python -m twinlane.workflow_cli --db board.sqlite add-project docs Documentation --now 2026-01-02T10:00:00Z
python -m twinlane.workflow_cli --db board.sqlite add-task docs docs-1 "Review the guide" --now 2026-01-02T10:00:00Z
python -m twinlane.workflow_cli --db board.sqlite list
python -m twinlane.workflow_cli --db board.sqlite handoff docs-1 --unassigned --revision 0 --owner reviewer --tool editor --next-step "Read the guide" --now 2026-01-02T10:00:00Z --confirm
python -m twinlane.workflow_cli --db board.sqlite update docs-1 --revision 1 --state active --heartbeat-at 2026-01-02T10:00:00Z --now 2026-01-02T10:00:00Z
python -m twinlane.workflow_cli --db board.sqlite check --now 2026-01-02T10:00:00Z
```

Use `list` to read the latest revision (and owner) before a change. For
assigned tasks, use `--expected-owner` instead of `--unassigned`. SQLite
serializes changes so two commands attempting to take the same task at
the same revision do not both succeed. A failed change does not advance
the revision. `check` reports notices without changing task state.
