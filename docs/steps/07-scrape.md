# Step 7 — Reading job postings, portal memory

## Run it

```bash
docker compose exec agent jobagent scrape URL [URL ...] [--file urls.txt] [--workers 5] [--refresh]
docker compose exec agent jobagent step scrape-check                                        # 5 ATS families
docker compose exec agent jobagent step scrape-check --urls-file /app/tests/e2e/scrape_urls_testcsv.txt   # test.csv companies
```

Output per posting: `outputs/<company>/<job-id>/jd.json` + `jd.md`, a row in `jobs` (state/jobs.sqlite), and portal
notes in `state/portals/<portal>.json/.md`.

A posting already in `jobs` is not read again (unless `--refresh`); if its job folder is gone (deleted or moved), the
folder is written again from the stored copy (`jd.json`, `jd.txt`, `jd.md`) and the log says so. To start a job from
scratch, delete its `jobs` row (and its `ats_runs` / `applications` rows) as well as the folder.

Gate (automated part) passed 2026-10-22: Greenhouse (Stripe), Lever (Palantir), Ashby (OpenAI), Workday (NVIDIA),
amazon.jobs, plus the `data/test.csv` companies — General Mills (Workday), KPMG (own site), DOWL (UKG UltiPro), Intel
(Workday), Cafe Valley (own site). All complete, second pass reused the portal notes; 5 postings in 31–45 s.

## `jd.txt` — the posting exactly as written

`outputs/<company>/<job-id>/jd.txt` (and `jobs.jd_text`) is the job description converted from the posting's own
HTML with no model involved: headings, `- ` bullets and paragraphs in their original order; scripts, hidden elements
and navigation removed. Linked job-description files (`.pdf`/`.docx`, not terms/privacy) are appended verbatim under
`[Attachment: …]`. The ATS step (10) submits this text unchanged.

Source choice: the page's description element (keeps headings) unless it is clearly thinner than the schema.org
JSON-LD description — JSON-LD was only Cafe Valley's overview and lost Lever's headings.

Sections: headings are `<h1-6>`, any short all-bold block (however nested — Workday), or a short `label:` line right
before a list. Recognised headings get fixed labels from rules (minimum/required/need to see → basic;
preferred/nice to have/stand out/thrive → preferred; what you'll (be) do(ing)/duties → responsibilities; who you
are/what we value → values; benefits/you'll enjoy; technologies we use → skills). Only unrecognised headings and
prose-only sections go to the fast model (temperature 0). List fields are filled with section items verbatim.
Folder ids come from the URL (gh_jid, jobId, opportunityId, Workday JR…, /jobs/N, UUIDs).

## Postings that can't be applied to

`tools/availability.py` checks every posting before any model call, cheapest signal first:

| Signal | Kind |
|---|---|
| The page answers HTTP 404 / 410 | `not_found` |
| schema.org JobPosting `validThrough` is in the past | `expired` |
| The page says so: "no longer accepting applications", "this job has expired", "position has been filled", "the job you are looking for…" | `closed` / `expired` / `not_found` |
| "You have already applied" | `already_applied` |

A page that still offers an Apply action only counts as closed when the sentence is near the top, so a footer
mentioning filled positions doesn't close an open posting.

What happens:

- `jobagent scrape` skips the posting, records it in `jobs` (`status` closed / already_applied, `notes` = the
  page's own sentence), prints the reason, and moves on to the other URLs. When **no** posting is left it exits with
  code **3**, so `scrape && research && tailor && submit` stops there. A posting recorded as unavailable isn't
  opened again (use `--refresh` to re-check it).
- `jobagent tailor`, `apply` and `submit` exit with code 3 before doing anything when the job's posting is recorded
  as unavailable (no 45-minute tailor for a closed job).
- While applying (step 12), a closed page reached through the scraped apply link sends the agent back to the posting
  and its own Apply button first: GoDaddy's saved apply link was a stale requisition page (HTTP 404, "no longer
  accepting applications") while the posting itself was open (`validThrough` 2027-02-04) with the application form
  on the page. Only when the posting itself is closed does the run stop; the job and the application are recorded
  as `closed` and nothing is filled or sent.
- A run over many postings (step 16) catches `availability.Unavailable` per job and continues with the next one.

## Pipeline

1. Navigate in a throwaway Chrome session (public postings don't need the signed-in profile), with backoff and the
   challenge hand-off from step 2.
2. schema.org `JobPosting` JSON-LD if present.
3. Richest text block — the remembered selector first, then known per-ATS candidates; vision model if the text is thin.
4. The configured fast model fills the schema; missing locations/company/title come from JSON-LD; the planner model
   is only a fallback.
5. The page's own bullets, grouped by heading (minimum/required → basic, preferred/nice-to-have → preferred, what
   you'll do → responsibilities, who you are/what we value → values, technologies we use → skills, benefits),
   replace the model's lists using the source wording; model items duplicating a page bullet of another list are dropped, except that the technical-skill index intentionally overlaps the requirements.
6. `--workers N` postings in parallel; postings already in `jobs` are skipped unless `--refresh`.

## Learned while building

- In the original scrape benchmark, one giant-model call per posting (~2 min) dominated the time; the fast model was 8x quicker with the same fields. This is historical evidence, not a universal current speed claim.
- Models drop or misfile bullet lists (Stripe's "Minimum requirements", Lever's "What We Value"): take lists from the DOM.
- Workday JSON-LD carries legal entity names ("2100 NVIDIA USA"): ask for the brand name.
- Lever's location sits outside the description block: fill it from JSON-LD instead of escalating models.
- The single signed-in Chrome profile must be used one run at a time: `state/browser.lock` queues runs.
- Cafe Valley's job site has a `?blackhole=` honeypot link: discovery (step 14) must never crawl every link.
- A deleted job folder whose posting was still in `jobs` was skipped as "already read", so `tailor` found no
  `jd.json` (2026-11-07, General Mills): a missing folder is now written again from the jobs table.

## Grounding the extracted lists (2026-11-29, step 7 audit follow-up)

An independent read of five saved postings (Lever, Greenhouse, Workday, Ashby, Amazon; `outputs/verification/completion-
20261129/claude-jd-audit/REPORT.md`) found no omitted requirements but a few unfaithful list items. `scrape.ground_lists()` now runs
after the section labelling:

- literal bullet markers (`- `, `• `, `1. `) are removed from every list item;
- legal-disclaimer SENTENCES ("X is an equal opportunity employer", "does not discriminate on the basis of …", "all qualified
  applicants will receive consideration …", "we participate in E-Verify", "if you need a reasonable accommodation …") never stay in a
  qualification or duty list; real duties that mention the same topics (e.g. "Implement E-Verify compliance checks") stay;
- a qualification the model supplied for a list no page section was labelled for is dropped when its only real source is a
  responsibility bullet that reads as work (Everpure's "Assist in Drafting Emergent Architectural Standards …" became "Experience in
  establishing …"). Page-labelled lists, headless or unknown-heading prose, and duty lines that state a requirement (years,
  experience, degree, knowledge of, must, required, …) are never removed;
- a `values` item is kept only when one line of the posting affirms it (whole-text, untruncated; a negated mention such as "we do
  not value …" does not count). Amazon's values were all supported and are kept;
- a basic qualification that also says "preferred" / "a plus" (Arrive: "… C#/.Net and React experience preferred") is kept as written
  and flagged for review in `jd.source.json` `review_flags`;
- `seniority = staff` is not derived from the generic title "Member of Technical Staff" alone.

Every change is written to the portal notes ("grounding: …").

The visible text of known header or side panes that a description-only selector leaves out (Ashby's left pane with title,
location and compensation; Lever and Workday headers; hidden panes skipped) is captured BEFORE extraction and given to the model
as separate public metadata (capped at 3,000 characters so it can never push the posting text past the input limit).
`jd.source.json` is saved next to `jd.txt` with that same capture, the page's JSON-LD JobPosting, its visible primary headings,
the content selector, the review flags and the SHA-256 of `jd.txt`. `jd.txt` itself stays exactly the posting text.


## Posting semantics correction (3 December 2026)

Technical skills remain an overlapping index: a required bullet such as Java must not erase Java from `technical_skills`.
The duty-to-qualification check evaluates the supporting sentence rather than accepting an unrelated proficiency cue elsewhere
in a long paragraph. Conditional duties do not become preferred experience merely because a model rewrites them that way.

`pay_range.basis` records base or total compensation when the posting explicitly labels a recognised range. Additional ranges
stay in `other_pay_ranges`, with their original amount text and a review flag. Differing base/location ranges leave the primary
range unset instead of choosing an arbitrary one. Total-only evidence is not accepted for a base-salary or unspecified salary
answer. Currency, period and basis that cannot be established remain unknown; the parser does not understand every pay format.
The original `jd.txt` is preserved and source flags remain available in `jd.source.json`.

The captured regression and surrounding JD/salary tests pass 202 cases; native re-extraction of both SAP postings confirms
separate base/combined ranges and preserved technology indexes. This does not establish that every description summary is
perfect: degree-dependent Bachelor/Master experience paths are now copied from source-backed qualifications into the experience summary instead of being collapsed into a numeric range. Other summary wording still needs review. See `PORTAL_VALIDATION.md` for the distinct application-filling acceptance gates.
