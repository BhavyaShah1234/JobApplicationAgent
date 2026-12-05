# Document-generation reliability verification

Verification date: 5 December 2026 UTC / 4 December Phoenix. This report concerns
document generation, not portal filling or submission. No applications were
submitted and no external ATS scans were spent.

## Seven requested West Pharmaceutical roles

All seven selected attempts produced a one-page resume and a one-page cover
letter through the installed `jobagent tailor … --force --no-ats` command.
Each pair passed 18 saved-file checks and manual inspection of both final PDFs.
The owner subsequently approved the newly generated resumes and cover letters,
completing Step 9’s bounded document acceptance. This approval is bound to the eight
presented PDF/TeX pairs in
`outputs/verification/dashboard-closeout-20261205/owner-document-approval.json`.
It is not independent verification of employment history, eligibility, complete
keyword matching or authorization to submit applications. Current release-wide
verification and deployment remain separate.

| Req | Role/location | Total wall | Resume, including its substeps | Cover letter |
|---|---|---:|---:|---:|
| 76800 | Applied AI/data science, Dublin | 676.49 s | 633.85 s | 28.51 s |
| 76262 | Data science/engineering, Exton | 272.26 s | 226.37 s | 30.92 s |
| 76379 | Automation, Tempe, first posting | 330.33 s | 291.33 s | 25.16 s |
| 74749 | Automation, Williamsport | 396.93 s | 354.07 s | 28.11 s |
| 75688 | Automation, Tempe, second posting | 571.92 s | 528.11 s | 29.57 s |
| 76491 | Software/Azure, Bengaluru | 392.33 s | 348.35 s | 29.65 s |
| 75931 | IT support, Horsens | 449.79 s | 404.08 s | 31.22 s |

For these selected successful attempts, the mean is **7 min 21 s**, median
**6 min 37 s**, and range **4 min 32 s–11 min 16 s**. Their combined wall time is
51 min 30 s. That is not the total investigation time: failed runs, deliberately
stopped runs, manually rejected packets, tests, builds and inspections are
recorded separately rather than removed from the evidence.

Repository checking took 0.42–1.16 s with **105 warm repository cards** and no
card analysis. Project selection took 17.67–23.67 s inside resume generation;
some project work overlaps other stages. The selected runs performed 11–35
resume compilations each. Cover-letter time includes its compilation. Do not
add these nested stage times to the resume total. Native startup and CLI
overhead account for roughly another 13–15 s of total wall time; this is not
browser application time.

These were sequential engineering verification runs with reused company
research and evolving private graph/cache state, not a randomized old/new
benchmark. They do not establish universal speedup, higher ATS scores or
improved interview rates. Dublin remained a slower recovery case.

The original **Vision Engineer 76046** failure case also completed on the native
command in **752.78 s (12 min 33 s)** with both PDFs checked manually and all 18
saved-file checks passing. It is additional to the seven-role timing summary.
Its current template/caches/configuration differ from the initial historical
failure, so this proves a successful regression run, not a controlled speed ratio.
The original copy remains untouched; the new pair is in
`outputs/document-requests/west-vision-regression-20261205/`.

All seven frozen selected snapshots were subsequently read back using the same
`48160c2` image, with **7/7 passing**, without changing their bytes or overwriting
their original proofs. Generation revisions differ because fixes were made
during this investigation; common readback is not seven fresh generations on
the final revision.

## Failures corrected

| Component | Correction and reason |
|---|---|
| Experience coverage | Ordinary PPE/attendance/policy conditions, empty “other duties” boilerplate, standalone overall tenure and personal certification preferences no longer demand invented past accomplishments. Mixed technical duties and certification engineering/audits remain eligible. Raw JDs remain unchanged. |
| Coverage recovery | Both generation strategies resolve missing required annotations before spending summary/review calls; a bounded targeted repair can fall back to a full experience rewrite. Accepted coverage is still annotation-based, not proof that every literal JD phrase appears. |
| Repair validation | Wording-only edits inherit their exact duty annotations; useful partial quality progress is retained, while lost coverage, new defects, wrong targets and cosmetic no-progress edits are rejected. Quoted bullet text does not change the identity of an existing rule. |
| Repair batching | Multiple findings for one bullet request one fix. The prompt and schema share an eight-target budget and defer additional targets. This avoids duplicate-target and oversized repair responses. |
| Model feedback | Length feedback includes the rejected text and character count; feedback survives output-method switches. Target/coverage errors identify actual indices. A real client-boundary regression prevents unsupported validator arguments leaking into the provider call. |
| Semantic handoff | Critic quotes remain attached through adjudication and are bound to unique current role/bullet targets. Source-only project features cannot become accused displayed claims. A job-family stereotype is not itself a factual contradiction. Semantic reviewers remain fallible. |
| Formal qualifications | Direct checks reject the observed explicit possession/completion forms when no positive owner-resume source exists. Tool knowledge, a JD preference, a comment, negation or another person's qualification is not evidence. Letters cannot borrow proof of one named credential for another. Other formulations still need semantic/manual review. |
| Previous-role worksites | Explicit target city/site/office/facility references need that previous role's source, not another role or the target JD. The check does not change applicant addresses or infer residence. |
| Skills and graph | Optional padding cannot silently delete baseline terms or graph additions. Owned .NET, Java, Kubernetes and alerting additions were observed and retained. Self-tool duplication such as `AutoCAD (AutoCAD)` is suppressed. This does not guarantee every JD keyword is included. |
| Own-source projects | Infeasible model sentence selections recover whole sentences from the same repository; unusable source cards are excluded. Readable titles use that project's own source identity. Repository refresh is account-bound and reused within a generation's bounded recovery. |
| Reviewer configuration | Document reviewer/repository model roles are separate from planning and inherit the writer by default. Optional visual review has a deadline and records unavailable/stale results instead of claiming a clean final PDF. Final PDFs were inspected manually. |
| Artifact publication | A cover letter binds to the exact final resume TeX/PDF; changed inputs invalidate publication and stale outputs are removed. Legacy candidate restoration preserves coherent content, files and layout metadata. Both degrees and the owner's current template are checked. |
| Conflicting recipient data | Dublin's title says `IE`, while the employer's location line says `US`. The letter uses their shared city and logs the conflict; it does not invent a country or silently rewrite the raw JD. |

## Evidence that the checks reject real defects

The Horsens native run on `8cb39a1` reported VALID, but manual PDF inspection
found unsupported Microsoft certification, CCNA training and vSphere
certification. It was rejected, not counted as accepted. The unchanged frozen
packet subsequently failed all three new direct qualification checks.

The next packet on `bb788d1` no longer claimed those qualifications, but still
assigned the target Horsens site to a past employer. It too was rejected. The
unchanged frozen packet failed the new worksite check. The final accepted
Horsens pair on `260c1f3` passes both protections and manual PDF review. This
distinction is why native VALID alone is not represented as factual validation.

An Exton attempt on `2036f6a` failed after 971.31 s; the repaired attempt on
`fb2d420` completed in 272.26 s. The JD/profile/template/models matched, but
provider latency and private state were not experimentally held constant.
Williamsport's 1062.36 s mechanically successful attempt was manually rejected
for duplicated skill text; its corrected selected run took 396.93 s. These are
specific before/after observations, not a universal speedup estimate.

## Remaining limits

- Draft work claims and generated impact estimates still need owner review.
  Neither a model judgment nor an estimate tag proves historical accuracy.
- Counts, durations and percentages appear across the packet set. Exton and
  Dublin remain percentage-heavy; format variety is not guaranteed per resume.
- The finite metric parser is not a proof of every value's provenance. Review
  the complete bullet: the Vision draft's `from 4 weeks to 2` flags `4 weeks` in
  estimate metadata, and its implicit second quantity also needs confirmation.
- Literal skill gaps remain: Exton 5, Bengaluru 10, Dublin 20, Horsens 1. The
  three automation resumes have no missing literal skills under this checker.
  Some gaps are spelling/implementation equivalents; others are omitted terms.
  A separate normalized phrase check over every rendered PDF confirms these
  counts; unlike the filled-content heuristic, it includes category headings
  and project text. Vision's `machine vision` appears in a heading and its
  rendered-PDF gap count is zero. Aliases and line hyphenation remain limits.
  These unscored tests do not establish complete keyword coverage or ATS gains.
- Horsens requires Danish, which is not established by the saved profile and
  is not claimed. Generating its documents does not establish eligibility.
- Dublin's source country conflict remains in the raw input for review.
- Optional vision was unavailable or covered an earlier draft on several runs.
  Manual inspection covered the final PDFs instead.
- The latest runtime fast tier passed **4,050 tests in 125.24 s**, with
  `test_docstring_audit.py` explicitly excluded and 3,828 browser/simulation
  tests deselected. Source `48160c2` passed **733 installed generation tests**.
  The audit was run separately: **2 failed, 1 passed**, reporting 600 undocumented
  names against baseline 506, principally in earlier portal/auth modules. The
  baseline was not relaxed. A current full non-e2e suite has not passed;
  production remains on the earlier release. Latest candidate build/parity
  metadata is at `outputs/verification/portal-queue-completion-20261202/latest-verified-candidate.json`.

## Local evidence and reproduction

- Review PDFs and per-packet advisories:
  `outputs/document-requests/west-seven-20261205/<req>-<location>/`.
- Accepted matrix, full attempt history, model traces and stage timings:
  `outputs/verification/document-reliability-20261205/` (`accepted.json`,
  `results.json`, `results.md`, and `runs/`). These private artifacts are not
  committed into the repository.
- Common final readback: `common-validator-readback-48160c2/result.json`.
  Rendered keyword check: `rendered-keyword-audit.json`.
- Frozen negative proofs:
  `runs/1448044233-8cb39a1/revalidated-bb788d1/` and
  `runs/1448044233-bb788d1/revalidated-260c1f3/`.
- The harness runs the installed Typer CLI with no source/test mounts, private
  data/state/output directories, unchanged owner inputs and no submissions.
  Its passive observer delegates the actual Voyager calls unchanged.
- Test coverage is in `tests/unit/test_document_reliability_repairs.py`,
  `test_llm_structured.py`, `test_generation_reliability.py`,
  `test_generation_failure_boundaries.py` and the existing document suites.

For an existing scraped job, the normal generation command is:

```bash
docker exec -it jobagent jobagent tailor outputs/<company>/<job-id> <company> --force --no-ats
```

`--force` requests new artifacts. `--no-ats` intentionally skips external
scoring; it does not bypass content/layout checks. The command requires the
tested image to be deployed, current mounted owner files, company research and
an accessible configured Voyager writer. It does not fill or submit a form.
