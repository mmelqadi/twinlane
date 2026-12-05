# Offline handoff demo

From a source checkout, run:

```sh
python -B examples/demo/handoff.py
```

Requires Python 3.9+ and Git. No installed engine, model account or API key is
needed. The runner uses the repository's existing test fixture harness to
isolate the home directory, supply a synthetic meter, and invoke mock workers.
It exercises the real `run` and `result` CLI entry points.

The first case runs one read-only synthetic task. A Claude fixture reports
partial progress followed by a simulated usage limit. Twinlane tries Codex
once inside the same job, carrying the original brief and the terminal limit
result. The receipt must show both attempts in order, and the sample files
must be unchanged. In this fixture the earlier assistant note is not included
in automatic failover's brief. The second case verifies that an explicit
continuation of an interrupted job sends a retained checkpoint from Claude
to Codex. Neither route moves or resumes a vendor's native conversation.
The third case verifies that an explicit continuation of a still-running job
is refused without creating a duplicate job.

These are offline integration checks, not a live vendor interoperability or
adoption claim. State is disposable. The demo prints only synthetic results,
not raw engine logs, user configuration, or filesystem paths.
