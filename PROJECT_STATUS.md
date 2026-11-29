# Project steps and acceptance status

Updated 28 November 2026 (Phoenix; 29 November UTC). This is the status addendum to the original plan, not a replacement for the owner's later decisions. Future answers about project progress should use the phase/step/substep tables below. A successful test or one application does not establish that every employer on a service works.

**Legend:** ✅ implemented with recorded acceptance in the stated scope; 🟡 partial or acceptance incomplete; 🔄 active validation; ⏸ deferred or externally blocked; ⏭ owner-skipped; ⬜ scope not started. “Historical” identifies proof on an earlier revision. No application is submitted in the current validation work; borrowed PDFs are explicitly never submittable.

## Plan and verification sources

Claude supplied the authoritative plan at `/home/bhavya-shah/.claude/plans/pasted-content-id-6de4-jobapplicationag-dynamic-wren.md` and an identical private snapshot at `outputs/verification/plan-status-20261128/PLAN.md` (SHA-256 `09d466c57b36daf5651eb6f30a47e1dd1f83c654dbeff6a74e2a628d920e2cdb`). The last dated acceptance entries are November 18; later owner decisions and implementation evidence are in CHAT.md, [the behavior contract](docs/behavior-contract.md), [portal validation](PORTAL_VALIDATION.md), and [iCIMS findings](ICIMS.md). The old “not adopted” text for steps 24/25 is superseded by the owner's recorded adoption.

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
| 12 | Form filling | DOM discovery, offered dropdown options, source routing, dependencies, uploads, readback, multipage progression | 🟡 Default source-routed engine works on the named accepted cases below. Fresh Workday testing exposed refusal-wording and optional-blank defects; repairs pass 212 focused tests; real validation is in progress. This is not a universal-portal completion claim. |
| 13 | Review → submit → confirmation | Explicit approval, guarded submit, matched receipts, duplicate protection | ✅ Historical confirmed submissions (including Carvana, Pantex, Intel and Amazon/Audible). An attempt without receipt is unconfirmed. Current work is strictly unsubmitted; reaching review is not evidence of submission success. |
| 23 | Challenge handoff | Detection, bounded waiting, owner completion, resume | ✅ Implemented and tested; no automated CAPTCHA solving. Owner Away means defer, not invent clearance. |
| 24 | Desktop fallback | Restricted ordinary Chrome handoff, persistent connection, separate display, target/network guards | ✅ Adopted and exercised with owner consent. Connection approval and some navigation can still require the owner. Separate display limits focus interruption; does not guarantee every site accepts the browser. |
| 28 | Per-service validation | First role → second role at same employer → another employer on same service | 🔄 See the matrix below. Mechanical review counts, answer correctness and current-image reruns are recorded separately. |

### Step 28: Portal matrix

| Service | Evidence | Correct status / remaining work |
|---|---|---|
| Lever | Historical three-level acceptance; Arrive independent 26-check answer audit and paired run | ✅ Bounded supervised review-stage acceptance; newer privacy choices may require revalidation on other employers. |
| Greenhouse | Historical three-level acceptance; Everpure independent 34-check audit and paired run | ✅ Bounded supervised review-stage acceptance. |
| Ashby | Mercor history; Coram independent 17-check audit and paired run | 🟡 Multiple employers reached review, but the alleged two Coram tests are not yet confirmed to be **distinct roles**. Mercor alone cannot establish the three-level matrix. |
| Workday | Historical Intel submissions, PayPal 74/74 and Workday Inc 71/73 (all required); later Intel 70-check audit | 🔄 Historical coverage is broader than Claude's “Intel only.” Current-image independent second-employer proof remains incomplete. Fresh Intel JR0287695 blocked on disclosure options and optional-blank handling; it is retained as a failed test, not counted as acceptance. |
| SuccessFactors / Eightfold | Teradyne 13179 + 12773; Ericsson 791253; 65/65/36 independent checks | ✅ Bounded supervised review-stage matrix accepted on successive recorded revisions. SAP is an employer, not a separate ATS service; SAP-specific access failure does not invalidate this matrix or validate SAP itself. |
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
| 14 | Discovery and queue | Careers resolution, role/US matching, deduplication, queue | 🟡 Implemented and exercised, with portal-dependent discovery accuracy still bounded. KPMG/UKG collectors and Workday multiple-location expansion now exist; Claude's old “missing adapters” list is stale. Their existence does not prove every live board works. |
| 15 | Outcome learning | Delayed labels, advisory analysis, fixed-look protocol | 🟡 Built, not demonstrated to improve interviews. First analysis needs 100 resolved applications. Current clean-slate DB has zero outcome events/looks; historical evidence is archived. |
| 27 | Real outcome ingestion | Owned-inbox sync, actual-message fixtures, manual `outcomes add` | ✅ Historical real ingestion implemented. Scheduled sync is optional and off by default, not always running. Current zero events must not be presented as an active production learning sample. |
| 16/29 | Multi-input and review queue | Shared pipeline, mixed inputs, pacing reservations, review list | ✅ Built with bounded live batch acceptance. Not proof of unattended volume throughput or automatic approval. |
| 17 | Dashboard | Jobs, Queue, Questions, Review, Runs, Outcomes; route URLs, run/HITL visibility | ✅ Live. Available/Away and saved questions were **already deployed** in `19d3ec0`, not waiting for a build. Reserved-command answer replay is corrected and regression-tested; ordinal employment answers require actual entity anchors. |
| 18 | Packaging/deployment | agentctl, rebuild/restart, backup/restore instructions | 🟡 Partial. Real restore/reboot acceptance and complete host-display/bridge provisioning instructions are not demonstrated. Current verified immutable builds are separate evidence from all agentctl commands working. |
| 19 | Mobile | Responsive/installable dashboard | 🟡 Partial phone support. Remote exposure, push and noVNC proxy remain undecided; not a completed native mobile app. |
| 20 | Docstrings | Module/class/function coverage, Google-style sections, ratchet | 🟡 Measured 71.0% (1,738 public items, 504 without docstrings); 389 long functions lack Args sections. Four new missing docstrings were repaired without changing behavior. Passing the ratchet is not 100% coverage or Google-style compliance. |
| 21 | Config | YAML files by concern, settings loader/overrides | 🟡 Core config implemented; original “every hard-coded value” scope incomplete. Some waits, thresholds, selectors and retry limits remain in code. |
| 22 | Readable logs | Tagged/color output, files/JSONL, concise failures, HITL commands | 🟡 Core logging implemented; not every CLI print is routed through the shared logger/tagged output. |
| 26 | Close-out | Commits, immutable image, source matching, tests, private-data exclusion | 🔄 Ongoing release verification. Latest complete unit-suite proof is **4,080 passing on `f566c45`**, not on every later revision. `cec3135` was the earlier failing run and does not supersede it. Later focused groups overlap and must not be summed. |
| 30 | Fast test tier | Browser/simulation markers, isolated logic tier | ✅ Built and used; a fast-tier pass and full-suite pass are distinct claims. |
| 31 | Async task splitting | Owner-defined scope and plan first | ⬜ Not started; do not infer production parallel browser execution from review helpers. |

## Current priorities

1. Finish Workday repair and independent three-level review-stage checks, stopping any human security challenge while the owner is Away.
2. Integrate only independently reviewed Claude fixes; do not override an adopted owner policy to make a test pass.
3. Record exact source/test/build provenance. Keep failed runs and distinguish historical acceptance from current reruns.
4. Resume the remaining portal matrices, then packaging/mobile/docstrings and the explicit remaining config/logging scope. Step 31 still requires the owner's scope and a planning session.
