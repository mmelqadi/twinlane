"""Local aggregate support output. Never pass through recorded strings."""
import json
import os
import stat
from datetime import datetime, timezone
from pathlib import Path

from . import __version__, common

MAX_ENTRIES = 1000
MAX_BYTES = 65536
STATES = ('queued', 'running', 'orphaned', 'unknown', 'done', 'failed',
          'timeout', 'limit_hit', 'refused', 'stopped', 'lost', 'interrupted')
AGES = ('under_hour', 'under_day', 'stale', 'unknown')
INPUT_ISSUES = ('missing', 'malformed', 'unavailable')
_REPARSE = getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0x400)


def _safe_type(info, predicate):
    return predicate(info.st_mode) and not (
        getattr(info, 'st_file_attributes', 0) & _REPARSE
    )


def _local_root(path):
    if os.name != 'nt':
        return True
    # Reject UNC, device/extended paths, mapped network drives and removable volumes.
    if len(path.drive) != 2 or not path.drive[0].isascii() or not path.drive[0].isalpha():
        return False
    import ctypes
    return ctypes.windll.kernel32.GetDriveTypeW(ctypes.c_wchar_p(path.anchor)) == 3


def _check_tree(path):
    if '..' in path.parts:
        return 'unavailable'
    absolute = path.absolute()
    if not _local_root(absolute):
        return 'unavailable'
    try:
        for directory in (*reversed(absolute.parents), absolute):
            if not _safe_type(directory.lstat(), stat.S_ISDIR):
                return 'unavailable'
    except FileNotFoundError:
        return 'missing'
    except OSError:
        return 'unavailable'
    return 'complete'


def _load(path):
    try:
        before = path.lstat()
        if not _safe_type(before, stat.S_ISREG) or before.st_nlink != 1:
            return None, 'unavailable'
        if before.st_size > MAX_BYTES:
            return None, 'malformed'
        fd = os.open(path, os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0)
                     | getattr(os, 'O_NONBLOCK', 0) | getattr(os, 'O_BINARY', 0))
        with os.fdopen(fd, 'rb') as stream:
            opened = os.fstat(stream.fileno())
            if (not _safe_type(opened, stat.S_ISREG) or opened.st_nlink != 1
                    or not os.path.samestat(before, opened)):
                return None, 'unavailable'
            data = stream.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES:
            return None, 'malformed'
        obj = json.loads(data.decode('utf-8'))
    except FileNotFoundError:
        return None, 'missing'
    except OSError:
        return None, 'unavailable'
    except (ValueError, RecursionError):
        return None, 'malformed'
    if not isinstance(obj, dict):
        return None, 'malformed'
    return obj, None


def _age(value, now):
    if not isinstance(value, str) or not 19 <= len(value) <= 40:
        return 'unknown'
    try:
        timestamp = datetime.fromisoformat(value[:-1] + '+00:00' if value.endswith('Z') else value)
        if timestamp.tzinfo is None:
            return 'unknown'
        seconds = (now - timestamp).total_seconds()
    except (ValueError, OverflowError):
        return 'unknown'
    if seconds < 0:
        return 'unknown'
    return 'under_hour' if seconds < 3600 else 'under_day' if seconds < 86400 else 'stale'


def collect(jobs=None, now=None):
    """Summarize bounded persisted job state, not live process health."""
    jobs = Path(common.JOBS if jobs is None else jobs)
    now = datetime.now(timezone.utc) if now is None else now
    counts = dict.fromkeys(STATES, 0)
    ages = dict.fromkeys(AGES, 0)
    issues = dict.fromkeys(INPUT_ISSUES, 0)
    out = {'schema_version': 1, 'twinlane_version': __version__,
           'scan': 'complete', 'entries_seen': 0, 'recorded_states': counts,
           'record_age': ages, 'input_issues': issues}
    out['scan'] = _check_tree(jobs)
    if out['scan'] != 'complete':
        return out
    try:
        with os.scandir(jobs) as entries:
            for entry in entries:
                if out['entries_seen'] == MAX_ENTRIES:
                    out['scan'] = 'capped'
                    break
                out['entries_seen'] += 1
                try:
                    if not _safe_type(entry.stat(follow_symlinks=False), stat.S_ISDIR):
                        issues['unavailable'] += 1
                        continue
                except OSError:
                    issues['unavailable'] += 1
                    continue
                job_dir = jobs / entry.name
                obj, issue = _load(job_dir / 'result.json')
                date_key = 'ended_at'
                if issue == 'missing':
                    obj, issue = _load(job_dir / 'status.json')
                    date_key = 'updated_at'
                if issue:
                    issues[issue] += 1
                    continue
                value = obj.get('status')
                if not isinstance(value, str) or value not in STATES:
                    issues['malformed'] += 1
                    continue
                counts[value] += 1
                ages[_age(obj.get(date_key), now)] += 1
    except OSError:
        out['scan'] = 'unavailable'
    if out['scan'] != 'complete':
        out.update(recorded_states=None, record_age=None, input_issues=None)
    return out
