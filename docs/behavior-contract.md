# Behavior contract (current; dated decisions override the original plan)

Last updated 2026-12-03 Phoenix: concealed native-validation readiness checks, project-status reconciliation and later owner decisions. Each line is something the agent does or never does, whatever a step's code or a model says.

Project-progress answers use the phase/step/substep/status tables in [PROJECT_STATUS.md](../PROJECT_STATUS.md). Distinguish implemented behavior, historical acceptance, current validation, partial work and external blockers; do not infer completion from a field count or a passing test alone.

**Never**
- Submit an application without the candidate's typed `approve` for THAT application at its review prompt (in every browser mode; desktop submit also needs `--allow-desktop-submit`). Filling, queueing and running a pipeline stop at the review screen.
- Solve or evade a CAPTCHA / bot check automatically. The candidate resolves challenges in noVNC or their own browser.
- Invent facts: a current address (it comes from the candidate's file or an address the candidate configured), degrees, clearance, work authorization, employers, citizenship. Claims the candidate declared (years, skills, title) may be used.
- Substitute a similarly named school, employer or person; only an exact name, a corporate suffix, the organisation's own initialism, or an alias the candidate listed in `applicant.yaml` counts.
- Read, keep or delete mail that is not tied to an application or an agent-owned domain; the mailbox is shared with personal mail. Outcome sync is read-only.
- Reset an existing portal account's password without the owner's explicit approval for that account and recovery flow, or create a duplicate account to work around a rejected login. Approved recovery still obeys its bounded request/confirmation checks; missing email or rejection stops it.
- Hide or rewrite an eligibility conflict to make a posting appear suitable. The owner-selected default is `eligibility_mode: warn`: record quoted citizenship, clearance and sponsorship findings, show them at review/approval, and continue. Optional `stop` mode blocks before work unless the owner explicitly overrides that posting; `off` disables screening. A warning is not proof that the candidate meets the requirement.
- Send one employer a stream of applications: the queue paces per company (default 2 per 7 days); `jobagent run URL` is never blocked (a link saved to the queue is paced like any queued posting, see docs/queue.md).
- Put secrets, the contacts CSV, state, outputs or `.env` into a commit or an image.

**Later owner-directed behavior**
- Address lookup uses the explicit JD city/state when present; a dictionary city is only a fallback for an explicit state without a city. Street/city/state/ZIP must pass the existing source/geocoding checks. The selected application address does not rewrite unrelated employment, education, citizenship or personal history. The optional `selected_application_address` job-locality policy projects only onto the supported locality questions; it is not a general assertion of legal residence.
- Answer current/future sponsorship-required questions Yes under the owner's latest standing policy. Preserve separate legal work-authorization, citizenship, visa-history and petition facts; do not use a neighboring boolean as their evidence.
- Use an actually offered nondisclosure choice for gender, race/ethnicity, veteran and disability questions. Do not substitute No, Other or a demographic trait when no equivalent decline choice exists.
- The owner's recorded opt-in permits ordinary terms/agreement/privacy acknowledgements. Factual declarations, claims that an external action was completed, explicit human-participation checks, and final submission approval remain distinct. A CAPTCHA or human-verification initials field remains human-operated.
- Availability applies through the native HITL/presence channel. Away withdraws/defer unanswered requests and queues human-dependent jobs for later; an old saved answer is reusable only for its matching application/question/record. An explicit optional blank is distinct from skipping a question. Reserved commands and rules must not become literal factual answers.
- A test run with `--documents-from` borrows existing PDFs, is never submittable, and must not be counted as a real application/submission or as proof of job-specific document quality. Saved private test assumptions are not canonical owner facts or fresh autonomy evidence.
- Hold every consistent final numbered iCIMS step before Next/Continue/Submit. Earlier profile/question saves require the existing explicit continuation and same-job/form proof; a later optional/disclosure form alone does not prove a generic Submit is safe.

**Always**
- Verify every filled value by reading it back; a required field that is unanswered, unverified, or showing a control's own prompt blocks readiness.
- Determine requiredness from the original caption bound to the control, before truncating its display text. A long
  definition must not hide its final required marker, and another question's marker must not make a neighbour required.
- Preserve full explicit question captions for planning and source binding; shorten them only for display/logs.
  Government referral, government relationship, personal/financial ties, outside work and ethics acknowledgements
  are separate declarations. Each requires its own exact owner evidence, including its definitions. A neighbouring
  Yes/No cannot support it, even through a source-resolver or answer-sheet shortcut. A boolean acknowledgement
  mentioning a manager is distinct from the manager's contact details.
- Use literal confirmations of a posting's qualifications only for that application, through its current human reply
  or its own answer sheet. Never reuse an old company-wide Yes/No for another role's unstated requirements. Explicit
  instructions to compare each new JD against evidence can still be learned.
- Treat a page whose frames or regions could not be read as not ready.
- Return a resumable `blocked_by=page_start` result when the bounded startup wait finds neither an application
  nor an opening control. Preserve the checkpoint; an empty careers shell alone never triggers challenge fallback.
- Confirm that an Add action exposed a new source-backed row before clicking Add again. Hidden native date parts
  count through their own discovered composite question; unrelated discovered required schema/latent questions remain blockers.
  Never turn a concealed control into a model question or write its answer. After filling visible questions, passively
  inspect native validation metadata: a concealed invalid control owned by an active, validating application form blocks
  readiness and a native validating Next; repeat that check at approval and immediately before dispatch. A plain script-driven
  intermediate Next may reveal later steps before this final-form check. Disabled/readonly/barred controls, inactive/utility
  forms and explicit native-validation bypasses do not imply an unanswered current question. This does not discover arbitrary
  script-only hidden requirements or prove that every server-side condition is satisfied; schemas and live validation errors
  retain their separate gates.
- Keep selected search-picker choices as partial option evidence without opening a covered search input just to
  catalogue choices. A prefill still needs an independent answer source; a different sourced answer can replace it.
  Recruitment-source policy still inspects actual referral choices before accepting a fallback.
- Before re-uploading a same-named document, replace only matching entries in that widget when their filename and
  explicit non-submitting delete control are both unambiguous. Preserve other files/widgets; an old filename alone
  never verifies a new dispatch. Unclear replacement controls block the upload.
- Record what was sent: a frozen payload and one ledger row per submission attempt; a possibly-sent application is never refilled or retried
  without reconciliation. The bounded email-code continuation below belongs to the existing attempt.
- An ordinary emailed application code may continue the same approved attempt automatically: match fresh mail to the candidate and company,
  fill only the newly identified code controls, and recheck the original approved answers, uploads and URL before one verification dispatch.
  A code is not a receipt. A changed application, ambiguous controls, rejected/missing code or actual CAPTCHA goes to human review;
  no second application attempt is created and no code is written into logs or the verification audit.
- Keep generated documents valid (one page, hard and claims checks) and tied to the posting they were built for.
- Record the SHA-256 of the actual resume template read by either writer. Before filling or submission, require it to match
  the current `DATA_DIR/templates/resume.tex`. An edited template or an older document without provenance requires a new
  `jobagent tailor` run; revalidating documents or rewriting only the cover letter cannot certify a new template.
- Compile a changed source before starting a fresh writer. A malformed locked template stops with a source error instead of
  spending model rounds on generated content that cannot repair it. The untailored source may exceed one page.
- Reject a displayed project description without sentence-ending punctuation and route it back to the project writer.
  Fitting its character budget and PDF bounds alone does not establish that the description is finished.
- Preserve SkillsFirst's written report and recommendations as feedback; it contributes no numeric score. A missing
  required numeric provider keeps the five-site average incomplete.
- Bind ATS measurements to a personal report, wait for animated scores to settle, and record provider input limits
  and actual readback. The default numeric panel is AutoApplyMax, HireFlow, SkillSyncer, ATSAlign and ATS Friendly.
- Reuse limited ATS scans only for the same resume bytes, full posting, title, company and compatible provider version.
  Preserve the original scan-row identity in cached-result provenance. A cache reuse is not a fresh website scan or
  another independent adapter-reliability observation; missing required providers still keep the average null.
- Prefer function calling for structured model output. Default network timeout is 120 seconds, and one structured
  invocation has 180 seconds total across modes/retries; explicit model settings may change those budgets.
- In the default multi-agent writer, bind semantic review to the visible candidate version. Reuse unchanged findings,
  review edited content again, and reject skills-category errors or an unavailable content review before spending ATS scans.
- Keep a locally validated resume independently of ATS availability. A failed provider leaves its score missing;
  document validity and the configured ATS warn/block policy remain separate. Later failed edits restore the exact
  accepted source, PDF, filled structure, projects and layout measurements.
- Apply the same bullet-quality, coverage, summary and serialized-structure checks to both document strategies.
  Retry an unavailable semantic review on the unchanged draft before blocking; never cache a failed review as success.
  Exhausted draft/coverage repairs may request one fresh draft with the remaining findings. Unexpected programming
  errors and invalid credentials still fail closed. Rejected drafts are retained separately in `.generation-drafts`.
- Independently adjudicate proposed default-writer critic errors against supplied document/source IDs and
  code-verified facts before treating them as defects. Uncertain findings remain blocking; deterministic quality
  and source checks cannot be voted away. A bullet that explicitly names its real stack is not rejected solely
  for also using a phrase such as "AI tools".
- Keep target-company cultural-values prose out of required Experience coverage, while preserving mixed technical
  requirements. Employer names alone do not satisfy the named-technology rule. Both document strategies can repair
  the actually displayed short project description, and reject truncated replacements within the bounded model call.
- A filled page with at least two full projects does not require repeated edits just to fit a third. The existing
  minimum-project and blank-space acceptance checks still apply. If an opt-in incremental draft cannot pass its
  bounded repairs, retain its evidence and try the established writer, recording the actual strategy explicitly.
  The requested ATS panel then runs once on the final valid resume. Changed source inputs and configuration or
  programming errors never trigger this fallback; a fallback is not an incremental performance success.
- Project writers and reviewers share one source policy: numerical repository results/counts need that repo's
  evidence; use qualitative outcomes when none are supplied. Work-experience estimate permissions do not create
  project benchmarks. The independent reader sees the same README excerpt as the project writer. Long repairs
  may retain a useful complete-sentence prefix within the existing display budget, without cutting words or
  inventing final punctuation; otherwise the model must shorten the text.
- Retry an invalid cover-letter stage without rebuilding an unchanged valid resume. Prefer a compiled one-page
  letter, retain its exact PDF instead of recompiling it at publication, and require its header to match the final resume.
  Changed generation code, project metadata or layout measurements invalidate the corresponding workflow cache.
- The exact employer name from a bullet's own source role is identity context, not academic/unpaid wording or
  duplicated work. Other academic wording and genuinely repeated duties still fail the same checks. Concerns
  about unchanged template role headers (including concurrent dates) are source-input advisories, bound to that
  exact role; newly generated duration/date claims remain subject to blocking source checks.
- Writers and reviewers receive the same Experience drafting policy and per-bullet estimate metadata. Tagged
  work-impact estimates may await candidate confirmation; missing original measurements alone do not contradict
  that drafting permission. Protected identities/dates/credentials, cross-employer attribution and project-source
  requirements remain enforced. A generic domain phrase such as "for SaaS products" does not assert an employer.

**Learning is advisory.** Recommendations appear only at declared looks (100, 200, 400, 800, 1600 resolved applications); behavior switches are off by default; the site-mix switch is unsupported.

**Related skills.** The skill graph may put a skill on the resume only when your own files already show you have it; skills it finds that your files do not show are listed for you and never added.
