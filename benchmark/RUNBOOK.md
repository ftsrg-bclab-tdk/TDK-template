# Long-running measurements

Use this procedure when a full measurement runs longer than you can watch it. The
[benchmark README](README.md) already covers warm-up, repeated samples,
source/runtime identity, new output paths and the smoke/full modes. This page
covers what keeps a multi-hour run alive and what lets you trust and resume it.
The benchmark component ships none of the tooling below. The commands are advice
to adapt to your workload and machine.

## Keep the run alive past logout

A process started from a terminal dies with that terminal's session. `nohup` and
`setsid` do not help when the session itself is stopped: on systemd machines, the
login session's cgroup takes every child down with it, detached or not. This is
also what happens when an agent harness or remote editor restarts.

On a Linux machine with a systemd user manager, start the driver as its own unit:

```sh
systemd-run --user --unit=bench-full --collect --same-dir ./full-run.sh
systemctl --user status bench-full
journalctl --user -u bench-full
```

This is environment-specific. Whether the user manager survives logout depends on
lingering (`loginctl enable-linger "$USER"`), which some machines do not allow.
WSL, containers and macOS behave differently. Without systemd, `tmux` keeps a run
alive across an SSH disconnect, but not across a stopped login session. Test the
choice with a short run that you log out of before you trust it with a long one.

A harness's background-task watcher is not supervision. It can stop with the
session it belongs to, and then a dead run goes unnoticed. Check on the run by
reading its state log, described below.

## Prevent overlapping runs

Two measurements on one machine compete for CPU, memory and cache, and both sets
of timings become invalid. Take a lock at the start of the driver and exit if
another run holds it (`flock -n`, shown in the example below). The lock is
released when the driver exits, including when it is killed.

## Record START, END and the exit code

Append one line per step to a state log before and after the step runs:

```text
2026-11-04T14:02:11+01:00 START seed1
2026-11-04T14:55:40+01:00 END seed1 rc=0
```

A `START` without a matching `END` means the run was killed from outside, for
example by a logout or a reboot. An `END` with a nonzero `rc` means the step itself
failed. A results file alone cannot tell the two apart. Record the real exit code;
never force `rc=0` on a step you consider informational, because that hides its
failures. Count a step as successful only when it exited 0 and its result file
reports `"outcome": "pass"`.

## Keep an append-only command journal

Before each step runs, append the exact command, the time and `git rev-parse HEAD`
to a journal file. Never edit earlier lines. The journal shows what was run against
which source, including attempts that died, and it is the record you consult when a
result looks wrong weeks later.

## Resume from verified results only

After an interruption, rerun the driver. It should skip a step only when that
step's result file exists and verifies, and run every other step. Key the result
path on everything that changes the measurement: the commit, the mode and the
parameters. A key without the commit silently reuses rows from older code. For a
new code version, use a fresh checkout or worktree rather than the old results
directory.

`run.py` refuses to overwrite an existing output. If a result file exists but does
not verify, the driver should stop rather than guess. Inspect that file and move it
aside by hand before resuming. After a resume, read the state log to confirm that
finished steps were skipped and not measured twice.

## Example driver

This sketch combines the steps above for the supplied `run.py`. Save it as
`benchmark/full-run.sh`, make it executable, and adapt the step list. The state
log, journal and lock live in the ignored `results/` directory next to the
evidence, so do not delete `results/` to rerun a check while a long run is in
progress.

```bash
#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p results
exec 9>results/full.lock
flock -n 9 || { echo "Another measurement holds results/full.lock" >&2; exit 1; }
commit=$(git rev-parse HEAD)
verified() { python3 -c 'import json, sys; sys.exit(json.load(open(sys.argv[1]))["outcome"] != "pass")' "$1"; }
for seed in 1 2 3; do
  out="results/full-$commit-seed$seed.json"
  if [ -e "$out" ]; then
    if verified "$out"; then
      echo "$(date -Is) SKIP seed$seed verified" >> results/state.log
      continue
    fi
    echo "$out exists but does not verify; inspect it and move it aside" >&2
    exit 1
  fi
  cmd=(python3 run.py --mode full --seed "$seed" --output "$out")
  echo "$(date -Is) $commit ${cmd[*]}" >> results/commands.log
  echo "$(date -Is) START seed$seed" >> results/state.log
  rc=0
  "${cmd[@]}" || rc=$?
  echo "$(date -Is) END seed$seed rc=$rc" >> results/state.log
  [ "$rc" -eq 0 ] || exit "$rc"
done
```

Commit, publish and paper updates stay manual. Run them after you have read the
state log and the result files.
