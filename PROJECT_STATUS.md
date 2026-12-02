# Project steps and acceptance status

Updated 2 December 2026 (Phoenix). This is the status addendum to the original plan, not a replacement for the owner's later decisions. Future answers about project progress should use the phase/step/substep tables below. A successful test or one application does not establish that every employer on a service works.

**Legend:** ✅ implemented with recorded acceptance in the stated scope; 🟡 partial or acceptance incomplete; 🔄 active validation; ⏸ deferred or externally blocked; ⏭ owner-skipped; ⬜ scope not started. “Historical” identifies proof on an earlier revision. No application is submitted in the current validation work; borrowed PDFs are explicitly never submittable.

## Plan and verification sources

Claude supplied the authoritative plan at `/home/bhavya-shah/.claude/plans/pasted-content-id-6de4-jobapplicationag-dynamic-wren.md` and an identical private snapshot at `outputs/verification/plan-status-20261128/PLAN.md` (SHA-256 `09d466c57b36daf5651eb6f30a47e1dd1f83c654dbeff6a74e2a628d920e2cdb`). The last dated acceptance entries are November 18 (the step 31 row was added November 22); later owner decisions and implementation evidence are in CHAT.md, [the behavior contract](docs/behavior-contract.md), [portal validation](PORTAL_VALIDATION.md), and [iCIMS findings](ICIMS.md). The old “not adopted” text for steps 24/25 is superseded by the owner's recorded adoption.

For this review Claude provided its own evidence handoff and a read-only Dayforce audit. A separate Claude Code helper independently reviewed the plan/code and implemented isolated regressions for dashboard answer commands and skill-label filtering; Codex reviews and tests integration. No helper has permission to use the production browser, mailbox, accounts, application DB or deployment. Owner availability is checked for each live handoff; CAPTCHA and Chrome consent cannot be supplied by an agent.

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
| 4c | Skill graph | Role → duty → skill, graph growth, owned suggestions, one-page allocation | ✅ Original bounded acceptance retained: owner judged ten postings relevant; three document pairs had prior live checks. Current ownership guards preserve positive first-party prose while excluding negation, aspiration and third-party claims. Role-only refresh, grounded duties and Unity Container/game-engine separation are repaired; persisted graph v24 has all four configured roles and 20 current suggestion cases pass. No new documents or higher-score claim. |
| 5 | Bootstrap | Idempotent steps 1–4, checkpoint/resume | ✅ Historical idempotence/crash-resume acceptance; optional integrations retain their own limits above. |

## Phase 2: From posting to documents

| # | Step | Substeps | Verified status and limits |
|---|---|---|---|
| 6 | Router and inputs | URLs, company names, CSV/XLSX | ✅ Implemented; fixture and historical live routing acceptance. Multi-input execution is step 16/29. |
| 7 | JD scrape and portal memory | Raw JD, grounded fields, provenance, portal notes/cache | ✅ Five fresh native captures (Arrive/Lever, Everpure/Greenhouse, Intel/Workday, Coram/Ashby, Amazon/custom) passed source audits after grounding, mandatory-technology and benefits-link fixes. The owner reviewed and confirmed all five on 2 December; exact packet hashes are recorded in `outputs/verification/completion-20261129/jd-owner-review/owner-review-20261202.json`. Mixed clauses retain review flags; this is bounded posting extraction acceptance, not universal scraping coverage. |
| 8 | Company research | Products, mission, sourced context, resolved locations | ✅ Built and exercised on real jobs. Research must retain sources and cannot turn requirements into applicant experience. |
| 9 | Tailor, compile, verify | Locked template data, experience/projects/skills, two degrees, one-page resume, cover letter, PDF validity | ✅ Established multi-agent writer and successful generated pairs; incremental generation remains an opt-in path with fallback. No “never fails” guarantee. Newly estimated claims still need the applicable owner confirmation. No new documents are generated during the current portal checks. |
| 10 | ATS loop | Local scorer, external feedback, bounded repair rounds | 🟡 Latest permitted exact-pair panel returned fresh AutoApplyMax 89 and HireFlow 72, exact-version cached SkillSyncer 75 and ATSAlign 83, plus SkillsFirst written feedback. ATSFriendly reported exhausted free scans: **4/5, average unavailable**. Cache reuse retains its original scan identity and is not a new reliability observation. Three-consecutive live reliability remains unproved for the limited providers; no quota workaround or shortened denominator. Target 90 or an explicit gap remains the policy. |
| 10b | Team comparison | Same-model vs mixed-model agents | ⏸ Deferred; current default team uses the configured Voyager models. |
| 25 | Checker expansion | Five required numeric scorers, missing-score handling, feedback | ✅ Bounded panel integration; **not** proof of higher scores. Current required panel is AutoApplyMax, HireFlow, SkillSyncer, ATSAlign and ATSFriendly; SkillsFirst supplies separate written feedback. Historical complete mean was 66.0. Any missing required score makes the average unavailable, rather than silently averaging fewer sites. Jobscan's quota/disposable-email failures are not successful automation. |

## Phase 3: Applying

| # | Step | Substeps | Verified status and limits |
|---|---|---|---|
| 11 | Portal sign-in/signup | Vault, existing-account detection, OTP, permitted recovery | 🟡 Core flows are implemented on several portals. Conservative iCIMS account observation now updates existence only after strong same-identity/same-tenant authenticated evidence; it does not mark a password verified or clear holds. Complete new-registration/live recovery across iCIMS/UKG and protected SAP entry remain unproven or human-gated. Resets require applicable owner authorization. |
| 12 | Form filling | DOM discovery, offered options, source routing, dependencies, uploads, readback, repeated records | 🟡 Workable's recorded three-case matrix passes, including both saved degrees and dates. SAP's City, country-code readback and interest-message source fixes have live evidence on `9f26cbb`; the required resume is physically attached but its old proof failed, and mandatory histories are still empty. Metadata-upload receipt and source-bound SDK history fixes are committed in `bc212ac`/`7de9f37`; offline tests are recorded separately and native saved cards remain unmapped. These fixes are not SAP/service acceptance. |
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
| Workday | **Most recent accepted matrix, `9d20e1c`: Intel JR0287695 + JR0288223 each review 76/76 and 82/82 audit checks; NVIDIA JR2028979 review 62/62 and 67/67 checks** | ✅ Owner-defined three-level **supervised review-stage** criterion met on the same code. Two distinct Intel postings, then another employer. Cached state, reused documents and private test choices; not zero-assist/fresh-autonomy proof. No Submit. Earlier failed runs remain rejected. |
| SuccessFactors (including the tested Ericsson/Eightfold entry) | Teradyne 13179 + 12773; Ericsson 791253; 65/65/36 independent checks | ✅ Bounded supervised review-stage matrix accepted on successive recorded revisions. SAP is an employer, not a separate ATS service; SAP-specific access failure does not invalidate this matrix or validate SAP itself. The Ericsson front door does not establish a separate universal Eightfold application-engine matrix. |
| Dayforce | Current-policy `1790885`: Amphenol 11353 + 11350 and FinThrive 6502; same-image three-level native matrix | ✅ Bounded supervised review-stage acceptance. Current nondisclosure, real matching referral contact/details and selected-address ZIP audited; older contradictory drafts remain rejected. Private test choices and borrowed documents are explicit, final accuracy attestations held, no Submit. Not universal autonomy or proof that every optional hidden collection is supported. |
| Workable | Same `e2df3cf` code: Multi Media SWE 20/20 with 41 audit checks; Manual QA 26/26 with 47; Quantic 15/15 with 24 | ✅ Owner-defined three-level supervised review-stage criterion met: two distinct openings, then another employer. Each Multi Media run has two independently audited source-bound saved degree cards and ten component rows; Quantic exposes no such collection. Native private HITL and borrowed PDFs are explicit; no Submit. Old omitted-education/LI-binding failures remain rejected. |
| iCIMS | Garmin 18475 + 19098 pass 72/92 assertions; SAS/Hyland stop before ambiguous Submit; Peraton progressed through profile/EEO to Job Specific Questions; Shure profile remains blocked | 🔄 **Unchecked** under the expanded Garmin + two other employers criterion. Peraton's native Opt Out fix passed, but its generic Submit at step 3/4 has no proven non-final meaning. No final review is inferred from field counts, account creation or a later optional step. |
| UKG | DOWL server/network attempt restriction | ⏸ Current clearance unknown; no retries or profile/network changes to evade it. Needs a permitted watched run and full matrix. |
| SmartRecruiters | SAP native `9f26cbb`: country and main-resume role audited, profile/interest message filled; blocked 10/13 on upload proof with required histories empty | 🔄 **Unchecked.** The owner subsequently reached the real form in ordinary Chrome and explicitly approved the exact SAP handoff; this specific session is usable. `7de9f37` candidate image has 153 matching installed runtime files, but upload/history changes need native acceptance, saved-card mapping and the full three-level matrix. Other access restrictions are not presumed cleared. |
| SAP (employer-specific) | Developer 744000155054281, exact published SmartRecruiters tenant/application bound to the owner-approved browser session | 🟡 Form entry, City, country readback and interest-message source have live evidence. Resume receipt and mandatory Experience/Education remain under validation; the first SDK local Save deliberately blocks on an unmapped saved card. Then test another SAP role and another employer using this service. SuccessFactors acceptance does not validate this flow. |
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
| 20 | Docstrings | Module/class/function coverage, Google-style sections, ratchet | 🟡 Last recorded audit before the current slot fix: 71.6% (1,773 public items, 503 missing docstrings); 397 long functions lack Args sections. Final closing audit will refresh these counts. Ratchet success does not mean complete Google-style coverage. |
| 21 | Config | YAML files by concern, settings loader/overrides | 🟡 Core operational config implemented; the original “every hard-coded value” acceptance scope is unfinished and overbroad. Inventory remaining operator-controlled waits/limits; selectors and validation invariants can legitimately stay in code. |
| 22 | Readable logs | Tagged/color output, files/JSONL, concise failures, HITL commands | 🟡 Core logging implemented; some operational CLI messages still bypass the shared logger/tagging. Rich help/prompt rendering can remain a deliberate exception; this is not a requirement to remove every print statement. |
| 26 | Close-out | Commits, immutable image, source matching, tests, private-data exclusion | 🔄 Last built private image `ad2df9496cae` matches all 149 runtime files at `e2df3cf`; its Workable matrix passes. Containers were removed during inactivity, so the production container is currently absent, not claimed latest-running. New slotted-picker and blank-parent restriction fixes are under focused validation. Final quiet full unit suite has **not run**; historical 4,080 passes remain on `f566c45`. |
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

- **Inline education editors:** Workable's former full-profile gap is closed in the bounded `e2df3cf` matrix. Both Multi Media runs save two distinct source degrees with ordered month boundaries and preserve ten receipt rows; this does not establish support for SmartRecruiters' separate Experience/Education widgets.
- **Human gates:** SAP's latest normal native attempt reached 13 fields and correctly selected City, but stopped at a slotted country-code menu. A later read-only inspection hit DataDome; owner completion was followed by an explicit restriction. Live attempts are now held, not counted as acceptance. iCIMS/UKG retain their separate unresolved boundaries; do not use SuccessFactors acceptance as proof for SAP.
- **Provider reliability:** five required numeric sites remain required. A complete historical average or typed failure report does not prove three consecutive live successes for every adapter.
- **Owner JD review completed:** the owner explicitly confirmed the five-packet extraction on 2 December. The confirmation is bound to saved packet hashes and does not establish applicant ownership/experience or authorize submission.
- **Recovered action failures:** current Workable radio choices eventually verify, but first-round click timeouts add latency. No universal speed/zero-assist claim is made.
- **Closed since the earlier reconciliation:** positive/negative prose attribution, configured-role growth, product identity, named-platform links, trailing Yes/No sponsorship legends, upload-help classification, referral detail context and concrete postal aliases now have source corrections and targeted tests. The newest native cases confirm the relevant link/referral/ZIP/address behavior; older failures remain retained.
- **Historical evidence:** archived submissions, accepted portal matrices and the 4,080-test suite retain their stated revision/scope. The previous Workday metrics section is historical `9d20e1c` evidence, not a full-suite or current-image claim for a later revision.

Current working evidence: `outputs/verification/completion-20261129/` and `outputs/verification/project-status-20261129/claude-reruns/`. No application is submitted and no new resume/cover letter is generated in these checks.
