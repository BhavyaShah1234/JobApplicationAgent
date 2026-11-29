# Project steps and acceptance status

Updated 28 November 2026 (Phoenix; 29 November UTC). This is the status addendum to the original plan, not a replacement for the owner's later decisions. Future answers about project progress should use the phase/step/substep tables below. A successful test or one application does not establish that every employer on a service works.

**Legend:** ✅ implemented with recorded acceptance in the stated scope; 🟡 partial or acceptance incomplete; 🔄 active validation; ⏸ deferred or externally blocked; ⏭ owner-skipped; ⬜ scope not started. “Historical” identifies proof on an earlier revision. No application is submitted in the current validation work; borrowed PDFs are explicitly never submittable.

## Plan and verification sources

Claude supplied the authoritative plan at `/home/bhavya-shah/.claude/plans/pasted-content-id-6de4-jobapplicationag-dynamic-wren.md` and an identical private snapshot at `outputs/verification/plan-status-20261128/PLAN.md` (SHA-256 `09d466c57b36daf5651eb6f30a47e1dd1f83c654dbeff6a74e2a628d920e2cdb`). The last dated acceptance entries are November 18 (the step 31 row was added November 22); later owner decisions and implementation evidence are in CHAT.md, [the behavior contract](docs/behavior-contract.md), [portal validation](PORTAL_VALIDATION.md), and [iCIMS findings](ICIMS.md). The old “not adopted” text for steps 24/25 is superseded by the owner's recorded adoption.

For this review Claude provided its own evidence handoff and a read-only Dayforce audit. A separate Claude Code helper independently reviewed the plan/code and implemented isolated regressions for dashboard answer commands and skill-label filtering; Codex reviews and tests integration. No helper has permission to use the production browser, mailbox, accounts, application DB or deployment. The owner is Away; CAPTCHA and Chrome consent cannot be supplied by an agent.

Private evidence for this reconciliation: `outputs/verification/project-status-20261129/`. See `claude-independent-review.md`, `claude-dayforce-audit.md`, `archived-workday-employer-proof.json`, `plan-provenance.json` and the per-run logs. Old archived application evidence is read in place, never restored into production.

## Phase 1: Foundation and accounts

| # | Step | Substeps | Verified status and limits |
|---|---|---|---|
| 0 | Harness | Docker, Chrome, LaTeX, noVNC, persistent state, model client, vault | ✅ Built and running. Current-image/source matching is checked separately from unit-suite acceptance. Document writers deliberately require Voyager; classification/embedding fallbacks are role-specific, not a promise that every model call can fall back. |
| 1 | Agent email | Owned-mail IMAP/SMTP, verification codes, ownership guard | ✅ Mail-only workflow accepted historically. Google browser sign-in is not fully autonomous. Verification cleanup is limited to agent-owned messages. No new mail cleanup is performed for this review. |
| 2 | Browser profile | Persistent Chrome, challenge detection, human handoff | ✅ Implemented and exercised. Human challenges remain human; persistence does not guarantee that a portal will accept an automated session. |
| 3 | LinkedIn | Signup, OTP, session | ⏭ Skipped by owner. |
| 4 | Overleaf | Account/session, free-plan browser backend, project round-trip | ✅ Historical round-trip/restart acceptance; not freshly retested in this portal-only task. |
| 4b | GitHub | Own/contributed repos, cached public repo cards | ✅ Public discovery accepted historically. This does not mean that all private-repository/token features from the original proposal were implemented. |
| 4c | Skill graph | Role → duty → skill, graph growth, owned suggestions, one-page allocation | 🟡 Built; owner approved relevance for ten postings and three document pairs had bounded live checks. Generic-label filtering is corrected and regression-tested. Positive first-party prose ownership was explicitly adopted in `5a957bb`; the helper's proposed blanket removal is **not adopted**. Negation/third-party prose attribution remains a follow-up. No universal relevance or ATS-score improvement is established. |
| 5 | Bootstrap | Idempotent steps 1–4, checkpoint/resume | ✅ Historical idempotence/crash-resume acceptance; optional integrations retain their own limits above. |

## Phase 2: From posting to documents

| # | Step | Substeps | Verified status and limits |
|---|---|---|---|
| 6 | Router and inputs | URLs, company names, CSV/XLSX | ✅ Implemented; fixture and historical live routing acceptance. Multi-input execution is step 16/29. |
| 7 | JD scrape and portal memory | Raw JD, structured fields, portal notes/cache | 🟡 Automated multi-family checks and later specific source audits passed. The original gate requiring the owner's hand-check of five complete JDs has no recorded completion. A footer-only Shure scrape was rejected and corrected; do not call every scrape infallible. |
| 8 | Company research | Products, mission, sourced context, resolved locations | ✅ Built and exercised on real jobs. Research must retain sources and cannot turn requirements into applicant experience. |
| 9 | Tailor, compile, verify | Locked template data, experience/projects/skills, two degrees, one-page resume, cover letter, PDF validity | ✅ Established multi-agent writer and successful generated pairs; incremental generation remains an opt-in path with fallback. No “never fails” guarantee. Newly estimated claims still need the applicable owner confirmation. No new documents are generated during the current portal checks. |
| 10 | ATS loop | Local scorer, external feedback, bounded repair rounds | 🟡 Loop implemented and exercised, but the original >90 external-score target is not established and quota failures can leave no complete average. |
| 10b | Team comparison | Same-model vs mixed-model agents | ⏸ Deferred; current default team uses the configured Voyager models. |
| 25 | Checker expansion | Five required numeric scorers, missing-score handling, feedback | ✅ Bounded panel integration; **not** proof of higher scores. Current required panel is AutoApplyMax, HireFlow, SkillSyncer, ATSAlign and ATSFriendly; SkillsFirst supplies separate written feedback. Historical complete mean was 66.0. Any missing required score makes the average unavailable, rather than silently averaging fewer sites. Jobscan's quota/disposable-email failures are not successful automation. |

## Phase 3: Applying

| # | Step | Substeps | Verified status and limits |
|---|---|---|---|
| 11 | Portal sign-in/signup | Vault, existing-account detection, OTP, permitted recovery | 🟡 Implemented on several portals. iCIMS combined-registration metadata/recovery, UKG restrictions and human challenges remain open; new account creation is not universally autonomous. Password resets require explicit applicable owner authorization. |
| 12 | Form filling | DOM discovery, offered dropdown options, source routing, dependencies, uploads, readback, multipage progression | 🟡 Default source-routed engine works on the named accepted cases below. Workday validation also checks answer sources: a matching Yes/No and a populated form are insufficient. Repairs cover disclosure wording/current privacy, late conditional fields, email sign-in, phone wording, subject variants, stale skill chips and separate ownership/support predicates. The current Workday matrix passes, but the NVIDIA run still needed an avoidable LinkedIn clarification. Other service and unseen-question gaps keep this step partial; review-stage acceptance is not universal autonomy. |
| 13 | Review → submit → confirmation | Explicit approval, guarded submit, matched receipts, duplicate protection | ✅ Historical confirmed submissions (including Carvana, Pantex, Intel and Amazon/Audible). An attempt without receipt is unconfirmed. Current work is strictly unsubmitted; reaching review is not evidence of submission success. |
| 23 | Challenge handoff | Detection, bounded waiting, owner completion, resume | ✅ Implemented and tested; no automated CAPTCHA solving. Owner Away means defer, not invent clearance. |
| 24 | Desktop fallback | Restricted ordinary Chrome handoff, persistent connection, separate display, target/network guards | ✅ Adopted and exercised with owner consent. Connection approval and some navigation can still require the owner. Separate display limits focus interruption; does not guarantee every site accepts the browser. |
| 28 | Per-service validation | First role → second role at same employer → another employer on same service | 🔄 See the matrix below. Mechanical review counts, answer correctness and current-image reruns are recorded separately. |

### Step 28: Portal matrix

| Service | Evidence | Correct status / remaining work |
|---|---|---|
| Lever | Historical three-level acceptance; Arrive independent 26-check answer audit and paired run | ✅ Bounded supervised review-stage acceptance; newer privacy choices may require revalidation on other employers. |
| Greenhouse | Historical three-level acceptance; Everpure independent 34-check audit and paired run | ✅ Bounded supervised review-stage acceptance. |
| Ashby | Coram Full Stack `a6ceee18…` and Real Time Systems `5ed49e66…` both review 10/11, all required; archived Mercor Agents `f6035e89…` review 6/8, required 5/5 | ✅ Historical three-level coverage is now verified from the actual artifacts. Coram has a recent independent 17-check retest; Mercor is November 16/17 evidence, not a new-image or universal-support claim. |
| Workday | **Current `9d20e1c`: Intel JR0287695 + JR0288223 each review 76/76 and 82/82 audit checks; NVIDIA JR2028979 review 62/62 and 67/67 checks** | ✅ Owner-defined three-level **supervised review-stage** criterion met on the same code. Two distinct Intel postings, then another employer. Cached state, reused documents and private test choices; not zero-assist/fresh-autonomy proof. No Submit. Earlier failed runs remain rejected. |
| SuccessFactors (including the tested Ericsson/Eightfold entry) | Teradyne 13179 + 12773; Ericsson 791253; 65/65/36 independent checks | ✅ Bounded supervised review-stage matrix accepted on successive recorded revisions. SAP is an employer, not a separate ATS service; SAP-specific access failure does not invalidate this matrix or validate SAP itself. The Ericsson front door does not establish a separate universal Eightfold application-engine matrix. |
| Dayforce | Amphenol 11353 + 11350; FinThrive 6502 reached review; all required fields verified | 🟡 Three-level **filling mechanics** proven, but answer audit is not clean. FinThrive used an employee-referral answer without a contact, and several demographics predate current nondisclosure preferences. Rerun with current policy before checking off semantic acceptance. |
| Workable | Multi Media 71c0af13a8 reached review 10/10 | 🟡 Level 1 only. Multi Media b9be4c01d5 and Quantic 57cb53586b are scraped, not filled/accepted. |
| iCIMS | Garmin 18475 + 19098 pass 72/92 assertions; SAS/Hyland 4/5; Shure profile 1/2 | 🔄 **Unchecked** under owner-expanded Garmin + two other employers criterion. SAS/Hyland stop before ambiguous generic Submit; Shure's profile-save control remains disabled. Do not force controls or infer review/account creation. |
| UKG | DOWL server/network attempt restriction | ⏸ Current clearance unknown; no retries or profile/network changes to evade it. Needs a permitted watched run and full matrix. |
| SmartRecruiters | Visible human challenge/access blocks; City-control repair not live-validated | ⏸ Unchecked; full review and same-employer/different-employer validation remain pending. |
| SAP (employer-specific) | Previous signup/qualification/access work | 🟡 No current full, clean review-stage acceptance; distinguish its SuccessFactors flow from SAP postings served by SmartRecruiters. |
| Jobvite, BambooHR, Oracle and other uncovered services | No complete accepted matrix located in this reconciliation | ⬜ No service-wide sign-off. Existence of an adapter or unit test alone is insufficient. |

## Phase 4: Scale, learning and operations

| # | Step | Substeps | Verified status and limits |
|---|---|---|---|
| 14 | Discovery and queue | Careers resolution, role/US matching, deduplication, queue | ✅ Core accepted historically, with board-specific limits. KPMG/UKG collectors and Workday multiple-location expansion now exist; Claude's old “missing adapters” list is stale. New/live-board coverage still needs its own evidence; this is not universal company discovery. |
| 15 | Outcome learning | Delayed labels, advisory analysis, fixed-look protocol | 🟡 Built, not demonstrated to improve interviews. First analysis needs 100 resolved applications. Current clean-slate DB has zero outcome events/looks; historical evidence is archived. |
| 27 | Real outcome ingestion | Owned-inbox sync, actual-message fixtures, manual `outcomes add` | ✅ Historical real ingestion implemented. Scheduled sync is optional and off by default, not always running. Current zero events must not be presented as an active production learning sample. |
| 16/29 | Multi-input and review queue | Shared pipeline, mixed inputs, pacing reservations, review list | ✅ Built with bounded live batch acceptance. Not proof of unattended volume throughput or automatic approval. |
| 17 | Dashboard | Jobs, Queue, Questions, Review, Runs, Outcomes; route URLs, run/HITL visibility | ✅ Live. Available/Away and saved questions were **already deployed** in `19d3ec0`, not waiting for a build. Reserved-command answer replay is corrected and regression-tested; ordinal employment answers require actual entity anchors. |
| 18 | Packaging/deployment | agentctl, rebuild/restart, backup/restore instructions | 🟡 Partial. Real restore/reboot acceptance and complete host-display/bridge provisioning instructions are not demonstrated. Current verified immutable builds are separate evidence from all agentctl commands working. |
| 19 | Mobile | Responsive/installable dashboard | 🟡 Partial phone support. Remote exposure, push and noVNC proxy remain undecided; not a completed native mobile app. |
| 20 | Docstrings | Module/class/function coverage, Google-style sections, ratchet | 🟡 Measured 71.0% (1,739 public items, 504 without docstrings); 389 long functions lack Args sections. Four new missing docstrings were repaired without changing behavior. Passing the ratchet is not 100% coverage or Google-style compliance. |
| 21 | Config | YAML files by concern, settings loader/overrides | 🟡 Core operational config implemented; the original “every hard-coded value” acceptance scope is unfinished and overbroad. Inventory remaining operator-controlled waits/limits; selectors and validation invariants can legitimately stay in code. |
| 22 | Readable logs | Tagged/color output, files/JSONL, concise failures, HITL commands | 🟡 Core logging implemented; some operational CLI messages still bypass the shared logger/tagging. Rich help/prompt rendering can remain a deliberate exception; this is not a requirement to remove every print statement. |
| 26 | Close-out | Commits, immutable image, source matching, tests, private-data exclusion | 🟡 Current immutable runtime/source matching and **273 focused tests** passed; a fresh full-suite close-out remains pending. Latest complete unit-suite proof is **4,080 passing on `f566c45`**, not on every later revision. `cec3135` was the earlier failing run and does not supersede it. Later focused groups overlap and must not be summed. |
| 30 | Fast test tier | Browser/simulation markers, isolated logic tier | ✅ Built and used; a fast-tier pass and full-suite pass are distinct claims. |
| 31 | Async task splitting | Owner-defined scope and plan first | ⬜ Not started; do not infer production parallel browser execution from review helpers. |

## Workday validation completed in this review

Native Voyager filling on code `9d20e1c`, with existing documents and submissions disabled:

| Level | Employer / posting | Native verified fields | Independent audit | Whole command |
|---|---|---:|---:|---:|
| First opening | Intel JR0287695 | 76/76 | 82/82 | 183.94s |
| Same employer, different opening | Intel JR0288223 | 76/76 | 82/82 | 280.15s |
| Different employer, same service | NVIDIA JR2028979 | 62/62 | 67/67 | 342.69s |

Both Intel postings are titled GPU Software Engineer, but have distinct requisitions and JDs. NVIDIA is Software Engineer, ML Performance. These are cached, supervised review-stage validations, **not fresh end-to-end speed or autonomy comparisons**. The agent filled the controls; the supervisor used native HITL for a permitted private IP choice and a saved LinkedIn value. The first Intel run replayed its previous private IP answer. The owner supplied no new interaction while Away. Private IP choices were not added to canonical applicant/learned data. Borrowed documents make these drafts explicitly never submittable; exit 5 is that guard, not a failed review fill.

The audits compare exact requisitions, final review text, names/contact/address, all four employment records, both degrees, GPA, screening/disclosure choices and upload-byte proofs. New checks reject stale unrelated skill chips, a conflict-of-interest answer used as IP ownership, military-spouse evidence used as an employer-family answer, and work authorization used as employer-support evidence. Native verification counts alone did not pass earlier incorrect-source attempts. The owner’s already-given relative/support answers gained equivalent question aliases; answer values did not change.

Current focused gate: **273 passed in 115.51s**, including the opt-in original engine and positive-only sponsorship/support inference. Matched old-code regressions and earlier failed live runs are retained. Focused groups overlap and are not summed. All **146 runtime source/assets** in the deployed image match the frozen tested code. The last full unit suite remains the historical `f566c45` run above.

Evidence: `outputs/verification/project-status-20261129/workday-acceptance-report.json`, `workday-current-matrix.json`, per-run `semantic-audit.json`, screenshots, `positive-support-validation.json`, `profile-alias-validation.json`, and `final-runtime-proof.json`. Details of the other accepted services remain in [portal validation](PORTAL_VALIDATION.md).

## Remaining correctness and validation follow-ups

- **Skill provenance:** generic graph labels are filtered, but negated or third-party prose still needs ownership-attribution tests. Keep the adopted positive first-party prose rule; do not silently replace it with explicit-lists-only ownership.
- **Known-link routing:** the final NVIDIA run requested its optional LinkedIn URL even though `data/applicant.yaml` already contains it. The supervisor forwarded that existing value through native HITL; no direct form edits. Single-platform links currently lack a deterministic named-platform route and depend on generic model selection. Add a platform-specific route with own-person/record guards and tests, then confirm a run with no redundant prompt. This is an open step 12 autonomy issue, not a failed review-stage control transition.
- **Conservative support routing:** a trailing `(Yes/No)` can trip the negation guard and cause an extra clarification; an upload-help question mentioning visa documents can be classified too broadly. These are conservative clarification issues, not evidence that authorization implies support. Fix wording normalization without turning visa-sponsorship No into paperwork-support No.
- **Historical evidence:** archived submissions, portal passes and the 4,080-test suite retain their original revisions. The current focused groups overlap; do not add their counts or present them as a new full-suite run.
- **Portal completion:** keep Dayforce's stale-answer review, Workable's missing levels, and iCIMS's expanded employer matrix open. A profile page or required-field count alone does not prove the remaining application stages were completed.

## Current priorities

1. Workday's three-level review-stage check is complete. Keep the broader source-routing follow-ups above open; no new real submissions are authorized by these tests.
2. Integrate only independently reviewed Claude fixes; do not override an adopted owner policy to make a test pass.
3. Record exact source/test/build provenance. Keep failed runs and distinguish historical acceptance from current reruns.
4. Resume remaining portal matrices and current-policy Dayforce checks; then retest one posting from each previously accepted service on the current release. Packaging/mobile/docstrings and the explicit config/logging scope remain separate. Step 31 still requires the owner's scope and a planning session.
