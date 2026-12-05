# Queueing many postings and companies

Add everything first, then let one runner work through it. Nothing here submits an application.

The current queue-aware revision adds **Companies → Job openings**. Its acceptance
status and the four planned execution modes are in [Step 31](steps/31-async-execution.md).
Use a build containing these changes for the company controls below. Single is the
default; the three concurrent modes remain gated behind acceptance.

Writable queue databases use SQLite WAL on local storage shared by processes on
one host. The dashboard continues opening the database read-only. This does not
support sharing the state directory over a network filesystem. Use
`scripts/agentctl backup` for a consistent SQLite snapshot, including committed
WAL data; see [backup and restore](deploy.md#backup-and-restore).

Imports keep their inputs disabled while saving. If the response is lost, the
server may already have committed some or all items: check Companies/Openings
and Runs before retrying. There is no automatic mutation retry or claim that a
transport failure rolled back the import.

## Dashboard (Queue page)

- **Add to queue** saves the pasted lines (job links, company names, or the name of a CSV/XLSX file in `data/`), up to 200 at once. Each line gets its own result; lines that were not queued stay in the box.
- **Add and process** saves, then starts the runner unless a run is already working.
- **Start waiting queue** starts the runner for what is already saved. After drilling
  into a company, its name is shown as the processing scope and only that company's
  eligible work starts. **Clear company scope** returns to the global queue.
- "At most N postings per start" caps the whole batch (1–20). The rest keep waiting; press Start again.
- **Companies** lists stable company identities, discovery/refresh state and opening,
  active and review counts. Search and pagination run on the server. Click a company
  to see its openings; an opening's company button returns to the company view.
- **Pause/Resume** holds new discovery and opening claims without deleting work.
  An already active opening may finish. **Remove globally** first previews all affected
  work, then suppresses the company across inputs while preserving application history.
  **Restore** allows discovery again; it does not automatically retry protected applications.
  Re-add an unstarted pasted link explicitly after restoring its company if it remains cancelled.
- Discovery uses the US-only filter and `data/target_roles.yaml`. Discovery completion
  means listings were read, not that applications were completed.
- **Queue** / **Run again** on a row puts an unsure, skipped or unfinished posting back.

## Terminal

```bash
jobagent queue add 'https://…' 'https://…' 'Company A, Company B' /app/data/targets.csv
jobagent queue add -f /app/data/list.txt          # one input per line
jobagent queue status
jobagent queue process --through apply --limit 5  # the one runner; never submits
jobagent queue companies --query Intel
jobagent queue process --company-id 12 --through apply --limit 2
jobagent queue company-pause 12 15
jobagent queue company-pause 12 15 --resume
jobagent queue company-remove 12                 # preview, then confirmation
jobagent queue company-restore 12
jobagent queue requeue 12 15
```

`queue add` works while a run is active. `queue process`, `queue run`, `jobagent run` and the dashboard's start share one lock (`state/queue-actor.lock`), so only one of them works at a time. A direct `jobagent apply` is not covered by it; the browser lock still keeps two runs out of Chrome at once.

## Rules

- CSV/XLSX files are import inputs, not queue items. Parsing extracts companies,
  openings and provenance; the agent removes its own temporary parsing copy and keeps
  minimal import audit information. Original files are preserved.
- Duplicate companies merge using normalized identities and explicitly verified
  aliases. Similar names alone do not establish that two companies are the same.
  Imports before opening work starts merge without restarting discovery. Imports
  during active work coalesce one deferred discovery refresh; completed companies
  can be discovered again under the same identity. Refreshes never automatically
  retry protected or failed applications. Ambiguous submissions remain held for reconciliation.

- A pasted link is not subject to the US-only or role filters, and discovery never changes it.
- Never queued again: an application that is approved, submitting, of unknown outcome, submitted, confirmed or filled and waiting for review; a posting recorded as applied or closed.
- An address that differs from a filled or sent posting only by a numbered `ref`, `source`, `src` or `referrer` that posting is not stored with is not queued: it may be the same one. A posting stored with that parameter keeps its numbers apart. Discovery lists such an address under review instead of queueing it, and the runner checks again before any step, however the row was queued.
- Failed, blocked or partly done postings run again only with "Run earlier postings again" (`--retry`) or the row's button. Deleted postings return only with "Re-add postings I deleted" (`--restore-removed`).
- Per-company pacing applies to queued pasted links too. Before anything is written or filled, the link is read and pacing is applied to the employer actually found. If no employer can be read, the posting goes to `needs_review`. A requisition that already has an application under another address is not worked again. (`jobagent run URL` remains the explicit, unpaced way to work one posting.)
- A company you add while the runner works can be looked up before its next claim,
  within that runner's company scope and pause/removal rules. A link is taken in turn,
  within the batch limit. Something added as the runner exits stays queued; press Start.
- While you are shown as away, postings that need you move to the end; if only those are left the runner waits for you and keeps the lock.
- Queue runs do not attach referrals from CSV rows, and never override an eligibility stop.
- If the model service is unreachable, postings end `failed`; fix the connection, then run them again.
- After a container restart, a posting that was `running` returns to the queue once its lease (15 minutes by default) has expired.
