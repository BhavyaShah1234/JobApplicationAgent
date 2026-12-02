# Queueing many postings and companies

Add everything first, then let one runner work through it. Nothing here submits an application.

## Dashboard (Queue page)

- **Add to queue** saves the pasted lines (job links, company names, or the name of a CSV/XLSX file in `data/`), up to 200 at once. Each line gets its own result; lines that were not queued stay in the box.
- **Add and process** saves, then starts the runner unless a run is already working.
- **Start waiting queue** starts the runner for what is already saved.
- "At most N postings per start" caps the whole batch (1–20). The rest keep waiting; press Start again.
- A company is only a name until the runner looks its roles up (US-only, matched against `data/target_roles.yaml`). "Looked up" means its roles were read, not that they were worked; the number still waiting is shown.
- **Queue** / **Run again** on a row puts an unsure, skipped or unfinished posting back.

## Terminal

```bash
jobagent queue add 'https://…' 'https://…' 'Company A, Company B' /app/data/targets.csv
jobagent queue add -f /app/data/list.txt          # one input per line
jobagent queue status
jobagent queue process --through apply --limit 5  # the one runner; never submits
jobagent queue requeue 12 15
```

`queue add` works while a run is active. `queue process`, `queue run`, `jobagent run` and the dashboard's start share one lock (`state/queue-actor.lock`), so only one of them works at a time. A direct `jobagent apply` is not covered by it; the browser lock still keeps two runs out of Chrome at once.

## Rules

- A pasted link is not subject to the US-only or role filters, and discovery never changes it.
- Never queued again: an application that is approved, submitting, of unknown outcome, submitted, confirmed or filled and waiting for review; a posting recorded as applied or closed.
- An address that differs from a filled or sent posting only by a numbered `ref`, `source`, `src` or `referrer` that posting is not stored with is not queued: it may be the same one. A posting stored with that parameter keeps its numbers apart. Discovery lists such an address under review instead of queueing it, and the runner checks again before any step, however the row was queued.
- Failed, blocked or partly done postings run again only with "Run earlier postings again" (`--retry`) or the row's button. Deleted postings return only with "Re-add postings I deleted" (`--restore-removed`).
- Per-company pacing applies to queued pasted links too. Before anything is written or filled, the link is read and pacing is applied to the employer actually found. If no employer can be read, the posting goes to `needs_review`. A requisition that already has an application under another address is not worked again. (`jobagent run URL` remains the explicit, unpaced way to work one posting.)
- A company you add while the runner works is looked up before its next claim, and a link is taken in turn, within the batch limit. Something added in the instant the runner is exiting stays queued; press Start.
- While you are shown as away, postings that need you move to the end; if only those are left the runner waits for you and keeps the lock.
- Queue runs do not attach referrals from CSV rows, and never override an eligibility stop.
- If the model service is unreachable, postings end `failed`; fix the connection, then run them again.
- After a container restart, a posting that was `running` returns to the queue once its lease (15 minutes by default) has expired.
