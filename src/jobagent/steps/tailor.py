"""Step 9: tailor the resume for one scraped job and write a review report.

    jobagent tailor outputs/<company>/<job-id> <company-slug>

Projects come from GitHub repo cards (tools/projects); Experience, Summary and Technical Skills from the JD
(tools/tailor), in up to 5 rounds that keep the best one-page result. Writes resume.tex/.pdf, filled.json (the
model's output) and changes.md (estimated metrics to confirm, where each JD item went, projects and skills chosen),
then the matching cover letter (cover_letter.tex/.pdf).
"""

import json
import re
import sys
import time
from pathlib import Path

from jobagent.log import with_context
from jobagent import llm
from jobagent.config import get_settings
from jobagent.state import JobDescription
from jobagent.tools import github
from jobagent.tools import layout
from jobagent.tools import projects as P
from jobagent.tools import tailor as T
from jobagent.tools.vault import optional_secret


# Visual-review findings the code checks can't see; the others (blank space, short lines) the code measures itself
VISUAL_ONLY = {"odd_characters", "overlap", "overflow", "alignment"}


def report(r, jd, f, pages, problems, uncovered, missing, warn, rounds, filled_in=(), proj=None) -> str:
    items = T.jd_items(jd)
    need = sum(n == "REQUIRED" for _, _, n in items)
    lines = ["# Resume fill — review", "", f"- Pages: **{pages}**", f"- Rounds: {' → '.join(rounds)}",
             f"- Locked parts (header, section names, role subheadings, Education): "
             f"{'unchanged ✅' if not any('LOCKED' in p for p in problems) else 'CHANGED ❌'}",
             f"- Required JD items covered by new bullets: **{need - len(uncovered)}/{need}**"
             + (f" (missing: {uncovered})" if uncovered else ""),
             f"- JD tech-stack items not found verbatim anywhere: {', '.join(missing) or 'none'}"]
    mix = T.metric_mix(f)
    lines += [f"- Result mix (information only, not a check; a bullet with several kinds counts in each): {mix['bullets']} bullets: "
              f"{mix['percent']} percentage, {mix['quantity']} count/volume/duration, {mix['other']} other figure, {mix['qualitative']} qualitative", ""]
    dups = T.duplicates(r, f, substantive=True) + T.quality(r, jd, f)
    if problems or warn or dups:
        lines += ["## Problems", ""] + [f"- {p}" for p in problems + warn + dups] + [""]
    ph = [b.text for e in f.roles for b in e.bullets if T.PLACEHOLDER.search(b.text)]
    if ph:
        lines += ["## Placeholders left unfilled", ""] + [f"- {t}" for t in ph] + [""]
    est = [(e.role, b) for e in f.roles for b in e.bullets if b.estimated]
    if est:
        lines += ["## Estimated metrics — confirm or replace with your real figures", "",
                  "| Role | Estimated | Bullet |", "|---|---|---|"]
        lines += [f"| {r.roles[i].company} | {', '.join(b.estimated)} | {b.text.replace('|', '/')} |" for i, b in est]
        lines.append("")
    if filled_in:
        lines += [f"## Topped up from your original resume (roles with < {T.MIN_BULLETS} bullets)", "",
                  "| Role | Original bullet (verbatim) | JD similarity |", "|---|---|---|"]
        lines += [f"| {r.roles[i].company} | {t.replace('|', '/')} | {sc:.2f} |" for i, t, sc in filled_in]
        lines.append("")
    lines += ["## Model's notes", "", f.notes, "", "## Summary", "", T.to_plain(f.summary), ""]
    for e in sorted(f.roles, key=lambda e: e.role):
        role = r.roles[e.role] if e.role < len(r.roles) else None
        lines += [f"## {role.title if role else '?'} — {role.company if role else '?'}", "",
                  "| # | Bullet | JD duties | Source | Estimated |", "|---|---|---|---|---|"]
        for j, b in enumerate(e.bullets):
            src = ("original, topped up" if not b.duties else f"original ({b.original}), reworded") \
                if b.original is not None else "new"
            lines.append(f"| {j + 1} | {b.text.replace('|', '/')} | {', '.join(map(str, b.duties))} | {src} | {', '.join(b.estimated) or '—'} |")
        lines.append("")
    lines += ["## JD item → where it went (new bullets; originals don't count)", "",
              "| # | Kind | Need | JD item | Role(s) |", "|---|---|---|---|---|"]
    for i, (kind, text, need_) in enumerate(items):
        where = sorted({r.roles[e.role].company for e in f.roles for b in e.bullets
                        if i in b.duties and b.original is None and e.role < len(r.roles)})
        lines.append(f"| {i} | {kind} | {need_} | {text[:100].replace('|', '/')} | "
                     f"{'; '.join(where) or ('**not covered**' if need_ == 'REQUIRED' else '—')} |")
    if proj:
        lines += ["", "## Projects (from GitHub repo cards)", "", proj.notes, "",
                  "| Project | Repo | Owner | Relevance | Card (kind, substance, had README) | Paragraph |",
                  "|---|---|---|---|---|---|"]
        for e in proj.entries:
            sc, c = next((sc, c) for sc, c in proj.candidates if c["full_name"] == e.repo)
            lines.append(f"| {e.title} | {c['url']} | {'you' if c['owned'] else e.repo.split('/')[0]} | {sc:.2f} | "
                         f"{c['kind']}, {c['substance']}/5, {'yes' if c['had_readme'] else 'no'} | "
                         f"{e.paragraph.replace('|', '/')} |")
        lines += ["", "Other candidates considered: " + ", ".join(
            f"{c['full_name']} ({sc:.2f})" for sc, c in proj.candidates if c["full_name"] not in
            {e.repo for e in proj.entries})]
    old = {x.strip().lower() for _, v in r.skills for x in T._split_items(T.to_plain(v).rstrip("."))}
    lines += ["", "## Technical Skills (regenerated)", ""]
    for s in f.skills:
        lines.append(f"- **{s.category}**: " + ", ".join(
            re.sub(r"[^,()]+", lambda m: m.group(0) + (" *(yours)*" if m.group(0).strip().lower() in old else ""), x)
            for x in s.render()))
    return "\n".join(lines) + "\n"


def letter_report(cl: dict) -> str:
    lines = ["", "## Cover letter", "",
             f"- Template: `{cl['template']}`; header identical to the resume's: "
             f"{'yes ✅' if cl['header_matches_resume'] else 'NO ❌'}",
             f"- {cl['words']} words; consistency with the resume: "
             + ("all numbers and technologies found in the resume/posting/company profile ✅" if not cl["issues"]
                else "problems: " + " | ".join(cl["issues"])), ""]
    for k, p in enumerate(cl["letter"].paragraphs, 1):
        lines += [f"**Paragraph {k}** — based on: " + "; ".join(f"“{e}”" for e in p.evidence), ""]
    return "\n".join(lines) + "\n"


def cover_letter(job_dir: str | Path, company_slug: str, log=print, *, incremental=False) -> dict:
    """Write cover_letter.tex/.pdf from the job's (final) resume.tex; also usable after editing the resume."""
    from jobagent.tools import cover_letter as CL

    s = get_settings()
    job_dir = Path(job_dir) if Path(job_dir).is_absolute() else Path("/app") / job_dir
    from jobagent.tools.job_context import SourceGuard
    from jobagent.tools import research
    guard = SourceGuard([job_dir/name for name in ('resume.tex','resume.pdf','filled.json','projects.json','jd.json','jd.txt')] +
        [s.state_dir/'companies'/f'{company_slug}.md', s.state_dir/'companies'/f'{company_slug}.json', CL.template_path(),
         s.data_dir/'templates'/'resume.tex', s.data_dir/'master_profile.yaml', s.data_dir/'applicant.yaml'])
    jd = JobDescription.model_validate_json((job_dir / "jd.json").read_text())
    company = research.validated_cached_markdown(jd.company, expected_slug=company_slug)
    writer = llm.writer(8000)
    cl = CL.write(job_dir, jd, company, writer, log=log, **({'incremental':True} if incremental else {}))
    try:
        guard.check()
    except RuntimeError:
        from jobagent.tools import documents
        documents.begin_rewrite(job_dir)
        raise
    changes = job_dir / "changes.md"
    text = changes.read_text() if changes.exists() else ""
    text = text.split("\n## Cover letter\n", 1)[0].rstrip("\n") + "\n"  # replace an earlier letter's section
    changes.write_text(text + letter_report(cl))
    return cl


def main(job_dir: str, company_slug: str, rediscover: bool = True, ats: bool = True, ats_sites=None,
         log=None, letter: bool = True) -> dict:
    """Tailor one job end to end (resume, then cover letter); returns a summary for checks."""
    from jobagent.tools import documents
    log = log or (lambda m: print(m, flush=True))
    s = get_settings()
    job_dir = Path(job_dir) if Path(job_dir).is_absolute() else Path("/app") / job_dir
    jd = JobDescription.model_validate_json((job_dir / "jd.json").read_text())
    from jobagent.tools import research
    from jobagent.tools.job_context import SourceGuard
    company_guard = SourceGuard([s.state_dir/'companies'/f'{company_slug}{ext}' for ext in ('.json', '.md')])
    company = research.validated_cached_markdown(jd.company, expected_slug=company_slug)
    template_text = (s.data_dir / "templates" / "resume.tex").read_text()
    documents.validate_template(template_text)
    r = T.parse(template_text)
    from jobagent.tools import skillgraph as SG
    graph = SG.for_tailor(job_dir, jd, r)                       # related skills (step 4c) and this job's review artifact
    SG.guard_resume(r, job_dir)
    log(f"template: {len(r.roles)} roles; JD: {len(T.jd_items(jd))} JD items, {len(jd.technical_skills)} skills")
    fill_model, fill_schema = llm.writer(16000), T.filled_schema(r)
    proj = None
    if P.projects_span(r.tex):
        t0 = time.monotonic()
        writer = llm.writer(8000, timeout=300)
        token = optional_secret("github", "token")
        proj = P.choose(r, jd, writer, github.profile_user(r.tex), token, rediscover=rediscover, log=log)
        log(f"projects: {time.monotonic() - t0:.0f}s chose " + ", ".join(e.repo for e in proj.entries))
        all_projects = list(proj.entries)
    education = r.tex[r.tex.index("\\section{Education}"):r.skills_span[0]]
    def render(f):
        """LaTeX for this round's content (all chosen projects, dropping the least relevant only as far as needed
        to fit one page), compiled. Returns (tex, problems, pages, err)."""
        tex, problems = T.apply_fill(r, f)
        if not proj:
            return (tex, problems, *T.compile_pdf(tex, job_dir))
        if education not in tex:
            problems.append("LOCKED PART CHANGED: Education")
        base = tex
        # Full paragraphs first; a short form only squeezes in one extra project (P.layouts)
        for k, n_short in P.layouts(len(all_projects)):
            proj.entries = all_projects[:k]
            proj.short = frozenset(e.repo for e in all_projects[k - n_short:k])
            tex = P.apply(base, proj.block())
            pages, err = T.compile_pdf(tex, job_dir)
            if err or (pages == 1 and P.project_layout_ok(job_dir / "resume.pdf")):
                break
        if len(proj.entries) < len(all_projects):
            log(f"  {len(proj.entries)} of {len(all_projects)} projects fit")
        if proj.short:
            log(f"  {len(proj.short)} project(s) in short form to fit")
        return tex, problems, pages, err

    def repair(f, dups, attempt):
        """Rewrite only the flagged bullets (up to 2 passes); keeps a pass only if it doesn't make things worse."""
        nonlocal tex, problems, pages, err, uncovered, missing, warn
        for k in range(1, 3):
            t0 = time.monotonic()
            trial = f.model_copy(deep=True)
            try:
                fixes = llm.structured_invoke(writer_model, T.Repair, T.build_repair_prompt(r, jd, trial, dups), log=log)
            except Exception as e:
                log(f"round {attempt} repair {k}: model error {type(e).__name__}")
                return f, dups
            T.apply_repair(trial, fixes)
            new_dups = T.duplicates(r, trial) + T.quality(r, jd, trial)
            new_unc, new_missing, new_warn = T.fill_checks(r, jd, trial, max_bullets)
            new = render(trial)
            log(f"round {attempt} repair {k}: {time.monotonic() - t0:.0f}s {len(new_dups)} bullet issues, "
                f"{len(new_unc)} items missing → {new[2] or 'compile error'} page(s)")
            if (new[2] == 1 and not new[3] and set(new_unc) <= set(uncovered)
                    and len(new_dups) < len(dups)):
                f, dups = trial, new_dups
                tex, problems, pages, err = new
                uncovered, missing, warn = new_unc, new_missing, new_warn
                if not dups:
                    break
        return f, dups

    writer_model = llm.writer(3000)  # a repair answer is <= 8 bullets; a looping model stops sooner
    max_bullets, feedback, rounds, last_ok = 14, "", [], None
    # The template's own skills (its Technical Skills section): candidates to fill half-empty skills lines
    template_skills = [t.strip() for _, items in r.skills for t in re.split(r",(?![^()]*\))", T.to_plain(items))
                       if 1 < len(t.strip()) <= 40]
    for attempt in range(1, 6):
        from jobagent.log import progress
        progress(log, "documents", "running", "Resume draft round", attempt, 5)
        t0 = time.monotonic()
        try:
            f = T.to_filled(r, llm.structured_invoke(fill_model, fill_schema,
                                                     T.build_fill_prompt(r, jd, company, max_bullets, feedback, graph=graph), log=log))
        except Exception as e:  # timeout / token limit on a slow round: try the next round, keep the best so far
            rounds.append(f"model error ({type(e).__name__})")
            log(f"round {attempt}: {time.monotonic() - t0:.0f}s model error {type(e).__name__}: {str(e)[:120]}")
            continue
        filled_in = T.backfill(r, jd, f)
        dups = T.duplicates(r, f) + T.quality(r, jd, f)
        uncovered, missing, warn = T.fill_checks(r, jd, f, max_bullets)     # F18: only what that many bullets can hold
        tex, problems, pages, err = render(f)
        if dups and pages == 1 and not err:
            f, dups = repair(f, dups, attempt)
        n = sum(len(e.bullets) for e in f.roles)
        rounds.append(f"{n} bullets ({len(filled_in)} topped up), {len(dups)} bullet issues, {len(uncovered)} duties missing → "
                      f"{pages or 'compile error'} page(s)")
        log(f"round {attempt}: {time.monotonic() - t0:.0f}s {rounds[-1]} {err}")
        asks = []
        if err:
            asks.append(f"The LaTeX failed to compile: {err}.")
        if uncovered:
            asks.append(f"These REQUIRED JD item indices are not covered by any NEW bullet (originals don't count): "
                        f"{uncovered}. Cover each with a new bullet.")
        if pages and pages > 1:
            asks.append(f"The resume came out {pages} pages; it must be ONE. Keep every REQUIRED item covered but merge "
                        "related duties, drop the least relevant bullets from roles above their target and shorten every "
                        f"bullet to ONE line (about {T.BULLET_TARGET} characters, at most {T.BULLET_MAX}); never below {T.MIN_BULLETS} bullets per role; "
                        "give each tools_for entry at most 2 tools (never drop posting terms).")
            max_bullets = max(T.MIN_BULLETS * len(r.roles), n - 2)
        if len(missing) > 3:
            asks.append(f"These posting skills appear nowhere; add them as skill items: {missing}.")
        if dups:
            asks.append("Fix these bullets. Repeats: rewrite the second of each pair with different wording, angle and "
                        "tool/result. Academic wording, no technology or no result: rewrite as a professional technical "
                        f"accomplishment with named tools and a result (at most {T.MAX_NO_RESULT} bullet in the whole resume may "
                        "lack a result), or replace it with another duty: "
                        + " | ".join(dups))
        from jobagent.steps import multi_agent
        summary_problems = multi_agent.summary_issues(f.summary, bool(pages and pages > 1))
        if not multi_agent._title_prefix(f.summary, jd.title):
            summary_problems.append(f"Open the Summary with the exact posting title: {jd.title}")
        asks.extend(summary_problems)
        if pages == 1 and not err:
            # How the page reads (rendered PDF): blank bottom, wasted lines, half-empty skills lines. Project
            # paragraphs are fixed before the rounds, so their length is reported but isn't the rounds' to fix.
            T.compile_pdf(tex, job_dir)  # the accepted version (a rejected repair trial may be on disk)
            lay = layout.check(job_dir / "resume.pdf")
            lay_issues = [i for i in lay.issues if not i.startswith("the project")]
            visual = []
            if not dups and not lay_issues:  # a reader's eye on a page the code checks pass
                visual = [v for v in layout.review(job_dir / "resume.pdf", log=log)
                          if v.split(" ", 1)[0] in VISUAL_ONLY]
            log(f"round {attempt}: layout {len(lay_issues)} issue(s), visual {len(visual)}")
            score = (len(dups) + len(uncovered) + len(summary_problems) + len(problems),
                     len(uncovered), len(dups), len(lay_issues) + len(visual),
                     -len(proj.entries) if proj else 0)
            if last_ok is None or score < last_ok[8]:  # keep the best one-page round
                last_ok = (f.model_copy(deep=True), list(uncovered), list(missing), list(warn),
                           list(problems), pages, list(filled_in), tex, score,
                           ([entry.model_copy(deep=True) for entry in proj.entries], set(proj.short)) if proj else None,
                           lay.issues + visual,
                           {name: (job_dir/name).read_bytes() for name in ('resume.pdf','resume.layout.json')
                            if (job_dir/name).is_file()}, max_bullets)
            if not uncovered and not dups and not summary_problems and not problems and not lay_issues and not visual:
                break
            if lay_issues or visual:
                pool = [t for t in template_skills if t.lower() not in tex.lower()][:12]
                asks.append("Layout of the rendered page: " + " | ".join(lay_issues + visual) +
                            (f". Skills to fill Technical Skills lines (the candidate's own, pick relevant ones): "
                             f"{pool}" if lay.short_skills and pool else "") +
                            (". Use the free space: one more bullet where a role has room, or fuller bullets."
                             if lay.free_pt and lay.free_pt > layout.BLANK_PT else ""))
                if lay.free_pt and lay.free_pt > layout.BLANK_PT:
                    max_bullets = min(max_bullets + 2, 4 * len(r.roles))
        feedback = " ".join(asks)
    if last_ok is None and "f" not in locals():
        raise RuntimeError("every tailoring round failed: " + " → ".join(rounds))
    if last_ok:
        f, uncovered, missing, warn, problems, pages, filled_in, tex, _, kept, layout_issues, files, max_bullets = last_ok
        if proj:
            proj.entries, proj.short = kept
        from jobagent.tools import bundle
        bundle.publish(job_dir, {'resume.tex': tex, **files})
    (job_dir / "filled.json").write_text(f.model_dump_json(indent=1))
    (job_dir / "changes.md").write_text(report(r, jd, f, pages, problems, uncovered, missing, warn, rounds, filled_in,
                                                     proj))
    log(f"done: pages={pages} uncovered={uncovered} missing_skills={len(missing)} problems={len(problems + warn)}")
    if proj:
        P.save_state(job_dir, all_projects, proj)
    ats_result = None
    if ats:  # step 10 before the letter, so the letter is written once, from the final resume
        from jobagent.steps import ats as ats_step
        ats_result = ats_step.run(job_dir, company_slug, rewrite_letter=False, log=log,
                                  **({"sites": ats_sites} if ats_sites is not None else {}))
        f = T.Filled.model_validate_json((job_dir / "filled.json").read_text())
        pages = _pages(job_dir / "resume.pdf")
        if proj and (job_dir / "projects.json").exists():
            st = json.loads((job_dir / "projects.json").read_text())
            proj.entries = [e for e in all_projects[:st["kept"]]]
            proj.short = frozenset(st["short"])
    final_layout = layout.check(job_dir / "resume.pdf").issues  # the page as it finally reads (after the ATS loop)
    log(f"layout: {len(final_layout)} issue(s)" + "".join(f"\n  - {i}" for i in final_layout))
    if not letter:  # e.g. the model experiment: the resume and its ATS scores only
        company_guard.check()
        return {"job_dir": job_dir, "pages": pages, "uncovered": uncovered, "coverage_limited": T.feasibility(r, jd, max_bullets),
                "template_sha256": documents.template_fingerprint(template_text),
                "problems": problems + warn,
                "bullet_issues": T.duplicates(r, f) + T.quality(r, jd, f), "ats": ats_result,
                "layout": final_layout}
    cl = cover_letter(job_dir, company_slug, log=log)
    log(f"cover letter: {cl['words']} words, {len(cl['issues'])} issue(s)")
    generated = [f.summary] + [b.text for e in f.roles for b in e.bullets] + \
        [x for line in f.skills for x in line.render()] + \
        ([x for e in proj.entries for x in (e.title, e.paragraph, e.short)] if proj else []) + \
        [p.text for p in cl["letter"].paragraphs]
    company_guard.check()
    return {"job_dir": job_dir, "pages": pages, "uncovered": uncovered, "coverage_limited": T.feasibility(r, jd, max_bullets),
            "template_sha256": documents.template_fingerprint(template_text),
            "missing_skills": missing,
            "problems": problems + warn, "bullet_issues": T.duplicates(r, f) + T.quality(r, jd, f),
            "bullets_per_role": [len(e.bullets) for e in f.roles], "projects": len(proj.entries) if proj else None,
            "letter": cl, "dashes": sum(len(T.DASH.findall(t)) for t in generated), "ats": ats_result,
            "layout": final_layout}


def check(urls: list[str], workers: int = 3, log=print) -> list[tuple[str, bool, str]]:
    """Step 9 gate: each posting end to end (live scrape → research → resume + cover letter), then the criteria:
    both PDFs compile to one page, locked parts unchanged, every duty covered, no bullet issues, cover letter
    consistent with the resume, header identical, 2-4 projects, no dash used as punctuation."""
    from concurrent.futures import ThreadPoolExecutor

    from jobagent.tools import repo_cards
    from jobagent.tools.hitl import open_hitl
    from jobagent.tools.research import research_many, slug
    from jobagent.tools.scrape import scrape_many

    s = get_settings()
    results: list[tuple[str, bool, str]] = []
    items = scrape_many(urls, open_hitl(log), refresh=True, log=log)
    jobs = []
    for it in items:
        if it.error or not it.result:
            results.append((it.url, False, f"scrape failed: {it.error}"))
            continue
        jobs.append((it.result.jd, it.result.out_dir))
    names = list(dict.fromkeys(jd.company for jd, _ in jobs))
    for name, profile, err, _ in research_many(names, log=log):
        if err:
            results.append((name, False, f"research failed: {err}"))
    template = (s.data_dir / "templates" / "resume.tex").read_text()
    if P.projects_span(template):  # once, before the parallel runs (one repo listing for all of them)
        repo_cards.refresh(github.profile_user(template), optional_secret("github", "token"), log=log)

    def one(job):
        jd, out_dir = job
        tag = f"[{jd.company}]"
        try:
            return jd, main(str(out_dir), slug(jd.company), rediscover=False,
                            log=lambda m: print(f"{tag} {m}", flush=True)), None
        except Exception as e:
            return jd, None, f"{type(e).__name__}: {e}"

    with ThreadPoolExecutor(workers) as pool:
        for jd, out, err in pool.map(with_context(one), jobs):
            name = f"{jd.company}: {jd.title}"
            if err:
                results.append((name, False, err))
                continue
            cl, d = out["letter"], out["job_dir"]
            letter_pages = _pages(d / "cover_letter.pdf")
            text = lambda f: re.sub(r"(?<!\\)%.*", "", (d / f).read_text())
            failures = [msg for ok, msg in [
                (out["pages"] == 1, f"resume {out['pages']} pages"),
                (letter_pages == 1, f"cover letter {letter_pages} pages"),
                (not any("LOCKED" in p for p in out["problems"]), "locked part changed"),
                (not out["uncovered"], f"duties not covered {out['uncovered']}"),
                (not out["bullet_issues"], f"{len(out['bullet_issues'])} bullet issue(s)"),
                (not cl["issues"], f"cover letter issues: {cl['issues']}"),
                (cl["header_matches_resume"], "cover letter header differs from the resume's"),
                (out["projects"] is None or 2 <= out["projects"] <= 4, f"{out['projects']} projects"),
                (all(2 <= n <= 4 for n in out["bullets_per_role"]), f"bullets per role {out['bullets_per_role']}"),
                (not out["dashes"], f"{out['dashes']} dash(es) used as punctuation in generated text"),
            ] if not ok]
            ats = out.get("ats") or {}
            detail = (f"bullets {out['bullets_per_role']}, {out['projects']} projects, letter {cl['words']} words, "
                      f"ATS average {ats.get('average')} {ats.get('scores', {})}"
                      + (f" | FAIL: {'; '.join(failures)}" if failures else "") + f" | {d}")
            results.append((name, not failures, detail))
    return results


def _pages(pdf: Path) -> int:
    import subprocess

    if not pdf.exists():
        return 0
    out = subprocess.run(["pdfinfo", str(pdf)], capture_output=True, text=True).stdout
    return int(re.search(r"Pages:\s+(\d+)", out).group(1))


if __name__ == "__main__":
    main(*sys.argv[1:3])
