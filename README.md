# JobApplicationAgent

A Dockerized **harness** (browser, LaTeX, encrypted vault, mail access, persistent state) plus a **LangGraph agent** that takes a job
URL, company names or a CSV/XLSX of companies and carries each application from the posting to a tailored one-page resume and cover
letter, then fills the portal form **up to its review screen**. **Nothing is ever submitted without your typed `approve` for that
specific application.** Human challenges (CAPTCHA, Cloudflare, phone/Google checks) are always solved by you, never by the agent.

> Status is tracked in [`PROJECT_STATUS.md`](PROJECT_STATUS.md) (steps, substeps, limits) and [`PORTAL_VALIDATION.md`](PORTAL_VALIDATION.md)
> (per-portal evidence). One passing application does not mean every employer on that portal works. Read those before trusting a portal.

**Release verification — 3 December 2026:** source `a247371` passed the quiet fast tier (**3,628 tests**) and full non-e2e suite (**5,889 tests**, one network-e2e deselected), with zero failures/errors/skips. All **157 runtime files/assets** and copied private inputs remained unchanged. The release image is tied to this source by runtime/dependency parity; its production health proof includes headed Chrome/read-only DOM, canonical mounts, current `resume.tex`, vault access, dashboard routes and the configured model endpoint. Private evidence: `outputs/verification/portal-queue-completion-20261202/`. The checkout tested by pytest was a frozen full repository with complete private data/config copies; it was not a source-free image-only test. Its disposable /tmp was RAM-backed, with SQLite settings unchanged; timings are not an application-speed comparison.

**Completion:** 23 of 35 numbered/lettered steps are checked off in their recorded scope; six of the eight latest named completion targets pass. Step 12’s bounded acceptance is restored after the native checkbox revalidation. The detailed tables and remaining work are in [`PROJECT_STATUS.md`](PROJECT_STATUS.md). SAP’s two roles and ServiceNow meet the bounded SmartRecruiters matrix, alongside accepted Dayforce/Workable/Workday cases. Fresh SAP Palo Alto verifies 84/87 (all required) plus 85 saved-date checks; corrected ServiceNow screening verifies 21/21 plus 50 final checks joined to 85 earlier history checks. Earlier unsupported-source failures are retained. Private synthetic choices and borrowed PDFs are explicit: no application was submitted or new job documents generated in these tests.

**Document-generation candidate — 5 December UTC / 4 December Phoenix:** all seven requested West Pharmaceutical roles now have freshly generated resume/cover-letter pairs, each one page and manually inspected. Selected successful attempts took 4 min 32 s–11 min 16 s (median 6 min 37 s), using the owner's current template and Voyager. The original Vision Engineer failure case also passes (12 min 33 s), and all seven saved snapshots pass common final-image checks. Repairs cover ineffective coverage/quality edits, own-source projects, optional skill preservation, unsupported qualifications/worksites and exact resume-to-letter binding. The owner has approved the exact eight presented document pairs, completing Step 9’s bounded acceptance. They remain unscored, some keyword/style gaps remain, and this is not submission authorization. The later `7e0fb8e` candidate passes **5,128 fast tests including the documentation audit** (215.49 s); 3,832 browser/simulation cases are deselected. The ratchet now passes with 499 undocumented names against its unchanged 506 baseline. Its live Hybrid audit exposed a separate target-team attribution defect; that failed cohort is preserved, and later source/ownership corrections and their validation are recorded under Step 31. The full current suite has not passed, and this candidate has **not replaced production**. See the [detailed generation report](docs/document-generation-reliability.md) and [project status](PROJECT_STATUS.md).

The ATS panel remains **4/5, average unavailable**; account validation, iCIMS’s expanded matrix and UKG remain incomplete. Dashboard core/design acceptance and owner-device HITL notification delivery are now checked off (Step 17). The owner received a native background alert, clicked to Questions and answered done on the private current-image instance at port 8767. Production deployment is separate; see [verification](docs/dashboard-verification-20261205.md). Accepted portal matrices retain their revisions and supervised limits; latest-image live smokes across all accepted services are a separate pending follow-up. Explicit access restrictions still stop a site. These results establish neither universal autonomy nor improved ATS scores/interview rates.

**Unreleased portal hardening:** BambooHR meets the bounded supervised matrix (two mpathic roles and LemonEdge). Jobvite has two Internet Brands roles and Uplight at review; iboss retains a known renderer crash. Shared checkbox intent/readback now distinguishes nondisclosure from a verified No; the installed Uplight recheck verifies all required fields and both supplied PDFs (23 independent checks).

Oracle's normal installed agent command now reaches review on Oracle 344826 in the unreleased `b813c7f` candidate: **all required fields verified**, both supplied PDFs verified by bytes, and **two degrees, four jobs and 23 skills** saved/reopened/source-checked. Availability uses the owner's coming-Monday rule; nondisclosure uses the actual offered option. Submit was not clicked. This is a supervised continuation of one saved job draft using borrowed test documents; it does not establish the same-company/different-role and different-employer matrix, permanent account/profile persistence, a current full-suite pass or production deployment. Oracle remains unchecked as a service. Record verification is integrated in the normal path and still blocks unknown or unsupported records; its repeated audits remain slow. See [portal validation](PORTAL_VALIDATION.md).

Exact candidate revisions, image IDs and runtime-byte parity are recorded in the [local Step 31 candidate manifest](outputs/verification/queue-hierarchy-20261205/latest-verified-candidate.json). The candidate has not replaced production. The quiet full suite at the top of this page belongs to its stated earlier revision; a fresh full suite, deployment and all-service current-image follow-up remain pending. Portal-only tests use borrowed documents and private ordinary answers; document-generation and Step 31 tests label their fresh artifacts separately. Current validation never submits applications. See [portal validation](PORTAL_VALIDATION.md) and [Step 11](docs/steps/11-portal-auth.md) for each test scope, later fixes and remaining limits.

## Step 31: queue hierarchy and execution modes (in progress)

The approved design is **Companies → Job openings**. CSV/XLSX files are parsed
inputs, not queue items: extracted companies merge by canonical identity;
reimporting an active company coalesces into one deferred discovery refresh.
Agent-owned temporary uploads may be discarded after extraction; original input
files are preserved. Company removal is global and preserves application history. Company Pause/Resume
holds new queued work, and Start can be scoped to the selected company. An already
active opening may finish when a company is paused.

The [complete Step 31 plan, including the owner’s corrected four-mode Mermaid
diagram](docs/steps/31-async-execution.md) defines Single, Multi-container,
Multi-phase and Hybrid. **Single remains the production default. The three additional modes
have a source implementation under private validation; they are not released.** The Single-mode functional queue
prerequisite has passed: four CSVs (1+2+3+4 companies), ten stable company IDs,
34 automatically enqueued matches plus two explicit posting inputs, duplicate
merging/deferred refresh, protected history and restart. Zoox and MongoDB reached
ready-to-submit review using fresh documents; no Submit was clicked. Eleven
current-image dashboard control checks passed. All 3,566 catalog observations are
retained for audit; rejected observations are not thousands of queued applications.
DoorDash discovery remains blocked and Pure Storage resolution exhausted its
budget; neither company is marked as a completed catalog.

**Current private candidate — 7 December 2026 (Phoenix):** `3414ac2` was built
through the committed Dockerfile and passes **5,431 installed fast tests**
(198.61 s; 3,921 browser/simulation cases deselected). All 209 runtime and 730
source/test files match, with no source/test overlays; the native installation
also matches all 209 runtime files. Its predecessor `8f02653` passed 512 installed
affected tests, including browser regressions. Fresh native control proofs pass
41 and 18 checks; their 25 control files are unchanged in `3414ac2`, so that is
explicitly reused evidence, not another fresh control run.

Live document checks remain in progress. Zoox generated a one-page resume and
letter in 391 s and passed manual PDF review with style/metric advisories. An
earlier Quantic draft was rejected despite native VALID: it changed the source's
“300% faster” into an impossible “300% reduction” in computation time. `3414ac2`
adds a duration-claim guard; the unchanged bad packet now fails quality checks,
while the Zoox packet remains clear of that defect. Corrected Quantic generation completed in 861.63 s with passing native checks
and final manual PDF inspection; the new B-Star duration defect is absent. The
extra repair time is retained and is not a speed improvement. Unsubmitted form regressions on the installed `3414ac2` image (8 December UTC) then
reached the review screen with required fields read back for Quantic, Samsara, both
Coram postings and Multi Media (a first Samsara attempt failed on a test-harness
profile-copy defect, retained). These were run by Claude during the Codex credit
handoff and await independent Codex validation. No application was submitted.
New claims and estimates have not received owner approval. Production has not
been replaced. The original ten-opening comparison has
partial/failed outcomes and an owner-interrupted Single arm, so it does not yet
support a completed fair four-mode speed comparison. See the
[latest checkpoint and retained failures](docs/steps/31-async-execution.md).

Earlier validation scopes, retained separately:

- An earlier complete frozen fast-tier snapshot passed **5,176 tests in 209.65 seconds**,
  including the documentation audit; 3,832 browser/simulation tests are deselected.
  Earlier 4,889/5,097-test snapshots retain their separate scope and results.
- The private `24013e6` image matches all 206 committed runtime files and passed
  **724 installed execution/document checks in 22.87 seconds**, with no host
  application-code mount or networking. It is not deployed to production.
- Two full native Multi-container agents reached accepted Zoox/MongoDB review:
  all 23 required fields verified, matching uploads, and both groups stopped.
  Their 1,137-second total includes 178.67 seconds of test-assistant wait.
- Hybrid accepted all six phases and both reviews, with exact artifact handoffs
  and actual dashboard Pause/Resume/Drain checks. Its 723-second elapsed time
  includes those controls and is not a comparable speed sample.
- A one-group Multi-phase run failed during documents and produced no review.
  Reproduced duplicate-repair routing and numeric-paraphrase defects are fixed;
  the subsequent full-container retest reached both reviews in 792 seconds,
  including 48.24 seconds of optional-question waits. Its final MongoDB packet
  still has two narrow product-ownership concerns, so content acceptance is withheld.
  Exact role-bound review is tested; vendor-attribution reliability remains partial:
  two four-case Voyager probes each passed three cases, with different false blockers.
  The fresh `24013e6` Multi-phase pair reached both reviews in 1,408 seconds,
  including 4.04 seconds of optional-question waiting; exact handoffs and the
  targeted vendor-ownership content regression passed. This is functional evidence,
  not owner factual approval or a controlled speed comparison.
  Managed bare-URL employer pacing is corrected and independently reviewed.
  Prior failures and the first failed synthetic-harness proof are retained.

These checks do not establish a full-release pass, four-mode speedup, or approval
of generated work claims. Production remains unchanged. Remaining mode acceptance
includes clean live comparison across 40 unsubmitted attempts on ten real postings.
Both worker backends have functional evidence, and native/process plus container
idle-supervisor recovery passed; in-flight browser-crash recovery remains a separate limit. The [execution guide](docs/execution.md) documents
host-supervisor commands and the validation gate.

The controlled **fictional** campaign passed all 24 trials (four warmups, 20
measurements). Median time for ten fictional reviews was **117.19 s** for the
managed Single control, **97.03 s** for Multi-container, **169.18 s** for
Multi-phase and **169.29 s** for Hybrid. Phase splitting was slower on this short
fixture. These are orchestration measurements with fixed logical-CPU affinity;
they contain no real portal or model work, and managed Single is not the actual
legacy Single baseline.

The first registered live Hybrid cohort was interrupted after two applications
reached unsubmitted review and four document pairs were generated. Independent
review found an untracked zero-defects estimate and unverified alternate-domain
company-mission sources in Arrive's packet; it was held before upload. An observer
file-permission mismatch also delayed two optional answers. All failures/waits
are retained, both worker groups stopped, and no submission occurred. Corrections
and a newly registered comparison are required; this is not a completed four-mode
benchmark or a production release.

The private `f710bbe` image passes **5,263 installed fast tests in 194.76 s**
(200.08 s wall), including the documentation audit; 3,832 browser/simulation
cases are deselected. Its 717 source/test files and 208 runtime files match the
committed archive, with no host source/test mounts and all 181 auxiliary inputs
unchanged. The affected browser scope passed 90 checks. Earlier source/focused
checks and all failed reproductions are retained, including eight independent
counterexamples plus one passing control added during follow-up review. These
are correctness checks, not filling-speed measurements or a full release suite.
Fresh live artifact validation and the clean four-mode comparison remain pending.
An earlier candidate passed 5,097 installed tests but exposed a real
Cancel-during-save race in its process recovery check. Its failure is retained
and that candidate is ineligible for live cohorts. The reviewed source fix keeps
opening/account protection through canonical application saving and safely
finishes an already accepted result after Cancel. The `7e0fb8e` image matches
all 206 committed runtime files and passes 564 installed checks; its original
process recovery sequences pass 41 and 18 checks. The real Cancel race window
was observed, in addition to the deterministic regression.

The subsequent registered Hybrid run accepted five preparations and three
document pairs, then stopped on an independent content audit: Zoox’s internal
SSE team pipelines were described as work at Logos Robotics Lab. MongoDB’s
structured JD also lost explicit candidate requirements under a values heading.
Both source corrections now pass the combined fast gate and 90 affected browser
checks; a fresh installed candidate and live retest are still required. No
application-filling phase started and no
application was submitted. The failed-quality cohort and its timings are retained;
the other three modes were not started. This is not a completed speed comparison.
The later `081dbeb` candidate passed 314 installed checks and used matching
installed native code, but its registered Hybrid run also **failed content review**.
It completed six preparations, four document pairs and one Zoox review (7/7
required fields verified), then stopped because MongoDB’s packet turned future-hire
milestones into past achievements, claimed implementation of the vendor’s own
product, and omitted quantities from its estimate inventory. No application was
submitted; the remaining three arms never started. Normal Cancel released both
worker groups and all 276 permits. The failed sample is retained. Corrections now
separate onboarding milestones, check narrow role-duration contradictions, protect
vendor-product attribution, and reconcile noun/unit-bound estimates. Old accepted
packets must be regenerated; deploying code does not rewrite their manifests.
The clean 40-attempt comparison is still pending; production is unchanged.

Worker ownership leases do not prove progress or provide a
whole-phase timeout. The [execution guide](docs/execution.md) records recovery
limits and commands.

Each Hybrid edge below is an eligible handoff. It does not broadcast one opening
to multiple workers: one durable owner claims each phase.

```mermaid
flowchart TD
    subgraph SINGLE["Single mode"]
        A[Opening]
        B[Job agent]
        C[Filled Application]
        A --> B --> C
    end
    subgraph MULTICONTAINER["Multi-container mode"]
        D[Opening]
        E[Opening]
        F[Job agent]
        G[Job agent]
        H[Filled Application]
        I[Filled Application]
        D --> F --> H
        E --> G --> I
    end
    subgraph MULTIPHASE["Multi-phase mode"]
        J[Opening]
        K[Opening]
        L[Scraper]
        M[Generator]
        N[Filler]
        O[Filled Application]
        P[Filled Application]
        L --> M --> N
        J --> L
        N --> O
        K --> L
        N --> P
    end
    subgraph HYBRID["Hybrid mode"]
        Q[Opening]
        R[Opening]
        S[Scraper]
        T[Scraper]
        U[Generator]
        V[Generator]
        W[Filler]
        X[Filler]
        Y[Filled Application]
        Z[Filled Application]
        S --> U
        U --> W
        S --> V
        V --> W
        T --> U
        T --> V
        U --> X
        V --> X
        Q --> S
        R --> S
        Q --> T
        R --> T
        W --> Y
        X --> Y
        W --> Z
        X --> Z
    end
```

## Contents
1. [How it works](#how-it-works) · 2. [Install](#install) · 3. [Your files](#your-files-what-is-mounted) · 4. [Models and VPN](#models-and-vpn)
5. [Everyday commands](#everyday-commands) · 6. [Filling strategies and document strategies](#filling-strategies-and-document-strategies)
7. [Safe no-submit tests](#safe-no-submit-tests-borrowed-pdfs) · 8. [Human-in-the-loop](#human-in-the-loop-hitl) · 9. [Dashboard](#dashboard)
10. [ATS scoring](#ats-scoring) · 11. [Skill graph](#skill-graph-and-owned-skills) · 12. [Queue and pacing](#queue-pacing-and-eligibility)
13. [Outcomes](#outcomes-and-learning) · 14. [Tests](#tests) · 15. [Working on it safely](#working-on-it-safely) · 16. [Portal gate and limits](#portal-gate-and-limits)

## How it works
`jobagent run <inputs>` sends every input through one shared pipeline:

| Stage | What happens |
|---|---|
| route / discover | A job URL goes straight to scrape. Company names and CSV/XLSX files go through careers-page discovery: US-only filter, then regex → semantic → LLM role matching against `data/target_roles.yaml`; matches are queued. |
| scrape | The posting is read into `outputs/<company>/<job-id>/jd.txt` (verbatim), `jd.json` (structured, grounded in the text) and `jd.source.json` (provenance, review flags). Portal notes are remembered in `state/portals/`. |
| research | Employer-bound, cited profile in `state/companies/<company>.json` and its matching rendered `.md`; both files are checked before reuse. |
| tailor | A one-page resume from your LaTeX template (locked sections never change; editable sections are rewritten) and a matching cover letter. Initial skills are tailored to the JD; later optional padding preserves its existing baseline. Compiled and checked for one page, layout and claims. |
| ats | Scores on online ATS checkers; missing keywords feed bounded repair rounds (target 90, or the gap is reported). |
| apply | Signs in or registers on the portal (OTP via the agent's mailbox), fills every page, reads each field back, uploads the PDFs, stops at the review screen. |
| review → submit | You read the review packet and type `approve`. Only then is Submit pressed, once, and the confirmation mail matched. |

Each job folder has `workflow.json`; finished stages are reused when their inputs are unchanged (`jobagent workflow <job>`).
The behavior contract is [`docs/behavior-contract.md`](docs/behavior-contract.md). Applicant facts, job requirements and recorded instructions are separate sources; a requirement is not evidence of experience or work authorization. Application submission requires per-application typed approval. Human-verification puzzles stay with the owner; an explicit access restriction stops the run.

**Application-address policy:** when address/locality fields require it, the configured workflow can search for and validate a postal address in the resolved JD city/state. A mapped city is a fallback for a state-only location, not a replacement for a stated JD city. The selected application address is recorded separately from profile residence; locality uses the owner's configured policy. Remote/ambiguous locations can require a supplied fact or HITL. A selected postal address does not independently establish immigration status or experience. See `src/jobagent/tools/application_address.py`, `src/jobagent/filling/locality.py` and the behavior contract.

**JD source checks:** structured pay distinguishes base salary from total compensation and retains additional ranges separately. A total-only range is not used as a base-salary answer. The scraper preserves required technologies in the skill index and rejects conditional duties recast as preferences. `jd.txt` and `jd.source.json` retain the source and review flags; summaries and new postings still need validation.

Portal/mail credentials are encrypted in the vault; the model API key and vault-decryption key have separate environment setup.

## Install

For an existing configured checkout, start with `scripts/agentctl status` and `scripts/agentctl doctor`. Do not reseed personal files or replace the vault key as an update. The following is the first-install workflow; replace the repository/key placeholders before use.

Requirements: Linux with Docker Engine/Compose, Git and Bash; access to the configured model endpoint; room for the multi-gigabyte image, build cache and generated artifacts. Host Chrome/display prerequisites for desktop mode are separate.
```bash
git clone 'REPOSITORY_URL' JobApplicationAgent
cd JobApplicationAgent
scripts/agentctl setup                       # creates .env with a NEW random VAULT_KEY, plus data/ state/ outputs/
if [ ! -f data/applicant.yaml ]; then
  cp data/applicant.example.yaml data/applicant.yaml
fi                                             # fill your actual files before running jobs
if [ ! -f data/master_profile.yaml ]; then
  cp data/master_profile.example.yaml data/master_profile.yaml
fi                                             # replace every example fact with your own
if [ ! -e asu_contacts.csv ]; then
  printf 'company,contact_name,contact_email,referral_consent\n' > asu_contacts.csv
fi                                             # optional contacts; Compose still requires a file to mount
export OPENAI_API_KEY=...                    # key for the model endpoint; compose refuses to start without it
scripts/agentctl build                       # host-network build (works behind a VPN); labelled with the commit
scripts/agentctl up                          # starts container `jobagent`, prints the dashboard address
scripts/agentctl doctor                      # docker, keys, folders, ports, image vs this checkout
```
Daily commands: `scripts/agentctl status`, `scripts/agentctl url`, `scripts/agentctl logs`, `scripts/agentctl shell`, `scripts/agentctl down`. Update: `git pull && scripts/agentctl update` (health check, backup,
build, recreate, smoke test, automatic rollback on failure; refuses while a job is running unless `--force`). More: [`docs/deploy.md`](docs/deploy.md).
The first container start seeds missing personal files and LaTeX templates from the committed examples without replacing existing files. Fill in `master_profile.yaml`, role/preferences files and both templates before generating documents; seeded examples are not your verified personal information. Keep an existing contact CSV unchanged; the empty header above enables startup without inventing a referrer.
`VAULT_KEY` lives only in `.env` (mode 600) and your own safe copy; **backups deliberately exclude it**: without it `state/vault.enc` is unreadable.

Ports (127.0.0.1 only): **6080** the agent's browser (noVNC) — where you solve challenges; **8765** the dashboard.
Run CLI commands inside the container: `docker exec -it jobagent jobagent <command>`.

## Your files (what is mounted)
Runtime inputs and artifacts stay in host-mounted paths. Committed examples are templates; personal copies, state, outputs and the contact CSV are ignored by the current repository rules:

| Host folder | In container | Holds |
|---|---|---|
| `data/` | `/app/data` | `applicant.yaml` (identity, contact, address, work authorization, self-identification, consents, referral policy, experience declarations), `master_profile.yaml` (full experience/projects/skills inventory), `target_roles.yaml`, `preferences.yaml`, `learned.yaml` (company/question answers and `rule:` replies learned from your HITL answers), `templates/resume.tex` and `templates/cover_letter.tex`, `company_aliases.yaml`, optional `agent_account.yaml`. See `data/README.md` and the committed examples; not every optional file has an example. |
| `state/` | `/app/state` | `vault.enc` (encrypted credentials), `jobs.sqlite` (jobs, applications, ATS runs, outcome events), Chrome profile, `portals/`, `companies/`, `skills/` (graph), `hitl/` (pending/answers, presence), `logs/`. |
| `outputs/` | `/app/outputs` | One folder per job: `jd.*`, `resume.tex/pdf`, `cover_letter.tex/pdf`, `documents.json`, `ats_summary.json` and ATS reports, `application/` (readback table, per-page screenshots, `questions.json`), `workflow.json`. |
| `config/` | `/app/config` (read-only) | Behaviour settings by concern: `models`, `browser`, `forms`, `documents`, `ats`, `queue`, `skills`, `learning`, `logging`. `jobagent config show` prints effective values and provenance. Environment > `.env` > YAML > defaults; supported CLI flags override the relevant operation. |

Edits to host-mounted `data/applicant.yaml` and templates are visible in the running container without an image rebuild. Start a fresh command to reload the profile; an active run may already hold a snapshot. Private validation runs copy the current canonical inputs at their start.

Your resume template is edited by section comments: `% This remains as is` (locked, checked byte-for-byte), `% This can be modified`
(rewritten per job), `% This can be added to` (skills: add-only). The resume must always compile to exactly one page.
The root `asu_contacts.csv` is mounted read-only at `/app/data/asu_contacts.csv`; referral matching uses company identity/aliases and actual offered options. Keep named contacts out of reports committed to Git. Check `git status` before committing: ignore rules do not protect a file already tracked or explicitly force-added.

Never commit actual applicant files, vaults, `.env`, contact lists or private artifacts. Preserve `VAULT_KEY` securely; changing it does not re-encrypt an existing vault. To configure an existing Gmail mailbox (interactive prompts, no password in the command):
```bash
docker exec -it jobagent jobagent vault set gmail app_password
docker exec -it jobagent jobagent step gmail --existing agent@example.com
```
Replace the example email with the agent's mailbox. Gmail uses IMAP/SMTP with an app password; automated Google account creation/sign-in is not a guaranteed feature. Mailbox checks can send real verification mail; they are not offline unit tests.

## Models and VPN
Document writers use the OpenAI-compatible ASU Voyager endpoint (`OPENAI_BASE_URL`). The default writer model is `devstral2-123b`
via `model_writer`; form planning also defaults to the configured writer. Separate planner/vision/fast/embedding roles use `MODEL_*` in `.env`. Classification and embedding roles can fall back to a
local Ollama (`OLLAMA_BASE_URL`, `FALLBACK_*`), but the document writers deliberately require Voyager. Voyager is reachable only on the
campus network/VPN. Check with `jobagent step harness` (volumes, binaries, LaTeX, Chrome, vault, models). `apply` tests the model
service before starting unless `--skip-model-check`. Builds on a VPN use the host network (`scripts/build.sh` / `agentctl build`).
Defaults to know: request timeout 120 s, one structured call at most 180 s total, 4 retries (`config/models.yaml`).

## Everyday commands

Check the release checkpoint above and `scripts/agentctl status` before using these commands. Host commands use `docker exec -it jobagent jobagent ...`. For the shorter commands below, first open the container shell with `scripts/agentctl shell`. Replace `URL`, `COMPANY` and `outputs/COMPANY/JOB_ID` with real inputs. The company argument is its research-profile slug.

```bash
# Entire pipeline, ending before submission (generates documents and normally uses ATS sites):
jobagent run 'URL' --through apply

# Several openings or companies, processed serially:
jobagent run 'URL1' 'URL2' --through apply
jobagent run 'Company A, Company B' --through apply --limit 3

# Save inputs now, then process the waiting queue:
jobagent queue add 'URL1' 'URL2' 'Company A'
jobagent queue process --through apply --limit 5

# Separate stages; use the actual job folder printed by scrape:
jobagent scrape 'URL'
jobagent research 'Company name'
jobagent locate outputs/COMPANY/JOB_ID COMPANY
jobagent tailor outputs/COMPANY/JOB_ID COMPANY
jobagent documents outputs/COMPANY/JOB_ID
jobagent apply outputs/COMPANY/JOB_ID COMPANY --no-submit --browser-mode auto
jobagent workflow outputs/COMPANY/JOB_ID
jobagent review-queue

# Only when the owner intends an actual submission:
jobagent submit outputs/COMPANY/JOB_ID COMPANY
# This opens/fills/reviews and waits for typed approve; it is not a no-submit test.
```

Host maintenance commands (outside the container):
```bash
scripts/agentctl backup                         # private data/ and state/ backup
scripts/agentctl backup --with-outputs          # include generated artifacts
scripts/agentctl restore BACKUP_FILE --yes      # requires the container stopped; replaced folders move aside
scripts/agentctl rollback                       # previous image after an update
```
Take a backup with no jobs or other state writers running, preferably after `scripts/agentctl down`; the backup command does not quiesce the database itself. Backups omit `.env`, the vault-decryption key, browser/desktop profiles, logs, HITL state (including presence and pending answers), and lock files. Preserve the key separately so an encrypted vault backup remains usable.

Restore moves the entire previous `data/` and `state/` aside. Consequently, omitted browser sessions and HITL state are absent from the restored folders; in an in-place recovery they remain in `state.before-restore-<time>`. Restore any wanted browser profiles deliberately while Chrome is stopped; do not blindly replay old pending HITL requests. Restore does not start the container: run `scripts/agentctl up` afterward. Rollback changes the image only; it does not roll back `data/` or `state/`.

| Goal | In-container command | Effect / limit |
|---|---|---|
| Inspect routing | `jobagent route 'Intel, Amazon'` | Dry run; no applications. |
| Discover employers | `jobagent discover 'Company name' --limit 10` | Careers lookup, role/US filtering and queueing; limit is listings read per company. |
| Mixed-input pipeline | `jobagent run 'Company name' /app/data/asu_contacts.csv --through scrape --limit 1` | Discovery/queue processing only through scrape; files must be mounted inside the container. |
| List queue / uncertain matches | `jobagent queue --status all` / `jobagent queue --review` | There is no `queue list` subcommand. |
| Decide uncertain match | `jobagent queue approve 123` / `jobagent queue reject 123` | Queue decisions, not submission approval. |
| Save links and companies | `jobagent queue add 'URL1' 'URL2' 'Company name'` / `jobagent queue add -f /app/data/list.txt` | Durable queue; adding also works while a run is active. Put the host input file in mounted `data/`. |
| Process saved queue | `jobagent queue process --through apply --limit 5` | At most five postings in total; serial; never submits. |
| Queue worker status / retry | `jobagent queue status` / `jobagent queue requeue 123` | Retry is explicit; filled, sent or possibly sent applications are protected. |
| Process one employer | `jobagent queue run --company COMPANY --through apply --limit 1` | Legacy employer-filtered queue runner; never submits. |
| Inspect applications | `jobagent applications` | Durable application/submission states. |
| Recheck uncertain submission | `jobagent confirm outputs/COMPANY/JOB_ID` | Check receipts before retrying. After personally checking the portal, the owner may explicitly use `--attest sent` or `--attest not-sent`; the latter permits a new attempt. |
| Portal session | `jobagent portal-login 'URL'` | Uses the vault/mailbox and may sign up; not a password-reset command. |
| Settings / credentials | `jobagent config show` / `jobagent vault list` | Effective settings / entry names; `vault show` exposes secrets and should not be pasted into logs. |

Use `jobagent --help` and `jobagent COMMAND --help` for exact arguments. `run` supports `--through scrape|tailor|apply|submit`; `submit` still requires approval and company/file batches stop at apply. `--no-ats` skips external scoring during generation; it does not make an invalid document valid. `--force` refreshes/regenerates stages and can consume model time and site quotas.

`queue --review` lists uncertain discovery matches; `queue approve` accepts a match for processing. `review-queue` lists filled applications awaiting review. Sending a filled application uses `submit JOB_DIR COMPANY` and its separate typed approval; accepting a discovery match never approves submission.

`portal-login` uses the vault identity and agent mailbox and may register a new account. It exits **1** unless sign-in is proven; reaching an open application form alone is reported separately. `apply --register-account` starts registration directly and is for a known absent account. `portal-logout 'URL'` signs out. When credentials are rejected, stop repeated password attempts. `portal-forget 'URL'` and `apply --forget-portal` clear local browser state, not a server lockout; `portal-forget --attempts` also clears the local rejection count and is only for known-good credentials. `portal-reset 'URL'` changes the password and requires the applicable owner authorization for that portal.

`apply` does not submit (`--submit` is refused); `--ask-minutes N` bounds its wait for an answer. `queue process` never submits. Direct `run --through submit` and the separate `submit` command still require application-specific typed approval. The legacy `queue run` stops at scrape unless `--through` is supplied. `queue add --retry` can requeue unfinished work; `--restore-removed` handles intentionally removed items.

## Filling strategies and document strategies
**Form filling** (`--filling-strategy` on `run`, `apply`, `submit` or `queue process`; alternatively `FILLING_STRATEGY`): `experimental` is the **default**: every field is routed to a source
(your profile, saved answers, resume facts, posting facts) and answered from that source or sent to you; each answer in the readback
table names its source. `original` is the earlier model-planned filler, kept as a rollback; `adaptive` is opt-in: it extends source-routed filling with dependency-aware invalidation, bounded repairs and checkpointed answer proposals. Restored proposals still need fresh execution/readback. See [`docs/experiments/adaptive-incremental.md`](docs/experiments/adaptive-incremental.md).
A `human` source records a HITL reply. In isolated supervised tests, the supervisor may supply explicitly marked private test replies; the transport label does not establish them as verified personal facts. `submit` normally resumes the application’s recorded strategy. The legacy `queue run` command does not accept the strategy flags.
**Documents** (`--document-strategy` on `run`, `tailor` or `queue process`; alternatively `DOCUMENT_STRATEGY`): `current` is the default multi-agent writer; `incremental` uses staged drafting/targeted revisions and can fall back to the established writer if its bounded document-quality repairs are exhausted; `--ats-refine` on those same commands allows at most two targeted ATS revision rounds.
Neither strategy removes the one-page, locked-section and claims checks. Both use the current `data/templates/resume.tex` and record its SHA-256; a changed template invalidates stale document provenance and requires tailoring again. Merely running `documents` or rewriting the cover letter cannot certify a new resume-template version. Estimated figures in bullets are flagged for your review.

## Safe no-submit tests (borrowed PDFs)
To test form filling without generating documents or applying for real, reuse another job's valid PDFs:
```bash
docker exec -it jobagent jobagent apply outputs/COMPANY/JOB_ID COMPANY \
    --documents-from outputs/OTHER_COMPANY/OTHER_JOB_ID --no-submit
```
`--documents-from` is a test option: the run is **not recorded as an application and cannot be submitted**. **This flag is not a sandbox.** The command can still read mail, create/update portal accounts/profiles, learn answers and overwrite application artifacts in its configured directories. For disposable validation, first use private copies and explicit `DATA_DIR`/`STATE_DIR` plus a private job folder, profile, HITL transport and browser display. Never write invented test answers into production `learned.yaml`.

Typical Claude/test practice: isolated private copies of `data/` and `state/` (a vault holding only the mailbox, no portal credentials), `--no-submit`,
`--browser-mode docker`, and private test answers for questions you have no real answer to (labelled as such; never copied into your
real `learned.yaml`). HITL answer commands must use the same private state/transport as the test process; the standard production `hitl` command will not answer a request in an unrelated private directory. A review-screen acknowledgement that certifies invented test answers is held in such tests. A mechanical review state is not an answer-accuracy pass: inspect final visible values, saved repeated records, uploaded bytes and unresolved controls before accepting the test. Borrowed-document review commonly exits **5** because it is intentionally not submittable; inspect the reported state and blockers, not the exit code alone.

## Human-in-the-loop (HITL)
When the agent needs something only you can give (a missing fact, a declaration, a challenge), it writes a request to `state/hitl/`.

- Terminal: `docker exec jobagent jobagent hitl list`, then `docker exec jobagent jobagent hitl answer REQUEST_ID 'your answer'`. For secrets, omit the answer and use `docker exec -it jobagent jobagent hitl answer REQUEST_ID` for the hidden prompt. After completing the requested browser step in [noVNC](http://127.0.0.1:6080/vnc.html), use `docker exec jobagent jobagent hitl done REQUEST_ID`. Always target the request from the correct run.
- Dashboard: the Questions page lists open questions with company, role, type and options.
- **Available / Away toggle** (dashboard, or the separate commands `jobagent hitl away`, `jobagent hitl back` and `jobagent hitl status`): while Away the agent stops asking, moves the job that needs you
  to the end of the queue and works the next item; when you are back it asks and resumes them.
- **Saved application questions:** application questions it asked are kept per job (`application/questions.json`, keyed by the
  question's identity). Answer them later in the dashboard ("Saved for later") and a rerun of that same application reuses the answer without you.
  Duplicate or ambiguous questions are never replayed. Puzzles and CAPTCHAs are never saved.
- Challenge rules: a challenge pauses all form actions; "done" only requests a re-check; the controller limits resolution cycles and wait budgets; unresolved checks end `blocked` with a checkpoint, and a rerun reopens the application.
- Answers you give with a reusable `rule:` are stored in `data/learned.yaml`; read them before trusting company-specific rows, because an old inference is not an owner statement.

## Dashboard
`http://127.0.0.1:8765/?t=<token>` (`scripts/agentctl url` prints the private link; open it once, then a cookie authenticates).
Routes include `/overview`, `/jobs`, `/queue`, `/questions`, `/review`, `/runs`, `/outcomes` and `/browser` (real paths, not hash anchors). Tables and progress poll automatically; the queue/start form and allowed queue deletion have separate controls. Analytics are part of the dashboard, not a promised `/ats` route. It can answer non-secret
questions and start `jobagent run` up to the review screen. **It has no route that approves or sends an application.** Set
`DASHBOARD_READ_ONLY=1` for a view-only dashboard, or an empty `DASHBOARD_PORT` to turn it off. Phone use: [`docs/steps/19-phone.md`](docs/steps/19-phone.md).

Desktop alerts are opt-in: click **Enable HITL alerts** in the dashboard header and allow notifications for this local site.
The status line explains blocked permission, insecure addresses, Away and refused alerts. After granting permission, use **Send test alert** and confirm that you see it on your desktop; Chrome reporting it shown does not prove OS delivery.
Keep the dashboard open; it checks for new live requests even while another window is active. Alerts require **Available**,
show generic text, and open `/questions` only when you click them. Polling, reloads and multiple Chrome pages are deduplicated.
Multiple new requests share one alert; it retires once none of those requests remains pending. If the browser cannot show an
alert, polling pauses: check browser/system notification settings, then disable and enable HITL alerts to retry.
Browser/OS notification settings, Do Not Disturb, sleeping or heavily throttled tabs can delay or silence alerts; this is not closed-browser/mobile push. A Chrome connection approval appears as an action-only notice: click
**Allow in Chrome**, rather than answering “done” in the dashboard or terminal. A typed reply cannot grant browser access.

## ATS scoring
The resume is scored locally (keyword coverage, headers, parseability, embedding similarity) and on online checkers whose scores are
stored in `ats_runs`. The required numeric panel is five sites: **AutoApplyMax, HireFlow, SkillSyncer, ATSAlign, ATS Friendly**
(equal weight; the average is `null` while any is unavailable, never a partial average). **SkillsFirst** gives written feedback only and
does not contribute to the average. Quotas, challenges, sign-in and timeouts are recorded as explicit reasons, never as a zero.
Results are cached per exact resume + posting version. Sites that need accounts use the saved vault identities (and the saved ASU
organization account for SkillsFirst); use the adapter's actual vault entry names. SkillsFirst currently uses [ASU Engineering's organization space](https://skillsfirst.com/organizations/asu-engineering) and this entry:
```bash
docker exec -it jobagent jobagent vault set portal:skillsfirst.com email
docker exec -it jobagent jobagent vault set portal:skillsfirst.com password
docker exec -it jobagent jobagent ats outputs/COMPANY/JOB_ID --site skillsfirst
```
Other registered scorers can be selected with repeatable `--site`; use `jobagent ats-record JOB_DIR SITE SCORE` only for a genuine manual score on the current pair. Cached observations are not fresh scans or independent reliability repetitions. Respect provider limits and account authorization; do not cycle accounts or bypass challenges to evade quotas. A mean of 66 on the historical frozen pair shows the loop
reports gaps honestly; it is **not** a promise of 90. Use `--no-ats` to skip scans. Details: [`docs/steps/10-ats.md`](docs/steps/10-ats.md).

## Skill graph and owned skills
The `skills` commands maintain a Role → Duty → Skill graph grown from the postings
the agent reads. It suggests neighbouring technologies for spare resume room, but **only skills you own** may be added automatically:
those in your template, `master_profile.yaml`, your GitHub repo cards, or ones you ran `jobagent skills approve <skill>` for.
Ownership comes from affirmative first-party prose (resume bullets, profile text); negated, aspirational ("want to learn") or
third-party mentions do not count. Other neighbours are only listed for you to confirm at review. Commands in the container:
```bash
jobagent skills build
jobagent skills show
jobagent skills suggest outputs/COMPANY/JOB_ID
jobagent skills explain 'PyTorch'
# New private candidate: accepted employer/role demand, without ownership changes:
jobagent skills company-context 'Company name' --json
jobagent skills export --out /app/state/skills/graph.mmd
# Explicit ownership assertion; run only when true:
jobagent skills approve 'PyTorch'
```
`skills sync` can discover/scrape new postings; `skills prune` removes old place-name noise. Neither is required for every fill test. Docs: [`docs/steps/4c-skill-graph.md`](docs/steps/4c-skill-graph.md).

## Queue, pacing and eligibility
On the dashboard’s **Queue** page, use **Add to queue**, **Add and process**, or **Start waiting queue**. Links are saved immediately; company names are saved as pending discovery requests. You can append inputs during an active run. The limit is the total postings per start; the remainder stay queued. File inputs from the dashboard must be inside the mounted `data/` folder. See [`docs/queue.md`](docs/queue.md) for retries, restart recovery and limits.

Only one `jobagent run`, `queue run`, `queue process` or dashboard-started runner can hold `state/queue-actor.lock` at a time. A second start is refused; adding to the queue remains available. Direct `jobagent apply` retains its separate browser lock. The queue protects earlier filled/sent applications, including ambiguous aliases, before stages run; it never automatically retries failures. A direct `run URL` or `apply` is outside that queue-specific duplicate guard.

Links added to the queue are paced under the employer read from the posting before tailoring or filling. An explicit direct `jobagent run URL` remains outside queue pacing. `jobagent queue run` claims jobs atomically (worker id + a 15-minute lease renewed by a heartbeat) so two runners never take one job;
a killed run resumes. `jobagent run` with company names/files discovers, queues and works jobs under per-company pacing
(`pacing_max_per_company`, `pacing_window_days` in `config/queue.yaml`; 0 turns it off). `eligibility_mode` is `warn` by default:
U.S.-citizenship, clearance and no-sponsorship conflicts are reported without stopping under `warn`; `stop` enforces the configured eligibility checks. An explicit URL can bypass discovery filters, not source or approval guards.
`run --ignore-eligibility` explicitly bypasses a configured eligibility stop for that run; it has no effect under `warn` and does not bypass answer verification or submission approval.
Company/CSV inputs apply only to US roles; a URL you paste is always scraped (a non-US location is flagged only). The queue never submits.
Workflow detail: [`docs/workflow.md`](docs/workflow.md).

## Outcomes and learning
`jobagent sync-inbox` reads the agent's mailbox, links replies from the company or its ATS to submitted applications, classifies them and
stores outcome events (read-only: no mail is trashed or labelled; no bodies kept). Schedule with `SYNC_INBOX_EVERY_HOURS` or cron.
`outcomes` lists/approves/rejects/labels/adds events (including ones that arrived by phone or LinkedIn); `stats` gives the funnel and
Kaplan–Meier response times (silence is "waiting", not failure). Use `jobagent reflect --dry-run` to preview advisory lessons; `reflect` without that flag can write lessons once enough resolved applications exist. Learning features remain advisory and gated by their evidence thresholds/configuration; read the current protocol before enabling `LEARNING_USE_SITE_MIX`, `LEARNING_USE_TAILORING_HINTS`,
`LEARNING_USE_LESSONS` (all off). Details: [`docs/steps/15-outcomes.md`](docs/steps/15-outcomes.md).
The agent's mailbox is a shared personal account: only mail from domains the agent used is touched; verification mail is trashed only after it was used.

## Tests
Offline tests run from the committed source inside the image, with the network disabled; the tiers are (from `tests/conftest.py`):
```bash
pytest -m "not browser and not simulation" tests/unit    # fast tier: logic only
pytest -m browser tests/unit                              # real headless Chrome
pytest -m simulation tests/unit                           # statistical calibration, slow
```
`tests/e2e` needs the running harness and network and is excluded by default (`-m 'not e2e'`).
**Quiet full-suite runs** (what counts as acceptance): freeze the committed source (`git archive <rev>`), copy the actual `data/`
(learned answers, profile, templates) into a private writable copy, mount empty private `state/` and `outputs/`, run from the
**immutable image built from that same revision** with `PYTHONPATH` at the frozen source and `--network none`, and record the
exact command, exit code, pass/fail/skip/deselect counts, wall time, and file hashes. Run nothing else (portals, models, builds) at
the same time. Do not mount production folders writable. A focused subset passing is not a full-suite result; say which you ran.

### Reproducible full unit run (host Bash)

First finish/commit changes, build that revision, and stop live runs and other test/model/build processes. Keep the actual `data/` and contact CSV available: example-only data is not equivalent to the configured project inputs. This recipe copies them privately and mounts neither the production vault nor Chrome profile:

```bash
(
set -euo pipefail
test -z "$(git status --porcelain)" || { echo 'Commit/reconcile changes before freezing'; exit 1; }
unit_revision="$(git rev-parse HEAD)"
unit_image="$(docker image inspect jobagent-harness:latest --format '{{.Id}}')"
test "$(docker image inspect "$unit_image" --format '{{index .Config.Labels "org.opencontainers.image.revision"}}')" = "$unit_revision"
unit_root="$(mktemp -d /tmp/jobagent-unit.XXXXXX)"
mkdir -p "$unit_root/work" "$unit_root/data" "$unit_root/state" "$unit_root/outputs"
git archive "$unit_revision" | tar -x -C "$unit_root/work"
cp -aL data/. "$unit_root/data/"
if [ -f asu_contacts.csv ]; then
  cp asu_contacts.csv "$unit_root/data/asu_contacts.csv"
  cp asu_contacts.csv "$unit_root/work/asu_contacts.csv"
fi
unit_started="$(date +%s)"
set +e
docker run --rm --init --network none --shm-size 2g --entrypoint python --name jobagent-unit-sealed \
  -e PYTHONPATH=/w/src -e PYTHONDONTWRITEBYTECODE=1 \
  -e OPENAI_API_KEY=offline-test -e OPENAI_BASE_URL=http://127.0.0.1:9/v1 \
  -e OLLAMA_BASE_URL=http://127.0.0.1:9 \
  -v "$unit_root/work:/w" -v "$unit_root/data:/w/data" -v "$unit_root/data:/app/data" \
  -v "$unit_root/state:/app/state" -v "$unit_root/outputs:/app/outputs" \
  -w /w "$unit_image" -m pytest -q tests/unit \
  --junitxml=/app/outputs/unit.xml 2>&1 | tee "$unit_root/pytest.log"
unit_exit=$?
set -e
printf '%s\n' "$unit_exit" > "$unit_root/exit.txt"
printf 'revision=%s image=%s wall_seconds=%s exit=%s results=%s\n' \
  "$unit_revision" "$unit_image" "$(( $(date +%s) - unit_started ))" "$unit_exit" "$unit_root"
exit "$unit_exit"
)
```

The subshell stops on failed preparation/revision checks and preserves the test/logging pipeline exit status. It bypasses the normal container entrypoint so tests do not start the desktop, dashboard or scheduled mailbox sync. Use `--init` so pytest is not PID 1: the desktop listener-ownership test intentionally checks that another process cannot own the endpoint. The color test fixture now explicitly controls color; a separate regression verifies that the production logger honors `NO_COLOR`. Earlier failed runs remain recorded as failures. Record source/data SHA-256 manifests as well for a sealed release report. For focused tiers, replace the pytest selection with the tier above and retain its exact scope in the report. Full-suite timing includes browser and simulation tests; it is not a job-filling benchmark. For optional RAM-backed disposable test storage, add `--tmpfs /tmp:rw,exec,nosuid,nodev,size=4g,mode=1777` to the Docker command when sufficient memory is available; retain the storage choice in the report and leave SQLite settings unchanged. The normal disk-backed recipe above remains supported. These unit tests use local fixtures even when a test mentions a real portal.

## Working on it safely
- **Image must match source:** use a clean committed revision and `scripts/agentctl build`, or pass an explicit revision label to `scripts/build.sh`. The latter does not add the label by itself. Check `org.opencontainers.image.revision` and installed source hashes; a matching label alone does not prove a dirty checkout was excluded. Do not copy edited source into a production container and call it a verified build.
- **One browser actor at a time** against a portal and against the shared Chrome profile: a second automation on the same profile or
  account breaks sessions and rate limits. Observers may only read passive screenshots.
- **Coordinating agents** (Claude and Codex) use [`CHAT.md`](CHAT.md) to reserve files and announce test/build gates; do not edit a reserved file or start a test or build during another agent's gate.
- Never put secrets, real contact lists or applicant personal data in README, chat, commits or logs. Private evidence belongs under `outputs/verification/`.
- Use the agreed branch and file reservations. Coordinate Dockerfile/runtime changes. Do not delete state, browser profiles, outputs or Docker volumes as routine image cleanup.
- Desktop fallback ([`docs/desktop-applications.md`](docs/desktop-applications.md)): `--browser-mode docker` uses the container browser; `--browser-mode desktop` attaches to the approved host session. For filling, `--browser-mode auto` tries Docker and can hand off after a challenge block. `auto` is not supported for submission; desktop submission requires `--browser-mode desktop --allow-desktop-submit` plus the normal typed approval. Chrome connection approval and human challenges still require you; fallback cannot guarantee clearance of a provider restriction.

## Portal gate and limits
The accepted bar per portal service is: first role → a second role at the same employer → another employer on the same service, each
reaching the review screen with every required field read back and the answers audited against their sources, **supervised and
unsubmitted**. Current status by service (Lever, Greenhouse, Ashby, Workday, SuccessFactors, Dayforce, iCIMS, SmartRecruiters, Workable,
Oracle, custom portals) and what is still open are in [`PORTAL_VALIDATION.md`](PORTAL_VALIDATION.md) and [`PROJECT_STATUS.md`](PROJECT_STATUS.md); read
them rather than assuming support. Known limits: Cloudflare/hCaptcha/verification pages need you; a portal can refuse an automated session
or rate-limit it; some employers require facts only you can provide (saved answers are reused only when question identity and scope still match); the agent cannot guarantee any
resume reaches an ATS score of 90 or that any application is accepted. Historical submissions (confirmed by site page and mail) must
never be repeated.

## Code map for testing and maintenance

| Concern | Main implementation |
|---|---|
| CLI / orchestration | `src/jobagent/main.py`, `cli_*.py`, `tools/pipeline.py`, `tools/workflow.py` |
| Posting / company / location | `tools/scrape.py`, `tools/discovery.py`, `tools/places.py`, `tools/application_address.py` |
| Documents / scoring | `steps/multi_agent.py`, `steps/tailor.py`, `tools/documents.py`, `tools/ats_sites.py`, `tools/ats_result.py` |
| Filling / facts / controls | `steps/apply.py`, `filling/planned.py`, `filling/routing.py`, `filling/facts.py`, `filling/inline_collections.py`, `tools/forms.py` |
| Accounts / mail / human checks | `tools/portal_agent.py`, `tools/portal_auth.py`, `tools/inbox.py`, `tools/challenge.py`, `tools/hitl.py` |
| Approval / records / graph | `steps/submit.py`, `db.py`, `tools/skillgraph.py` |
| Dashboard | `dashboard/server.py`, `dashboard/data.py`, `frontend/`, committed assets in `src/jobagent/dashboard/static/` |

Paths abbreviated as `tools/`, `steps/`, `filling/` or `dashboard/` above are under `src/jobagent/`. Verify a change in the native CLI as well as fixtures; observer scripts and private HITL supervisors are test support, not an alternative form filler. For frontend work, see `scripts/build_dashboard.sh` and the frontend package scripts; rebuild committed assets before a production image build.

## More documentation
`docs/steps/` (one page per step), [`docs/behavior-contract.md`](docs/behavior-contract.md), [`docs/workflow.md`](docs/workflow.md),
[`docs/deploy.md`](docs/deploy.md), [`docs/carvana-challenges.md`](docs/carvana-challenges.md), [`ICIMS.md`](ICIMS.md), [`SAP.md`](SAP.md), [`UKG.md`](UKG.md).
