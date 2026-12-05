# Execution modes

Step 31's concurrent modes have a source implementation and are undergoing
private validation. Production continues to use the existing Single runner.
Installed-runtime, recovery, dashboard and live benchmark acceptance must pass
before the additional modes are released. The current evidence and remaining
gates are in [the approved plan](steps/31-async-execution.md).

## Queues and ownership

There are two queues: **Companies → Job openings**. CSV/XLSX files are import
inputs, not queued workers or permanent parent entities. Companies merge by
canonical identity; overlapping imports during active work coalesce into one
deferred discovery refresh. Company removal retains application and execution
history. Pausing a company lets an already active opening finish; pausing an
execution stops the next phase from starting. Unadmitted openings of a paused
company wait without consuming the managed run's opening limit. The run stays
open until Resume, Drain or Cancel. If other employers fill that limit, the
paused openings leave that run but remain queued.

```bash
jobagent queue add companies.csv other-companies.csv 'Company name' 'https://example.com/job/123'
jobagent queue companies --query 'Company name'
jobagent queue openings --query 'engineer'
jobagent queue process --through apply --limit 5
```

The last command is still the default Single workflow. Search, pagination,
company selection, pause/resume, removal preview and restoration are also
available on the dashboard's Queue page.

## Layouts

| Mode | Groups | Work inside each group |
| --- | --- | --- |
| Single | One | Existing complete posting pipeline |
| Multi-container | Two by default | One complete posting pipeline per group |
| Multi-phase | One | Preparation, documents and application workers |
| Hybrid | Two by default | One worker for each phase per group; shared handoff queues |

A group uses either a container or a native user-systemd unit. Preparation
includes the JD, company research and resolved locations. Documents cannot start
until a verified preparation manifest is accepted. Application filling similarly
requires accepted documents. Shared dependencies do not broadcast duplicate work.
The owner's complete Mermaid diagram appears in [README](../README.md#step-31-queue-hierarchy-and-execution-modes-in-progress).

Company research is a cited JSON profile plus its matching rendered Markdown,
bound to the requested employer. New document generation requires current
research; an already-bound application is not rejected solely because that
research has passed the generation freshness window. Employer identity,
provenance and matching JSON/Markdown still apply. A Markdown-only or mismatched
old cache must go through the normal research stage; direct document/application
readers do not silently run extra research models to repair it.

## Private validation setup

Use an image built from the committed candidate revision. The existing production
image may not contain these commands. Run the supervisor on the host: the dashboard
only records requests and does not need the Docker socket.

Native workers require Linux user-systemd with delegated memory cgroups, a
compatible system Python, Chrome and LaTeX/PDF tools. Provisioning creates a
separate installed environment, freezes its source and dependencies, and extracts
display tools from the trusted image. Docker is used during provisioning; native
worker execution itself does not require Docker.

```bash
# From the project root; substitute the exact tested candidate image ID/revision.
python scripts/provision_execution.py \
  --revision COMMIT_SHA \
  --image sha256:IMAGE_ID \
  --destination "$PWD/state/runtime/releases/COMMIT_SHA"

# Host paths are explicit; /app paths belong to the ordinary application container.
export STATE_DIR="$PWD/state"
export DATA_DIR="$PWD/data"
export OUTPUTS_DIR="$PWD/outputs"
export CONFIG_DIR="$PWD/config"

state/runtime/releases/COMMIT_SHA/venv/bin/jobagent execution serve \
  --image sha256:IMAGE_ID \
  --native-release "$PWD/state/runtime/releases/COMMIT_SHA/release.json" \
  --voyager-key-file "$PWD/state/benchmarks/voyager-validation.key" \
  --validation
```

Provider keys are read from private files, never command-line key values. Repeat
`--voyager-key-file` to assign separate authorized keys to groups. The shared
two-request limit remains in effect. Production credentials are unchanged by
these overrides. Supervisor, dashboard and workers use the same operating-system
UID so owner-only capability, browser and HITL files can be verified.

In another terminal with the same path settings and installed candidate command:

```bash
jobagent execution start --mode multi-container --backend container \
  --replicas 2 --company-id 7 --through apply --limit 2 --no-ats
jobagent execution start --mode multi-phase --backend process \
  --job-id 12 --job-id 13 --through apply --limit 2 --no-ats
jobagent execution start --mode hybrid --backend container \
  --replicas 2 --all-queued --through apply --limit 5 --no-ats
jobagent execution status
jobagent execution status EXECUTION_ID
jobagent execution control EXECUTION_ID pause
jobagent execution control EXECUTION_ID resume
jobagent execution control EXECUTION_ID drain
jobagent execution control EXECUTION_ID cancel
```

These are alternative requests, not commands to start together. Finish, drain or cancel
the current execution before switching modes. Exactly one explicit scope is
required: company IDs, job IDs or all queued work. `limit` counts admitted
openings. Commands carry revisions, and retries of a lost start receipt use the
same `--request-id` UUID and identical inputs.

The dashboard exposes the same mode/backend controls when a verified host
supervisor is available. Default Single still uses the existing queue endpoint.
Requested and observed states are separate: pause or cancel is not reported as
complete until the supervisor observes it. HITL questions link to the matching
worker's private browser. CAPTCHA solving and Chrome permission approvals remain
human actions.

## Limits, recovery and retained results

Managed workers share one canonical SQLite WAL database. Each attempt has private
data, browser, scratch and artifact paths; there is no worker copy of the job
database. Aggregate enclosing memory limits total at most 8 GiB. The scheduler
also limits actual model requests to two, browsers to two and compilers to one.
Waiting consumes no extra unadmitted worker capacity.

The current supervisor renews a dispatched attempt's ownership lease while its
group remains active. That renewal is **not a worker-progress heartbeat**. There
is no automatic whole-phase deadline for a hung worker; an intentional HITL wait
can also be long. Inspect its recorded log/browser and use normal execution
Cancel when appropriate. Physical stop and any remaining per-job/account
reconciliation are separate checks. The idle-supervisor recovery tests do not
establish recovery of an in-flight hung browser.

Any managed apply/full attempt that entered the application and did not finish
with an accepted review can leave a reconciliation hold, including a missing
answer or skipped challenge. The run then shows blocked. Drain cannot clear that
hold, and cancelling a hung application can create one too.

Lease expiry alone never permits takeover. A stopped process tree and, when
needed, remote account/draft reconciliation precede retry. Cancel can close a run
after every runtime has stopped while leaving its uncertain openings and named
account locks held. It does not establish whether remote actions succeeded.
Those holds apply to later managed runs, ordinary queue claims and direct
`apply`/`submit` commands, including recorded alternate URLs of the same posting.
Automated sign-in, registration and password-reset wrappers also refuse a
matching held account using the existing portal routing. Unrelated accounts can
continue. Transient Cancel stop failures retry with capped backoff; after the
backend is available, cancellation attempts physical stop before replaying
publications. A malformed publication remains an error requiring repair; it is
never accepted merely to complete Cancel.

A stopped successful worker also keeps its opening and account protected until
the canonical application record is committed. An accepted artifact manifest
alone does not establish that save. Cancel can finish saving the same verified,
accepted result locally; it cannot start another worker or accept an unaccepted
result. Named account locks release at the canonical save, independently of
later cache or learning acknowledgements. A rejected or damaged result remains
visible and retains reconciliation protection when the application was entered.

This protection also covers older executions whose account permit was already
released before the save. Recording an uncertain reconciliation note keeps that
protection; only explicit safe reconciliation clears it. If an application row
is manually deleted while its successful execution history remains, the result
is treated as unfinished until reconciled. Archiving an entire state root and
starting with separate state does not copy those old execution holds.

Record evidence after checking the remote account/draft. Add `--safe-to-retry`
only when that check establishes that another attempt will not duplicate remote
effects; omitting it records the note and preserves the hold:

```bash
jobagent execution reconcile ATTEMPT_ID --note 'Remote account/draft state remains uncertain'
```

The safe-to-retry form appears in the recovery sequence below.

To keep a run open for same-run retry, record a Pause request before reconciling
and verify that the relevant runtimes have physically stopped. Its observed
state can remain blocked while the hold exists. Otherwise the run may become
terminal between reconciliation and retry. The sequence is:

```bash
jobagent execution control EXECUTION_ID pause
jobagent execution reconcile ATTEMPT_ID --note 'Evidence of the remote account/draft state' --safe-to-retry
jobagent execution retry TASK_ID
jobagent execution control EXECUTION_ID resume
```

Find the task and attempt IDs with `jobagent execution status EXECUTION_ID`.
Reconciliation and task retry currently use the CLI.

Retry cannot reopen a terminal or cancelling execution. Once reconciliation
permits another attempt, requeue its opening and start a new execution using the
normal mode/backend and scope options above:

```bash
jobagent queue requeue JOB_ID
```

A worker killed during sign-in can also retain the shared mailbox's
authentication lock. That hold blocks subsequent decorated sign-in and password
reset entry points across portals until reconciled. A later apply that reaches
sign-in can therefore stop unfinished and require its own reconciliation. The
guard uses the actual shared mailbox identity, not a guessed employer alias.
The checked boundaries are queue claims, CLI application/submission entry points
and decorated authentication functions. Direct Python calls to internal helpers
such as `steps.apply.run` or `ensure_with_agent` do not carry this entry guard.

Successful artifacts remain in immutable version directories. A canonical output
pointer is published only after verification, preserving any prior folder in
`.execution-history`. Canonical filled records follow verified publication.
Receipt-bound learned answers are merged without overwriting concurrent edits;
private validation answers are quarantined. Skill-graph updates preserve posting
support and cannot grant ownership through unproved aliases.

Executions stop at scrape/preparation, documents or unsubmitted review. There is
no managed Submit stage. The separate reviewed submission workflow remains
unchanged.

## Measurement

Runtime records include phase service times, queue/resource waits, actual HTTP
model attempts, token usage when returned, kernel memory/CPU/I/O counters and
failures. Nonstreaming model calls do not expose first-token latency; it remains
unmeasured. Missing measurements are not zero utilization.

The approved acceptance compares identical replay workloads and ten real postings
in all four modes, including failed or incomplete attempts. No speedup, higher ATS
score or interview-rate improvement is established merely by implementing these
modes. External ATS scans are excluded from the timed live comparison, and no
application is submitted.


The live comparison uses the actual legacy dashboard Single workflow as its
baseline. Its ordinary profile reuse, preliminary pacing scrape and model-request
behavior remain intact. Legacy HTTP/token/concurrency telemetry is not currently
available and is reported as unmeasured. The other three layouts have managed
request accounting and limits. Compare common wall-time, completed reviews,
phase/HITL timings and clearly scoped resource measurements; do not attribute
all differences solely to concurrency. The separately labelled synthetic replay
uses managed Single as an equal-budget orchestration control, not a replacement
for the production-default baseline.
