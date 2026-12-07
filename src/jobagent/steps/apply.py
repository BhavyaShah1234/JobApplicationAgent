"""Step 12: fill a job application up to its review screen, never submitting it.

`jobagent apply <job_dir> <company>` opens the posting's application in the agent's browser (signing in to the
portal in the same session when it needs an account), then page by page:

1. reads every visible field (forms.read_page) and opens each combobox to learn its options;
2. one model call plans an answer for every field from the candidate's own files (data/applicant.yaml, the
   tailored resume, the JD, the company profile), with the source of each answer and a flag for anything the user
   should look at; a second call checks each answer really comes from the file it cites;
3. code fills each field (option fields matched to the page's own options) and reads every value back;
4. new fields that appeared (conditional questions) get another round; then Next / Continue / Save and Continue;
   a page that only offers Submit is the review screen: stop there.

The record (`application.json`, `application.md`, a screenshot per page) goes to the job folder for review
(step 13). Nothing invents personal facts: an answer the files don't hold is left empty and flagged.
"""

import json
import time
import re
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Literal
from urllib.parse import urlparse

import yaml
from rapidfuzz import fuzz
from langchain_core.messages import HumanMessage, SystemMessage
from playwright.sync_api import Page
from pydantic import BaseModel, Field as PField, create_model

from jobagent import llm
from jobagent.clock import now
from jobagent.tools import applicant, availability, application_address, forms, learned, referrals
from jobagent.tools import challenge, wizard
from jobagent.tools.browser import screenshot

DATA = Path("/app/data")
MAX_PAGES = 15
EMAIL_SIGN_IN = re.compile(r"^(?:sign[ -]?in|log[ -]?in|continue) (?:with|using)(?: your)? e[- ]?mail$", re.I)
START = [re.compile(p, re.I) for p in (r"^apply manually$", r"^apply now(?:\s*[»›→!])?$", r"^apply( for this (job|position|role))?( online)?$",
                                       r"^(i'?m interested|start (your |my )?application|begin application)$",
                                       r"^apply to (this )?job$",
                                       # a guest route that needs no account (Dayforce): preferred over creating one
                                       r"^(apply|continue) (without (an? )?(account|signing in|signin|logging in)|as (a )?guest)$",
                                       # a posting already started (signed in): Workday offers to continue it
                                       r"^(continue|resume)( my| your)?( job)? application$")]


class Answer(BaseModel):
    id: int
    why: str = PField("", description="One short line of reasoning first, preferably under 200 characters: which file / fact gives the "
                                                    "answer (for dates and ranges, compare the actual values)")
    value: str = PField(description="Text to type; for select/radio/combobox the option text exactly as listed; for "
                                    "checkboxes the chosen options joined with '; '; for a single checkbox 'checked' "
                                    "or ''; '' leaves the field as it is")
    source: Literal["applicant", "resume", "jd", "company", "written", "learned", "human", "lookup",
                    "already_filled", "none"]
    flag: str = PField("", description="Briefly, preferably under 240 characters, why the user should check this at review; '' when the "
                                                       "answer is plainly right")
    lookup: str = PField("", description="When the answer needs a lookup first (an APPLICANT entry's tools, e.g. "
                                         "a salary median or an office address): 'web: <query>', 'place: <address>' or "
                                         "'maps: <origin> | <destination>'; '' otherwise")
    ask_human: bool = PField(False, description="True when APPLICANT and the LEARNED entries shown don't answer "
                                                "this question: the candidate is asked now and the answer is kept")


class Plan(BaseModel):
    answers: list[Answer]
    add: list[int] = PField(default_factory=list, description="ADD BUTTON ids to click, one per extra entry needed "
                                                                "(e.g. a second work experience); [] when none")


class PlannerAudit(llm.BaseCallbackHandler):
    """Record real model calls without prompts, answers or credentials."""
    def __init__(self, path, model):
        self.path, self.model = path, model

    def event(self, event, run_id, **detail):
        with self.path.open('a') as handle:
            handle.write(json.dumps({'event': event, 'model': self.model, 'run_id': str(run_id),
                                     'at': datetime.now().isoformat(),**detail})+'\n')

    def on_chat_model_start(self, serialized, messages, **kwargs):
        params=kwargs.get('invocation_params') or {}
        method='function_calling' if params.get('tools') else (params.get('response_format') or {}).get('type','unknown') if isinstance(params.get('response_format'),dict) else 'unknown'
        self.event('start', kwargs.get('run_id'),method=method)

    def on_llm_end(self, response, **kwargs):
        self.event('complete', kwargs.get('run_id'))

    def on_llm_error(self, error, **kwargs):
        self.event('error', kwargs.get('run_id'),kind=llm.classify(error))


PROMPT = """You fill a job application form for the candidate, from the candidate's own files only. For each field
listed (id, kind, label, options, current value) give the answer to put in it.

APPLICANT is the candidate's answer file: entries of question, seen (wordings portals use), answer, instructions,
tools. LEARNED, when given, holds the few things the candidate taught on earlier forms that are closest to this
page's unanswered questions: a rule (instructions, company any) says how to answer questions like that one, apply
it to this form's options; a plain answer from the same company may be reused, one from another company only if the
question isn't specific to that company. An answer given
as a LIST of words (e.g. degree: ["Master of Science", "MS", "Master's degree"]) lists acceptable variants of one
answer in order of preference: use the first one the form offers (or the closest option to it); "Other" in such a
list is the last resort. A list of entries (degrees, work history) is one entry per item. A field marked
MATCHES is the APPLICANT entry for that question: use its answer, following its instructions. A field marked
RELATED lists APPLICANT entries close in meaning: use one when it asks the same thing in other words, ignore it when
it doesn't.

ANSWERS_FOR_THIS_APPLICATION, when given, is the candidate's own answer sheet for this job (they may have edited
it): its answer for a question wins over APPLICANT and everything else (source applicant). Where it leaves a choice
to the candidate or marks something to check, follow what it says; when it doesn't decide, use APPLICANT.

Think like the candidate filling in their own form, with common sense:
- Every portal rewords its questions. Match a field to the APPLICANT entry that asks the same thing in MEANING, not
  wording: "What is your desired compensation range?" is "Desired salary"; "Are you able to work 5 days on-site in
  Tempe, Arizona?" is "Able to work on site in the job's location?"; "Do you have a portfolio or website?" is yes when
  APPLICANT has a portfolio URL. Then use that entry's answer or follow its instructions and tools.
- Read the label together with its options and the job: the options often say what is asked, and a yes/no question
  follows from the candidate's facts (the candidate lives in the job's city or is willing to relocate -> can work
  on site there; holds a GPA of 4.0 -> the '3.8 - 4.0' range; never worked for the company -> 'No, never').
- An entry's answer true/false means Yes/No (pick the matching option). A question whose answer follows from
  APPLICANT, RESUME, JOB or COMPANY is never asked: ask_human only when none of them gives or implies it.
- Preferences and opinions require an explicit owner answer or an applicable owner instruction; otherwise ask.
- Each answer must answer ITS question: a person's name is never a salary, a URL is never a yes/no.

Rules:
- Do not claim source human, learned or lookup: those labels are assigned by the runtime after an actual event.
  Use the supplied file's source, or source none with value '' and ask_human true when no supplied fact answers it.
  To request an external lookup, set lookup and leave value '' until its results are supplied.
- Postal address fields: use APPLICANT's prepared job-specific "Current address".
  Correct prefilled postal components that differ; do not request another lookup.
  Standalone current-location and actual-residency questions use the owner's
  "Current location (city)" or original personal-residence evidence. The selected
  job-city postal address does not establish where the owner actually lives.
- Other personal facts (name, contact, education, work authorization,
  sponsorship, citizenship, self-identification) ONLY from APPLICANT, exactly.
  Never invent a date of birth, SSN or another personal fact it doesn't hold:
  leave value '' with source none and ask_human true.
- An answer that is empty in APPLICANT but has instructions: follow the instructions (compute, write, or look it up).
  Empty with no instructions: ask_human true.
- Self-identification APPLICANT leaves empty: the "I don't wish to answer" / "decline" option (source applicant).
- A question APPLICANT doesn't cover (company-specific: teams, offices, essay prompts about the candidate's own
  choices) that you can't answer truthfully from the RESUME: ask_human true.
- An entry with `tools`, or a fact only a lookup can give (an office address, a salary median): set lookup; the
  result comes back to you as LOOKUP RESULTS.
- Email: APPLICANT's, unless the form already shows the portal account's email (keep it). Phone: its digits (the
  country / country-code option separately). Names: legal names; a "preferred name" field gets the preferred one.
- Sponsorship / authorization: as APPLICANT says. If the question's own wording counts the candidate's visa status
  (e.g. F-1 OPT / STEM OPT) as needing sponsorship, still answer from APPLICANT but flag "sponsorship wording
  includes OPT; you hold <visa_status>".
- Dates: DATE_FACTS says whether a degree has ended; the posting's own target dates never change the candidate's
  facts. For an option list of ranges, pick the range containing the true value.
- Work history: one entry per role in APPLICANT's "Work history" (taken from the tailored resume), all of them, in
  that order (title, company, location, from, to, description; "currently work here" only where current is true).
  Current company, skills, years of experience and internships: as APPLICANT's experience answers say. Education: one
  entry per degree in APPLICANT. When more entries are needed than the form shows, put the matching ADD BUTTON id in
  `add` once per missing entry (3 roles, 1 entry shown -> [id, id]) and leave those entries for the next round.
  Never add an entry APPLICANT has nothing for (no certifications -> add none).
- A field asking for a date (a start date, a date picker "Pick date..."): a date in the form's format (default
  MM/DD/YYYY), computed from DATE_FACTS (e.g. "the coming Monday"), never words like "immediately".
- The job's own location is JOB_LOCATION (the posting's words resolved to a city): use it for "which location
  are you applying for" questions; it is never the candidate's own address.
- Location / office choices (checkboxes): APPLICANT's "Which locations would you work in?" (every US location
  offered), not only the job's own office.
- date_parts fields: the value in the field's format (MM/YYYY -> '08/2024', YYYY -> '2024'). A role shown as Present:
  tick its "I currently work here" box ('checked') and leave its To date ''.
- Open questions (why this company, behavioural, technical): a truthful answer from the RESUME and COMPANY profile,
  specific and plain, within the length asked (default 80-150 words), no cliches; source written.
- Choice fields: the value must be one of the listed options, copied exactly; when the true value isn't offered (a
  field of study, a degree name), the closest option, flagged "closest option to <true value>". A combobox whose
  options are categories ("Job Board", "<Company> Source"): 'Category > what you mean'. A combobox listed without
  options (or with a cut-off list) is a search box: give the answer's variants in preference order joined with
  ' | ' (e.g. 'Artificial Intelligence and Robotics | Robotics | Computer Science'); the first the site offers is
  chosen. A skills search box: '; '-separated values.
- Sourcing questions ("How did you hear about us/this position?" and equivalents):
  choose the offered employee-referral option, including an equivalent such as
  "Employee Referral" or "Referred by an employee". A plain text response is
  "Referred by employee".
- If the sourcing question requires employee details, use REFERRAL's matching
  CSV contact. Separate employee-name and employee-email fields receive those
  individual values. A combined response includes the name and email.
  Never invent missing names, emails, or employee IDs.
- A "Cover letter" text box (not an upload): the COVER_LETTER text, as it is (from its greeting to the signature).
- A "Message to the hiring team" or equivalent interest-in-working-here field: adapt the current-job COVER_LETTER body
  into a personal first-person message connecting specific supported experience to this role and company. Omit postal headers,
  generic mission/enthusiasm filler and template placeholders; obey the field's length limit. When COVER_LETTER is empty,
  compose from the current JD, company research and applicant/resume evidence; never reuse a different job's letter.
- File fields: value 'resume' for a resume / CV upload, 'cover_letter' for a cover letter upload, '' otherwise.
- A field with a current value that is already right: repeat it with source already_filled. Wrong: correct it.
- Answer every listed field id exactly once."""


JD_FULL_LIMIT = 40_000        # a posting up to this size is given to the planner and the checker WHOLE
JD_HEAD = 15_000


def posting_text(job_dir: Path) -> tuple[str, str]:
    """(the authoritative posting text, where it came from). The scraped source (`jd.txt`) is preferred: the generated summary
    (`jd.md`) and the structured `jd.json` are lossy, and a requirement can sit in a header line or deep in a long posting (F30)."""
    for name in ("jd.txt", "jd.md"):
        p = job_dir / name
        if p.exists() and p.read_text().strip():
            return p.read_text(), name
    return "", "none"


def jd_for_planning(text: str, source: str) -> str:
    """The posting as the planner sees it, with its provenance. Whole when it fits; otherwise the beginning plus an explicit
    marker (never a silent prefix) - the passages relevant to a question are added by `jd_passages`."""
    if not text:
        return "(no posting text was saved)"
    if len(text) <= JD_FULL_LIMIT:
        return f"[source: {source}, {len(text)} characters, complete]\n{text}"
    return (f"[source: {source}, {len(text)} characters; the first {JD_HEAD} are shown, the rest is searched for each question "
            f"under JD_PASSAGES]\n{text[:JD_HEAD]}")


def jd_passages(text: str, fields: list[forms.Field], limit: int = 6000) -> str:
    """For a posting too long to show whole: the lines that share meaningful words with the form's questions (line numbers kept)."""
    if len(text) <= JD_FULL_LIMIT:
        return ""
    words = {w for f in fields for w in re.findall(r"[a-z]{4,}", f"{f.label} {f.help}".lower())} - {"please", "select", "your", "with", "that", "this", "have", "will"}
    out, size = [], 0
    for n, line in enumerate(text.splitlines(), 1):
        if len(line) > 3 and words & set(re.findall(r"[a-z]{4,}", line.lower())):
            row = f"line {n}: {line.strip()[:300]}"
            if size + len(row) > limit:
                break
            out.append(row)
            size += len(row)
    return "\n".join(out)


def _privacy_acknowledgement_allowed(ctx: dict) -> bool:
    """The candidate's profile says yes to privacy-notice / data-processing acknowledgements (a standing, recorded consent)."""
    for _, e in applicant.entries(ctx.get("_applicant") or {}):
        if re.search(r"(?i)privacy notice|data processing acknowledgement", e.get("question", "")) and e.get("answer") is True:
            return True
    return False


def _sms_consent_answer(ctx: dict):
    """The candidate's recorded answer to SMS / WhatsApp messages about the application: True, False, or None when nothing is recorded."""
    for _, e in applicant.entries(ctx.get("_applicant") or {}):
        if re.search(r"(?i)\bSMS\b", e.get("question", "")) and isinstance(e.get("answer"), bool):
            return e["answer"]
    return None


def _sms_phone(ctx: dict):
    """The profile's own phone ({number, country_code, country}) for a dialog that asks for it, or None."""
    for _, e in applicant.entries(ctx.get("_applicant") or {}):
        if e.get("question") == "Phone" and isinstance(e.get("answer"), dict):
            return e["answer"]
    return None


def registration_profile(job_dir: Path, company: str, model, log=print, docs_dir: Path | None = None):
    """The provider the sign-in agent calls when a REGISTRATION form requires more than identity: citizenship from the applicant
    file and the address this application uses for the job (the existing job-city logic and its cache), nothing invented."""
    def provide() -> dict:
        from jobagent.tools import application_address
        ctx = context(job_dir, company, docs_dir)
        out = {}
        for _, e in applicant.entries(ctx["_applicant"]):
            if e["question"] == "Visa status / citizenship" and isinstance(e.get("answer"), dict):
                out["CITIZENSHIP"] = e["answer"].get("citizenship", "")
        try:
            (job_dir / "application").mkdir(exist_ok=True)
            writer = model if hasattr(model, "model_name") else llm.writer(8000, timeout=300, model=model)   # a name (or None) -> the model object
            application_address.prepare(ctx, job_dir / "application", writer, log)
        except application_address.NoUsLocation:
            return out                               # a region or remote posting: no address to give
        for _, e in applicant.entries(ctx["_applicant"]):
            if e["question"] == "Current address" and isinstance(e.get("answer"), dict):
                a = e["answer"]
                out.update({"ADDRESS_LINE1": a.get("line1", ""), "CITY": a.get("city", ""), "STATE": a.get("state", ""),
                            "POSTAL_CODE": a.get("postal_code", ""), "COUNTY": a.get("county", ""),
                            "COUNTRY_OF_RESIDENCE": a.get("country", "")})
        return out
    return provide


def context(job_dir: Path, company: str, docs_dir: Path | None = None) -> dict:
    """The candidate's files, as the planner sees them. `docs_dir` holds the resume and cover letter when they are borrowed from another job."""
    from jobagent.config import get_settings
    docs = docs_dir or job_dir
    resume = ""
    if (docs / "resume.pdf").exists():
        resume = subprocess.run(["pdftotext", "-layout", str(docs / "resume.pdf"), "-"], capture_output=True,
                                text=True).stdout
    jd = json.loads((job_dir / "jd.json").read_text()) if (job_dir / "jd.json").exists() else {}
    from jobagent.tools import research
    comp = get_settings().state_dir / 'companies' / f'{company}.md'
    # Company context is optional for a direct apply, but a present stale or
    # mismatched pair cannot become a source of answers or a hiring message.
    company_text = (research.validated_cached_markdown(jd.get('company') or company, expected_slug=company,
                                                     require_fresh=False)
                    if comp.exists() or comp.with_suffix('.json').exists() else '')
    from jobagent.tools import places
    if jd and ("locations_resolved" not in jd or jd.get("locations_resolver_version", 0) < places.RESOLVER_VERSION):
        # "Corporate Headquarters" -> the city it means (once per job and parser version)
        try:
            places.resolve_job(job_dir, company, log=lambda m: None)
            jd = json.loads((job_dir / "jd.json").read_text())
        except Exception:
            pass
    tex = (docs / "resume.tex").read_text() if (docs / "resume.tex").exists() else ""
    data = applicant.with_resume(applicant.load(), applicant.resume_experience(tex))
    forms.set_approved_aliases(applicant.identity_aliases(data))        # the only forms of a school / employer treated as the same one (F29)
    return {
        # the answer file, its experience answers taken from this job's tailored resume
        "APPLICANT": yaml.safe_dump(data, sort_keys=False, allow_unicode=True, width=120),
        "RESUME": resume[:6000],
        "JD": jd_for_planning(*posting_text(job_dir)),
        "_jd_text": posting_text(job_dir)[0],
        "COMPANY": company_text[:3000],
        # Borrowed PDFs are upload fixtures, not a letter for this employer/role.
        "COVER_LETTER": cover_letter_text(docs) if docs.resolve() == job_dir.resolve() else "",
        # the candidate's own answers for THIS application (application/answers.md, written or edited by them)
        "ANSWERS_FOR_THIS_APPLICATION": (job_dir / "application" / "answers.md").read_text()[:6000]
        if (job_dir / "application" / "answers.md").exists() else "(none)",
        "REFERRAL": referrals.contact_for_company(
            jd.get("company") or company
        ),
        "JOB_LOCATION": "; ".join(f"{x['as_written']} = " + (", ".join(y for y in (x["city"], x["state"], x["country"])
                                                                        if y) or "unresolved")
                                  for x in jd.get("locations_resolved") or []) or "(not given)",
        "TODAY": now().strftime("%Y-%m-%d"),
        "DATE_FACTS": date_facts(applicant.degrees()),
        "_jd": jd,
        "_applicant": data,
    }


def _has_data(ctx: dict, section: str) -> bool:
    """APPLICANT holds entries for this form section (certifications, languages, ...)."""
    key = re.sub(r"[^a-z]", "", section.lower())
    for _, e in applicant.entries(yaml.safe_load(ctx.get("APPLICANT") or "") or {}):
        q = re.sub(r"[^a-z]", "", e["question"].lower())
        if q[:6] and q[:6] in key and e.get("answer"):
            return True
    return False


SECTION_ENTRY = [(re.compile(r"(?i)work experience|employment history|experience \d"), "Work history"),
                 (re.compile(r"(?i)^education"), "Degrees")]


def _match(label: str, wording: str) -> float:
    """How well a form label asks an entry's question: a short wording ("City", "Company") must be the label itself;
    a long one may be worded a little differently."""
    if len(wording.split()) <= 2:
        return fuzz.ratio(label, wording)
    ratio = len(wording.split()) / max(1, len(label.split()))
    whole = fuzz.token_set_ratio(label, wording) if 0.5 <= ratio <= 2 else fuzz.token_sort_ratio(label, wording)
    # a long label that contains the wording ("..., can you provide documentation establishing your identity ...")
    part = fuzz.partial_ratio(label, wording) if len(wording.split()) >= 4 and len(label) > len(wording) else 0
    return max(whole, part)


def cover_letter_text(job_dir: Path) -> str:
    """The job's cover letter as plain text (for a form's "Cover letter" text box)."""
    pdf = job_dir / "cover_letter.pdf"
    if not pdf.exists():
        return "(none)"
    text = subprocess.run(["pdftotext", "-enc", "UTF-8", str(pdf), "-"], capture_output=True, text=True,
                          encoding="utf-8", errors="replace").stdout
    return re.sub(r"\n{3,}", "\n\n", text).strip()[:4000]


def source_bound_copy(value: str, source: str) -> str | None:
    """The current letter verbatim when `value` is that letter with only characters damaged (a control character where
    punctuation was); None when it differs in any word, so a different or edited text is never silently replaced."""
    if not source or source == "(none)" or forms.unexpected_controls(source):
        return None
    # Ignore damaged punctuation, but retain word boundaries: "a broad" and
    # "abroad" must not compare equal merely because their letters match.
    words = lambda s: ' '.join(re.sub(r"[^\w\s]|_", "", s).split())
    return source if words(value) == words(source) and len(source) <= 4000 else None


def recover_letter_text(f, value: str, source: str) -> str:
    """The text to type for `f`: `value`, unless it carries control characters, `f` is an explicit "Cover letter" text box
    and `value` is the current letter damaged only in punctuation; then the current letter verbatim. The field's own length limit
    is kept (a letter that does not fit is never truncated or recovered), and the caller types and records the returned text.
    Shared by the original and the default (planned/adaptive) fillers."""
    if not forms.unexpected_controls(value):
        return value
    if getattr(f, 'kind', '') != 'textarea' or not re.fullmatch(r'(?i)\s*(?:your\s+)?cover\s+letter\s*[*:]?\s*', getattr(f, 'label', '') or ''):
        return value
    copy = source_bound_copy(value, source)
    if not copy or (getattr(f, 'maxlength', None) and len(copy) > f.maxlength):
        return value
    return copy


def match_entries(fields: list[forms.Field], company: str = "", data: dict | None = None) -> dict[int, tuple]:
    """For each field, (section, entry) of the APPLICANT entry whose question it asks: fuzzy match of the label on the
    entry's question and the wordings seen on portals. Fields of a work-experience / education entry belong to
    "Work history" / "Degrees"."""
    pairs = applicant.entries(data)
    bank = [(sec, e, [e["question"], *(e.get("seen") or [])]) for sec, e in pairs]
    by_q = {e["question"]: (sec, e) for sec, e in pairs}
    out = {}
    for f in fields:
        label = re.sub(r"\((mm|dd|yyyy)[/a-z]*\)|[*✱]", "", f.label.lower())[:200].strip(" :?")
        if company:
            label = label.replace(company.lower(), "<company>")
        best, best_len = (0, "", {}), -10**6
        for pat, q in SECTION_ENTRY:
            if pat.search(f.section) and q in by_q:
                best = (100, *by_q[q])
                break
        else:
            for sec, e, qs in bank:
                for q in qs:
                    sc = _match(label, q.lower().strip(" :?"))
                    # on a tie the wording closest to the label itself wins ("First Name": legal, not preferred)
                    if (sc, -abs(len(q) - len(label))) > (best[0], best_len):
                        best, best_len = (sc, sec, e), -abs(len(q) - len(label))
        if best[0] >= 85:
            out[f.id] = (best[1], best[2])
    return out


def _entry_text(sec: str, e: dict) -> str:
    return (f"{sec}: {e['question']!r} answer={e.get('answer')!r}"
            + (f" instructions={e.get('instructions')!r}" if e.get("instructions") else "")
            + (f" tools={e.get('tools')}" if e.get("tools") else "")
            + (f" company={e.get('company')}" if e.get("company") else ""))


RELATED_MIN, RELATED_K = 0.70, 2


def related_entries(fields: list[forms.Field], data: dict | None, skip: set[int] = frozenset(),
                    log=None) -> dict[int, list[tuple[float, str, dict]]]:
    """APPLICANT entries close in MEANING to each field's question (embeddings of the entry's question and seen
    wordings): "What is your desired compensation range?" -> "Desired salary" (0.85). Portals reword every question,
    so wording alone misses these. Only hints for the planner (it decides whether the entry asks the same thing):
    code never fills a value from a match this loose."""
    todo = [f for f in fields if f.id not in skip and f.kind != "file" and len(f.label.split()) >= 3]
    if not todo:
        return {}
    pairs = applicant.entries(data)
    bank = [(sec, e, t) for sec, e in pairs for t in [e["question"], *(e.get("seen") or [])]]
    try:
        vecs = learned._vectors([learned._clean(f.label) for f in todo] + [learned._clean(t) for _, _, t in bank])
    except Exception as ex:
        if log:
            log(f"apply: related-entry lookup failed ({type(ex).__name__})")
        return {}
    if not vecs:
        return {}
    qv, bv = vecs[:len(todo)], vecs[len(todo):]
    out = {}
    for f, v in zip(todo, qv):
        best: dict[str, tuple[float, str, dict]] = {}
        for (sec, e, _), w in zip(bank, bv):
            s = learned._cos(v, w)
            if s > best.get(e["question"], (0,))[0]:
                best[e["question"]] = (s, sec, e)
        top = sorted((x for x in best.values() if x[0] >= RELATED_MIN), key=lambda x: -x[0])[:RELATED_K]
        if top:
            out[f.id] = top
    return out


def sheet_rows(text: str) -> list[tuple[str, str]]:
    """(question, answer) rows of an answers.md table: | # | Question | Answer |."""
    rows = []
    for line in (text or "").splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) >= 3 and cells[0].isdigit() and cells[1] and cells[2]:
            rows.append((re.sub(r"[⚠*]", "", cells[1]).strip(), cells[2]))
    return rows


def sheet_hints(fields: list[forms.Field], text: str) -> dict[int, str]:
    """Each field's row in the candidate's answer sheet for this job (wording match on the question)."""
    rows, out = sheet_rows(text), {}
    for f in fields:
        label = re.sub(r"[*✱]", "", f.label).strip()
        best = max(((fuzz.token_set_ratio(label.lower(), q.lower()), q, a) for q, a in rows), default=(0, "", ""))
        if best[0] >= 80:
            out[f.id] = f"YOUR SHEET (wins over APPLICANT) {best[1]!r}: {best[2]}"
    return out


def hints(fields: list[forms.Field], company: str = "", data: dict | None = None, log=None,
          related: bool = True) -> dict[int, str]:
    """The APPLICANT entry of each field, as the planner sees it next to the field: MATCHES (same wording) or
    RELATED (close in meaning, the planner judges; left out with related=False)."""
    out = {}
    matched = match_entries(fields, company, data)
    for fid, (sec, e) in matched.items():
        out[fid] = "MATCHES " + _entry_text(sec, e)
    for fid, top in (related_entries(fields, data, set(matched), log) if related else {}).items():
        out[fid] = "\n    ".join(f"RELATED ({s:.2f}, by meaning; may not be the same question) {_entry_text(sec, e)}"
                                  for s, sec, e in top)
    return out


EDU_PART = [("school", re.compile(r"(?i)school|university|college|institution")),
            ("degree", re.compile(r"(?i)\bdegree\b(?!.*major)")),
            ("field", re.compile(r"(?i)field of study|major|discipline|area of study"))]


def _as_list(v) -> list[str]:
    return [str(x) for x in v] if isinstance(v, list) else ([str(v)] if v not in (None, "") else [])


def apply_variants(todo: list[forms.Field], answers: dict, ctx: dict, log) -> None:
    """An answer written as a list in applicant.yaml is that answer's accepted wordings, in the candidate's order:
    code puts them in the field (a text box gets the first; an option list or search box tries each in turn, the
    first the form offers wins). Not where the entry gives instructions: then the planner's answer stands."""
    data = ctx.get("_applicant") or {}
    degrees = applicant.degrees(data)
    matched = match_entries(todo, ctx.get("_jd", {}).get("company", ""), data)
    # which degree each "Education N" block is: by the school the plan put there, else by position
    by_section = {}
    for f in todo:
        m = re.search(r"(?i)education\s*(\d+)", f.section)
        if m and EDU_PART[0][1].search(f.label):
            val = (answers.get(f.id).value if answers.get(f.id) else "") or f.value
            hit = next((i for i, d in enumerate(degrees)
                        if any(forms.close_option(val, [s]) or forms._norm(s) in forms._norm(val)
                               for s in _as_list(d.get("school")) if val)), None)
            by_section[f.section] = hit if hit is not None else int(m.group(1)) - 1
    for f in todo:
        variants, entry = [], matched.get(f.id, ("", {}))[1]
        if entry.get("question") == "Degrees" and degrees:
            part = next((name for name, pat in EDU_PART if pat.search(f.label)), None)
            idx = by_section.get(f.section, 0)
            d = degrees[idx] if 0 <= idx < len(degrees) else None
            if d and part and not (part == "field" and d.get("instructions")):
                variants = _as_list(d.get(part))
        elif isinstance(entry.get("answer"), list) and all(isinstance(x, str) for x in entry["answer"]) \
                and not entry.get("instructions"):
            variants = entry["answer"]
        if len(variants) < 2 or f.kind == "file":
            continue
        value = variants[0] if f.kind in ("text", "textarea", "email", "url") else " | ".join(variants)
        a = answers.get(f.id)
        if a is None or a.value != value:
            log(f"  [{f.id}] {f.label[:40]!r}: from applicant.yaml's list -> {value[:80]!r}")
            answers[f.id] = Answer(id=f.id, why="the answer's accepted wordings in applicant.yaml, in order",
                                   value=value, source="applicant", flag=a.flag if a else "")


def date_facts(degrees: list[dict]) -> str:
    """Dates worked out by code, so the model compares facts instead of guessing (a graduation already past)."""
    lines, today = [], now().date()
    for ed in degrees:
        try:
            end = datetime.strptime(str(ed.get("end", "")).strip(), "%B %Y").date()
        except ValueError:
            continue
        state = "graduated" if end <= today else "expected"
        lines.append(f"{ed.get('degree')} ({ed.get('school')}): ends {end:%B %Y} = {end:%Y-%m}, {state} "
                     f"({'before' if end <= today else 'after'} today {today:%Y-%m-%d})")
    monday = today + timedelta(days=(7 - today.weekday()) % 7 or 7)
    lines.append(f"today: {today:%Y-%m-%d} ({today:%m/%d/%Y}, {today:%A}); coming Monday: {monday:%Y-%m-%d} "
                 f"({monday:%m/%d/%Y})")
    return "\n".join(lines)


def plan(fields: list[forms.Field], ctx: dict, model, log=print, feedback: str = "", adds: list[dict] = (),
         filled: list[forms.Field] = ()) -> tuple[dict[int, Answer], list[int]]:
    files = "\n\n".join(f"== {k} ==\n{v}" for k, v in ctx.items() if not k.startswith("_"))
    h = hints(fields, ctx.get("_jd", {}).get("company", ""), ctx.get("_applicant"), log)
    for fid, s in sheet_hints(fields, ctx.get("ANSWERS_FOR_THIS_APPLICATION", "")).items():
        h[fid] = s + ("\n    " + h[fid] if fid in h else "")
    from jobagent.filling.routing import route,word_limits
    from jobagent.filling.facts import compile_facts
    indexed=compile_facts(ctx.get('_applicant') or {},ctx.get('_jd_text',''),ctx.get('TODAY',''))
    for field in fields:
        r=route(field,indexed);limits=word_limits(field,[x for x in indexed if x.id in r.fact_ids])
        if limits:h[field.id]=h.get(field.id,'')+f' REQUIRED WORD LIMITS: {limits[0]}-{limits[1]} words.'
    msgs = [SystemMessage(PROMPT),
            HumanMessage(f"{files}\n\n"
                         + ("== ALREADY ON THIS PAGE (planned earlier) ==\n" + "\n".join(f.brief() for f in filled)
                            + "\n\n" if filled else "")
                         + "== FORM FIELDS ==\n" + "\n".join(f.brief() + (f"\n    {h[f.id]}" if f.id in h else "")
                                                             for f in fields)
                         + ("\n\n== ADD BUTTONS ==\n" + "\n".join(f"[{a['id']}] {a['text']} (section: {a['section']})"
                                                                for a in adds) if adds else "")
                         + (f"\n\n== FEEDBACK ==\n{feedback}" if feedback else ""))]
    schema = create_model('ApplicationFieldPlan',
        add=(list[int], PField(default_factory=list)),
        **{f'field_{f.id}': (Answer, PField(..., description=f'Answer ONLY field [{f.id}]: {f.label}; kind={f.kind}'))
           for f in fields})
    out = llm.structured_invoke(model, schema, msgs, first="function_calling", log=log)
    answers = {}
    for f in fields:
        answer = getattr(out, f'field_{f.id}').model_copy(update={'id':f.id})
        # These provenance labels are issued by resolve()/enforce() after a
        # real answer, learned retrieval or lookup. A model cannot grant
        # itself the exemption from the independent source checker.
        if answer.source == 'human':
            answer = answer.model_copy(update={'source':'none','value':'','ask_human':True,
                'flag':'planner claimed a human answer; candidate confirmation required'})
        elif answer.source in ('learned', 'lookup'):
            answer = answer.model_copy(update={'source':'written'})
        if answer.source == 'already_filled' and not (f.value and forms.same_value(answer.value, f.value, f.kind,f.label)):
            answer.source = 'applicant' if in_applicant(answer.value, ctx.get('_applicant') or {}) else 'written'
        answers[f.id] = answer
    from jobagent.filling.routing import route,word_limits
    from jobagent.filling.facts import compile_facts
    facts=compile_facts(ctx.get('_applicant') or {},ctx.get('_jd_text',''),ctx.get('TODAY',''))
    repairs=[]
    for field in fields:
        a=answers[field.id];r=route(field,facts);bound=[x for x in facts if x.id in r.fact_ids]
        limits=word_limits(field,bound)
        if field.kind=='textarea' and a.value and limits and not limits[0]<=len(a.value.split())<=limits[1]:
            repairs.append({'field_id':field.id,'draft':a.value,'word_limits':limits})
    if repairs:
        from jobagent.filling.planned import Drafts
        fixed=llm.structured_invoke(model,Drafts,[SystemMessage(
            'Repair each supplied draft to its exact word_limits using only the supplied resume/company evidence. '
            'Do not invent personal history. Return one draft per field, source written, with an evidence quote.'),
            HumanMessage(json.dumps({'repairs':repairs,'resume':ctx.get('RESUME',''),'company':ctx.get('COMPANY','')}))],first='function_calling',log=log)
        for item in repairs:
            value=next((x.value for x in fixed.drafts if x.field_id==item['field_id']),None)
            low,high=item['word_limits'];a=answers[item['field_id']]
            if value and low<=len(value.split())<=high:answers[item['field_id']]=a.model_copy(update={'value':value})
            else:answers[item['field_id']]=a.model_copy(update={'value':'','flag':'writer did not satisfy word limits'})
    return answers, out.add


class Check(BaseModel):
    id: int
    supported: bool = PField(description="The cited file really states this (or the written text is truthful to the "
                                         "RESUME); false if it was assumed")
    value: str = PField("", description="Corrected value when not supported and the files do give the answer "
                                        "(an option copied exactly); '' otherwise")
    ask_human: bool = PField(False, description="Not supported and no file gives it: ask the candidate")


class Checks(BaseModel):
    checks: list[Check]


CHECK_PROMPT = """You check a planned job application against the candidate's files. For each planned answer
(field, value, cited source, reasoning) decide whether the cited file REALLY states it. An answer is unsupported when
the file is silent and the planner assumed it (a language not listed, an eligibility, a consent the candidate never
gave, an option chosen while the APPLICANT entry for that question says another that is offered). For unsupported
answers give the value the files do support, or ask_human when none does. Written answers (source written) are
supported when true to the RESUME. Following an APPLICANT entry's instructions is support, EXCEPT that an instruction which
points at the posting ("use the JD's percentage", "match the location") is satisfied only when the JD text given to you states
that fact: check the answer against the JD, and where the JD states a value the answer contradicts, correct it to the option that
means the JD's value (a numeric range by meaning: "30% or less" is not "50% or more"); where the JD is silent the instruction's
own fallback applies. A school, employer or person must be the actual one the files name, never a similar-sounding neighbour.
These rules are also support:
choosing "I don't wish to answer" for self-identification APPLICANT leaves
empty. An answer listed as a list of words gives variants of one answer: any of
them is supported. APPLICANT wins over the RESUME where they disagree (never swap one for the other: that is flagged, not
corrected). A corrected value for a choice field must be one of its listed options, copied exactly. Return one check
per planned answer."""


def _leaves(x) -> list[str]:
    if isinstance(x, dict):
        return [v for k, y in x.items() if k not in ("instructions", "seen", "question") for v in _leaves(y)]
    if isinstance(x, list):
        return [v for y in x for v in _leaves(y)]
    if isinstance(x, bool):
        return ["Yes" if x else "No"]
    return [str(x)] if x not in (None, "") else []


def in_applicant(value: str, data: dict) -> bool:
    """The answer file holds this value: as an answer or one of an answer's listed variants (option wording aside:
    "Masters" for "Master's degree", "Yes" for true)."""
    vals = [v for _, e in applicant.entries(data) for v in _leaves(e.get("answer"))]
    want = value.rsplit(" > ", 1)[-1]
    nums = [float(v) for v in vals if re.fullmatch(r"\d+(\.\d+)?", v)]
    return any(forms.match_option(v, [want], cutoff=88)[0] is not None for v in vals) or \
        any(forms.in_range(want, n) for n in nums)


def check(fields: list[forms.Field], answers: dict[int, Answer], ctx: dict, model, log) -> None:
    """A second look at the plan: answers a file doesn't really support are corrected or go to the candidate."""
    from jobagent.filling.facts import owner_only,compile_facts,resolve as resolve_fact,entity_scope
    from jobagent.filling.routing import family,resolve_routed,contact_party
    literal_prefills = set()
    facts = compile_facts(ctx.get('_applicant') or {},ctx.get('_jd_text',''),ctx.get('TODAY',''))
    for f in fields:
        a=answers.get(f.id)
        contact_kind = family(f.label)
        contact_name = bool(re.fullmatch(r'(?i)(?:(?:legal|preferred) )?(?:first|last|given|family|full) name\s*\*?',f.label))
        contact = contact_kind in ('email','phone','legal_name','preferred_name') or contact_name
        if a and a.source == 'already_filled' and contact:
            proof = resolve_routed(f,facts)
            if proof is None and contact_name and not entity_scope(f.section) and \
                    contact_party(f.label+' '+f.section+' '+f.help)=='applicant':
                proof = resolve_fact(f,facts)
            bound = [fact for fact in facts if proof is not None and fact.id in proof.fact_id.split(',')]
            same = (lambda left,right: forms.same_value(left,right,f.kind,f.label,f.multiple)) if contact_kind=='phone' else \
                   (lambda left,right: left.strip()==right.strip())
            # UI text alone is not owner evidence. Require one correctly scoped
            # explicit contact fact; the phone renderer may use its own variants.
            if (len(bound)==1 and bound[0].source.startswith('applicant/') and not bound[0].record
                    and proof.value is not None and a.value and same(proof.value,a.value) and same(a.value,f.value)
                    and any(same(value,a.value) for value in [bound[0].value,*bound[0].variants])):
                answers[f.id] = a = a.model_copy(update={'source':'applicant','ask_human':False,
                    'why':'Prefilled contact matches the scoped owner fact: '+bound[0].source})
                literal_prefills.add(f.id)
        if a and owner_only(f) and a.source in ('resume','jd','company','written','already_filled','none'):
            answers[f.id]=a.model_copy(update={'value':'','ask_human':True,
                'flag':(a.flag+' explicit owner answer required for preference, consent or sensitive history').strip()})
    rows = [f"{f.brief()}\n    PLANNED value={a.value!r} source={a.source} why={a.why!r}"
            for f in fields if (a := answers.get(f.id)) and a.value and a.source not in ("human", "learned", "lookup")
            and f.kind != "file" and f.id not in literal_prefills]
    if not rows:
        return
    # the checker sees the posting too (F30): an instruction like "use the JD's percentage" cannot be validated without it
    extra = jd_passages(ctx.get("_jd_text", ""), fields)
    files = "\n\n".join(f"== {k} ==\n{v}" for k, v in ctx.items() if not k.startswith("_")) + \
        (f"\n\n== JD_PASSAGES ==\n{extra}" if extra else "")
    try:
        checked = [f for f in fields if (a := answers.get(f.id)) and a.value
                   and a.source not in ('human','learned','lookup') and f.kind != 'file' and f.id not in literal_prefills]
        schema = create_model('ApplicationFieldChecks', **{
            f'field_{f.id}': (Check, PField(..., description=f'Check ONLY field [{f.id}]: {f.label}')) for f in checked})
        out = llm.structured_invoke(model, schema, [SystemMessage(CHECK_PROMPT), HumanMessage(
            files + "\n\n== PLANNED ANSWERS ==\n" + "\n".join(rows))], first="function_calling", log=log)
    except Exception as e:
        log(f"apply: plan check failed ({type(e).__name__}); unvalidated answers require review")
        for f in checked:
            a=answers[f.id]
            answers[f.id]=a.model_copy(update={'value':'','ask_human':True,
                'flag':(a.flag+' source checker unavailable').strip()})
        return
    data = ctx.get("_applicant") or {}
    source_facts=compile_facts(data,ctx.get('_jd_text',''),ctx.get('TODAY',''))
    h = hints(fields, ctx.get("_jd", {}).get("company", ""), data, related=False)  # the file must really say it
    for c in [getattr(out, f'field_{f.id}').model_copy(update={'id':f.id}) for f in checked]:
        a = answers.get(c.id)
        if a is None or c.supported:
            continue
        f = next((x for x in fields if x.id == c.id), None)
        instr = h.get(c.id, "")
        # instructions are support only for choices that do not depend on facts outside the applicant's file: an instruction that
        # points at the posting ("use the JD's percentage"), or a question about WHICH institution, must be validated against that
        # source, not waved through because an instruction exists (F29/F30)
        bound=resolve_fact(f,source_facts) if f else None
        if a.source == "applicant" and bound and bound.value is not None and forms.same_value(bound.value,a.value,f.kind,f.label):
            continue  # the answer to THIS question is explicit, unconditional and rendered correctly
        jd_rule = "instructions=" in instr and re.search(r"(?i)\b(jd|job description|posting|listing)\b", instr) \
            and not (f and forms.is_identity(f.label))
        if a.source == "applicant" and jd_rule and c.value and not c.ask_human \
                and f and f.options and forms.strict_option(c.value, f.options) is not None:
            # an instruction that points at the posting was followed with a value the posting contradicts: the checker read the
            # posting and names the option that means its value
            log(f"  check: [{c.id}] {a.value[:40]!r} -> {c.value[:40]!r} (the posting says otherwise)")
            answers[c.id] = a.model_copy(update={"value": c.value, "flag": (a.flag + " corrected by the check against the posting").strip()})
            continue
        if a.source == "applicant":
            # credited to the candidate's own file but not in it (or in conflict with the resume): theirs to say
            log(f"  check: [{c.id}] {a.value[:40]!r} isn't in applicant.yaml as planned; asking the candidate")
            answers[c.id] = a.model_copy(update={"ask_human": True, "value": "",
                                                 "flag": (a.flag + f" planned {a.value[:40]!r}").strip()})
            continue
        if c.value and f and f.options and forms.strict_option(c.value, f.options) is None:
            # a "correction" that isn't an offered option is no fix
            answers[c.id] = a.model_copy(update={"value":"", "ask_human":True,
                "flag": (a.flag + f" check suggests unavailable {c.value[:60]!r}").strip()})
            continue
        if c.value and not c.ask_human and c.value.strip().lower() not in ("ask_human", "ask human", "none"):
            log(f"  check: [{c.id}] {a.value[:40]!r} -> {c.value[:40]!r}")
            answers[c.id] = a.model_copy(update={"value": c.value, "flag": (a.flag + " corrected by the check").strip()})
        else:
            log(f"  check: [{c.id}] {a.value[:40]!r} is assumed; asking the candidate")
            answers[c.id] = a.model_copy(update={"ask_human": True, "value": ""})


def _tie_break(model, log):
    class Pick(BaseModel):
        index: int = PField(description="Index of the option that means the answer, -1 if none does")

    def pick(question: str, answer: str, options: list[str]) -> str | None:
        listing = "\n".join(f"{i}: {o}" for i, o in enumerate(options[:150]))
        try:
            p = llm.structured_invoke(model, Pick, [HumanMessage(
                f"Form question: {question}\nIntended answer: {answer}\nOptions:\n{listing}\n"
                "Which option means the intended answer? -1 if none.")], first="function_calling", log=log)
        except Exception:
            return None
        return options[p.index] if 0 <= p.index < len(options) else None
    return pick


ENTRY_OK = re.compile(r"(?i)work experience|employment|education|^experience")
ERRORS_HEAD = re.compile(r"(?i)^errors? found|^\d+ errors?|^error")
COVER_WORD = re.compile(r"(?i)cover")
RESUME_WORD = re.compile(r"(?i)resume|r\u00e9sum\u00e9|\bcv\b|curriculum")


def upload_role(label: str, section: str = "") -> str:
    """'resume', 'cover_letter' or '' for an upload, from its OWN caption: the label's parts in order (the explicit caption first,
    then a fallback container text, then the input's id or name). A part that names exactly one role decides; a part naming both
    ("Resume and Cover Letter") or neither is passed over; if no part decides the role is left to the planner, never guessed. Only a
    generic "upload a file" defaults to the resume after checking its explicit section caption. Surrounding text can no longer turn
    a Resume caption into a cover letter."""
    parts = [p for p in re.split(r"\s/\s", label or "") if p.strip()]
    for part in parts:
        cover, resume = bool(COVER_WORD.search(part)), bool(RESUME_WORD.search(part))
        if cover and not resume:
            return "cover_letter"
        if resume and not cover:
            return "resume"
    if re.search(r"(?i)upload a file", label or ""):
        cover, resume = bool(COVER_WORD.search(section)), bool(RESUME_WORD.search(section))
        if cover and not resume:
            return "cover_letter"
        if resume and not cover:
            return "resume"
        if cover and resume:
            return ""
        return "resume"
    return ""


NOT_POSTAL = re.compile(r"(?i)e-?mail|\burl\b|web\s?site|\bip address\b|\bmac address\b|\blinkedin\b|\bgithub\b|\bportfolio\b")
POSTAL_CODE_Q = re.compile(r"(?i)\b(zip|postal|post\s?code|pin\s?code)\b")
PHONE_Q = re.compile(r"(?i)\b(phone|telephone|mobile|cell|fax|tel)\b")


def not_postal(label: str, kind: str = "") -> bool:
    """Is this field clearly NOT a postal-address part? The ONE classifier behind the address helpers, the selected-address
    enforcement and the address question to the candidate, so they cannot disagree. Intent comes from the question, with the input type as
    evidence: an email or link is never postal; a `tel` input is a phone UNLESS its question is explicitly a postal code (sites use
    type=tel for the numeric keyboard of a ZIP), and a question that names a phone is a phone whatever its type."""
    label = label or ""
    if kind in ("email", "url") or NOT_POSTAL.search(label):
        return True
    if kind == "tel":
        return not POSTAL_CODE_Q.search(label) or bool(PHONE_Q.search(label))
    return False


def is_address(label: str, kind: str = "") -> bool:
    """An address part ("City", "State", "Postal Code", "Address Line 1"), not a question that mentions one
    ("Are you a current Federal, State or local government employee?")."""
    if not_postal(label, kind):
        return False                              # "Your email address" asks for an email, not a postal address; a ZIP typed tel still is one
    return bool(ADDRESS.search(label)) and (len(label) <= 40 or re.search(r"(?i)\baddress\b", label) is not None)


ADDRESS = re.compile(r"(?i)\baddress\b|\bstreet\b|^\s*city\b|\bstate\b|^\s*region\b|province|postal|\bzip\b|post\s?code|pin\s?code|county|"
                     r"current location|location \(city\)")


ENTRY_KINDS = {"role": re.compile(r"(?i)work experience|employment"), "degree": re.compile(r"(?i)education")}


def entry_room(view: forms.PageView, ctx: dict) -> dict:
    """How many more entries each repeated section may get: roles on the resume / degrees on file, minus the
    entries the form shows ("Work Experience 1", "Education 2", ...)."""
    data = ctx.get("_applicant") or {}
    need = {"role": len(applicant.answer("Work history", data) or []), "degree": len(applicant.degrees(data))}
    shown = {k: len({f.section for f in view.fields if pat.search(f.section)}) for k, pat in ENTRY_KINDS.items()}
    return {k: need[k] - shown[k] for k in need}


REFERRAL_OPTION = re.compile(r"(?i)referr")
HEARD = re.compile(r"(?i)hear about|heard about|how did you (find|learn)|^\s*source\b")


def own_site_option(options: list[str], company: str) -> str:
    """The option meaning the company's own website / careers site ("Adobe Source > Adobe.com", "Palantir Website",
    "Company careers page")."""
    core = re.sub(r"(?i)\b(inc|llc|corp(oration)?|technologies|ltd|co)\b\.?|[^a-z0-9 ]", "", company.lower()).strip()
    leaf = lambda o: o.rsplit(" > ", 1)[-1].lower()
    for test in (lambda o: core and core in leaf(o) and re.search(r"website|careers?|\.com|site", leaf(o)),
                 lambda o: re.search(r"(company|corporate) (website|careers?|site)|careers? (site|page|website)", leaf(o)),
                 lambda o: core and core in leaf(o) and not re.search(r"employee|referr|event|recruiter|academy|max", leaf(o)),
                 lambda o: re.search(r"\bwebsite\b|\bcareers?\b", leaf(o)) and not REFERRAL_OPTION.search(o)):
        hit = next((o for o in options if test(o)), None)
        if hit:
            return hit
    return ""


def enforce_selected_address(todo: list[forms.Field], answers: dict, ctx: dict) -> None:
    """Apply the prepared address only to recognized applicant postal controls."""
    selected = ctx.get("_application_address")
    if not selected:
        return

    address = selected["address"]
    matched = match_entries(todo, ctx.get("_jd", {}).get("company", ""), ctx["_applicant"])

    for f in todo:
        if not_postal(f.label, f.kind):
            continue                      # an email / link / phone field is never filled from the postal address (a tel-typed ZIP is not skipped)
        question = matched.get(f.id, ("", {}))[1].get("question")

        if question == "Current address":
            label = f.label.lower()

            if re.search(r"line\s*2|address\s*2|apartment|suite|\bunit\b", label):
                variants = [address.get("line2", "")]
            elif re.search(r"country", label):
                variants = [address["country"], "United States of America", "United States", "USA", "US"]
            elif re.search(r"county", label):
                variants = [address.get("county", "")]
            elif re.search(r"postal|\bzip", label):
                variants = [address["postal_code"]]
            elif re.search(r"state|province|region", label):
                variants = [address["state"], selected.get("state_code", "")]
            elif re.search(r"city|town", label):
                variants = [address["city"]]
            elif re.search(r"full|complete", label):
                variants = [
                    f"{address['line1']}, {address['city']}, "
                    f"{address['state']} {address['postal_code']}"
                ]
            else:
                variants = [address["line1"]]
        else:
            continue

        variants = list(dict.fromkeys(v for v in variants if v))
        value = variants[0] if variants else ""

        if f.options:
            normalized = {forms._norm(v) for v in variants}
            value = next(
                (
                    option
                    for option in f.options
                    if forms._norm(option) in normalized
                ),
                value,
            )
        elif f.kind == "combobox":
            value = " | ".join(variants)

        answers[f.id] = Answer(
            id=f.id,
            value=value,
            source="lookup",
            why="job-specific address selected before filling and confirmed by geocoding",
            flag="web-selected application address" if value else "",
            ask_human=f.required and not value,
        )

def enforce(todo: list[forms.Field], answers: dict, ctx: dict, log) -> None:
    """Apply the prepared address and the user's referral-answer policy."""
    enforce_selected_address(todo, answers, ctx)

    addr = applicant.answer("Current address", ctx.get("_applicant")) or {}
    has_addr = isinstance(addr, dict) and any(
        addr.get(key) for key in ("line1", "city", "postal_code")
    )

    contact = ctx.get("REFERRAL")
    contact = contact if isinstance(contact, dict) else {}
    company = ctx.get("_jd", {}).get("company", "")
    from jobagent.filling.facts import compile_facts,resolve as resolve_fact
    evidence=compile_facts(ctx.get('_applicant') or {},ctx.get('_jd_text',''),ctx.get('TODAY',''))
    from jobagent.filling.routing import family,route,resolve_routed,personal_facts,answer_sheet_facts,contact_party
    application_facts=answer_sheet_facts(ctx.get('ANSWERS_FOR_THIS_APPLICATION',''))
    from jobagent.filling import locality
    application_facts+=locality.declarations(ctx,todo)
    evidence+=personal_facts(ctx)+application_facts
    for field in todo:
        answer=answers.get(field.id)
        if answer is None or answer.source=='human':continue
        routing=route(field,evidence)
        exact_application_answer=any(not fact.record and forms._norm(field.label) in map(forms._norm,fact.aliases)
                                     for fact in application_facts)
        if (answer.source=='learned' and not exact_application_answer
                and routing.family not in ('gender','race','veteran','disability','hispanic','ip_ownership','immigration_support')
                and not (routing.family=='job_locality' and locality.enabled(ctx))):continue
        if routing.family not in ('start_date','preferred_name','portfolio_link','external_sharing','residency','job_locality','clearance_eligibility','clearance_held','arbitration','read_ack','event_history','account_status','privacy_consent','future_contact','sms_consent','ai_consent','demographic_consent','ai_policy_ack','location','gender','race','veteran','disability','hispanic','sponsorship','discipline','current_title','current_employer','ip_ownership','immigration_support') and not exact_application_answer:continue
        decision=resolve_routed(field,evidence,routing)
        if decision is None and (exact_application_answer or routing.family=='sponsorship'):decision=resolve_fact(field,evidence)
        actual_location=routing.family=='location' and contact_party(field.label+' '+field.section+' '+field.help)=='applicant'
        if (actual_location and decision is not None and decision.value is None and
                decision.reason=='source value not offered' and field.kind=='combobox'):
            # An autocomplete's initial suggestions are not its whole city
            # catalogue. Search the known owner value; fill_field must still
            # accept and verify a real offered option before marking success.
            from dataclasses import replace
            decision=resolve_routed(replace(field,options=[],options_state='partial'),evidence,routing)
        if decision is None:
            if actual_location:
                answers[field.id]=answer.model_copy(update={'value':'','ask_human':True,
                    'flag':'actual residence is not established by the available sources','lookup':''})
            continue
        if decision.value is not None:
            answers[field.id]=answer.model_copy(update={'value':decision.value,'source':'applicant','why':decision.reason or decision.source,'ask_human':False,'flag':'','lookup':''})
        elif (decision.reason.startswith('explicit') or actual_location or
              routing.family in ('gender','race','veteran','disability','hispanic','sponsorship','discipline') and decision.reason=='source value not offered'):
            answers[field.id]=answer.model_copy(update={'value':'','ask_human':True,'flag':decision.reason,'lookup':''})


    for field in todo:
        bound=resolve_fact(field,evidence)
        previous=answers.get(field.id)
        if bound.reason=='current OR future sponsorship' and bound.value is not None and family(field.label)!='immigration_support' and not (
                previous and previous.source in ('human','learned')):
            answers[field.id]=Answer(id=field.id,value=bound.value,source='applicant',why=bound.reason)
        decision = referrals.answer_for(field, contact, company)

        if decision is not None:
            answers[field.id] = Answer(id=field.id, **decision)
            continue

        answer = answers.get(field.id)
        if answer is None:
            continue

        if (
            is_address(field.label, field.kind)
            and not has_addr
            and (answer.value or answer.lookup)
            and not field.value
        ):
            answers[field.id] = answer.model_copy(update={
                "value": "",
                "source": "none",
                "ask_human": True,
                "lookup": "",
                "flag": "address data is unavailable",
            })


RULE = re.compile(r"(?i)^\s*rule\s*:\s*")


def ask_human(hitl, f: forms.Field, company: str, host: str, log, timeout_s: float = 1800) -> tuple[str, str]:
    """Ask the candidate about one field now (`jobagent hitl`). Returns ("answer", text) for this application or
    ("rule", text): how to answer questions like this one, kept in applicant.yaml for every company."""
    from jobagent.tools.hitl import HitlTimeout
    opts = f" Options: {' | '.join(f.options[:25])}." if f.options else ""
    try:
        ans = hitl.ask(f"{company} application asks: \"{f.label[:250]}\"{opts} Reply with the answer for this "
                       "application, or 'rule: <how to answer questions like this>' to teach the agent for every "
                       "company ('skip' leaves it empty).", timeout_s=timeout_s).strip()
    except HitlTimeout:
        log(f"apply: no answer to \"{f.label[:60]}\" within {timeout_s / 60:.0f} min; left for review")
        return "answer", ""
    if not ans or ans.lower() == "skip":
        return "answer", ""
    if RULE.match(ans):
        rule = RULE.sub("", ans).strip()
        learned.add(f.label, f.options, "", company, host, rule=rule)
        log(f"apply: learned a rule for \"{f.label[:60]}\": {rule[:100]}")
        return "rule", rule
    why = misfit(f, ans)
    if why:  # e.g. a referrer's name typed into the compensation prompt: ask once more before using or saving it
        log(f"apply: the reply to \"{f.label[:60]}\" looks like it answers another question ({why}); asking again")
        try:
            again = hitl.ask(f"Your reply {ans[:80]!r} to \"{f.label[:200]}\" looks like the answer to a different "
                             f"question ({why}). Reply again with the answer to THIS question, 'keep' to use your reply "
                             "as it is, or 'skip'.", timeout_s=timeout_s).strip()
        except HitlTimeout:
            log("apply: no second reply; the field is left for review")
            return "answer", ""
        if not again or again.lower() == "skip":
            return "answer", ""
        if again.lower() != "keep":
            if RULE.match(again):
                rule = RULE.sub("", again).strip()
                learned.add(f.label, f.options, "", company, host, rule=rule)
                return "rule", rule
            ans = again
    learned.add(f.label, f.options, ans, company, host)
    return "answer", ans


class Fit(BaseModel):
    fits: bool = PField(description="The reply is a plausible answer to this question (any value, right or wrong)")
    why: str = PField("", description="When it doesn't fit: what the reply looks like instead, in a few words")


def misfit(f: forms.Field, ans: str) -> str:
    """Why a reply plainly doesn't answer the field's question ('' when it does, or when unsure): the fast model."""
    if f.options and any(forms._norm(ans) == forms._norm(o) for o in f.options):
        return ""
    try:
        out = llm.structured(Fit, "fast", timeout=60).invoke([HumanMessage(
            f"Form question: {f.label[:300]!r}" + (f" Options: {' | '.join(f.options[:20])}." if f.options else "")
            + f"\nThe candidate replied: {ans[:300]!r}\nIs this a plausible answer to this question? Only a reply that "
              "plainly answers something else (a person's name for a salary, a date for a yes/no) does not fit.")])
    except Exception:
        return ""
    return "" if out.fits else (out.why or "it doesn't match the question")


def consult_learned(todo: list[forms.Field], answers: dict, ctx: dict, model, log) -> None:
    """Questions applicant.yaml didn't answer: look up what the candidate taught on earlier forms (data/learned.yaml,
    only the few entries closest to each question) and plan those fields again with them."""
    stuck = [f for f in todo if f.kind != "file" and not is_address(f.label, f.kind)
             and ((a := answers.get(f.id)) is None or a.ask_human or (f.required and not a.value and not forms.has_value(f)))]
    if not stuck:
        return
    company = ctx.get("_jd", {}).get("company", "")
    found, lines = [], []
    for f in stuck:
        try:
            near = learned.relevant(f.label, company)
        except Exception as e:
            log(f"apply: learned lookup failed ({type(e).__name__})")
            return
        if near:
            found.append(f)
            lines += [f"[{f.id}] {f.label[:120]!r}:"] + [
                f"    - {e['question']!r}: " + (f"rule: {e['instructions']}" if e.get("instructions")
                                                 else f"answer {e.get('answer')!r} (given for {e.get('company')})")
                for e in near]
    if not found:
        return
    log(f"  learned.yaml has something close for {len(found)} question(s); planning them again with it")
    try:
        again, _ = plan(found, {**ctx, "LEARNED": "\n".join(lines)}, model, log,
                        "Answer these with the LEARNED entries shown for each (follow a rule for this form's options);"
                        " if they don't fit the question, ask_human true.")
    except Exception as e:
        log(f"apply: planning with learned entries failed ({type(e).__name__})")
        return
    for i, a in again.items():
        if a.value and not a.ask_human:
            answers[i] = a.model_copy(update={"source": "learned"})


def resolve(todo: list[forms.Field], answers: dict, ctx: dict, model, env: dict, log,
            deferred: list | None = None) -> None:
    """Lookups the planner asked for, then the questions only the candidate can answer."""
    from jobagent.filling.agreements import permission, agreement_value
    if permission(learned.load()):
        for f in todo:
            value = agreement_value(f)
            if value is not None and getattr(answers.get(f.id), 'source', '') != 'human':
                answers[f.id] = Answer(id=f.id, value=value, source='learned',
                                      why='owner standing agreement permission in data/learned.yaml')
    from jobagent.tools import lookup
    need = [f for f in todo if (a := answers.get(f.id)) and a.lookup]
    if need:
        results = []
        for f in need:
            r = lookup.run(answers[f.id].lookup)
            log(f"  lookup {answers[f.id].lookup[:80]!r} -> {r[:120]!r}")
            results.append(f"[{f.id}] {answers[f.id].lookup} => {r}")
        try:
            again, _ = plan(need, ctx, model, log, "LOOKUP RESULTS:\n" + "\n".join(results)
                         + "\nGive the final answers now (lookup '').")
            for i, a in again.items():
                answers[i] = a.model_copy(update={"lookup": "", "source": a.source if a.source != "none" else "lookup"})
        except Exception as e:
            log(f"apply: planning after lookups failed ({type(e).__name__})")
        enforce(todo, answers, ctx, log)  # restore selected address and referral rules
    consult_learned(todo, answers, ctx, model, log)
    if env.get("hitl") is None:
        return
    unanswered = [f for f in todo if f.kind != "file" and not forms.has_value(f)
                  and not (answers.get(f.id) and answers[f.id].value)]
    # ask only what matters: a required field, or a question (choice field) the planner says only the candidate
    # can answer; an optional text box with no data (Address Line 2) stays empty
    flagged = [f for f in unanswered if answers.get(f.id) and answers[f.id].ask_human
               and (f.required or f.kind not in forms.TEXT_KINDS or HEARD.search(f.label))]
    # a required field the planner left empty without asking may vanish once the page is filled (the To date of a
    # job marked "I currently work here"): asked after filling, if it's still there
    later = [f for f in unanswered if f.required and f not in flagged and not is_address(f.label, f.kind)]
    if deferred is not None:
        deferred += later
        ask = flagged + [f for f in unanswered if f.required and is_address(f.label, f.kind) and f not in flagged]
    else:
        ask = flagged + later
    addr = [f for f in ask if is_address(f.label, f.kind)]
    if addr:
        # the address belongs in applicant.yaml's address entry (not a learned answer): one request for all its fields
        from jobagent.tools.hitl import HitlTimeout
        try:
            ans = env["hitl"].ask(f"{env['company']} application needs your address ({', '.join(f.label[:30] for f in addr)}). "
                                  "Fill 'Current address' in data/applicant.yaml, then answer 'done' ('skip' leaves it "
                                  "for review).", timeout_s=env.get("ask_s", 1800)).strip().lower()
        except HitlTimeout:
            ans = ""
        if ans == "done":
            if not ctx.get("_application_address"):
                ctx["APPLICANT"] = applicant.text()
            try:
                answers.update(plan(addr, ctx, model, log)[0])
                enforce(addr, answers, ctx, log)
            except Exception as e:
                log(f"apply: re-planning the address failed ({type(e).__name__})")
        else:
            log("apply: address left for review")
    for f in ask:
        if f in addr:
            continue
        kind, text = ask_human(env["hitl"], f, env["company"], env["host"], log, env.get("ask_s", 1800))
        if kind == "rule":  # plan this field again with the candidate's new rule
            try:
                again, _ = plan([f], {**ctx, "LEARNED": f"[{f.id}] rule: {text}"}, model, log,
                                f"RULE FROM THE CANDIDATE for this question: {text}")
                if again.get(f.id) and again[f.id].value:
                    answers[f.id] = again[f.id].model_copy(update={"source": "learned", "ask_human": False})
            except Exception as e:
                log(f"apply: planning with the new rule failed ({type(e).__name__})")
        elif text:
            answers[f.id] = Answer(id=f.id, why="asked the candidate", value=text, source="human")


def _key(f: forms.Field) -> tuple:
    if f.kind == "file":  # native ID or preserved lazy caption stays stable after mounting/uploading
        return (f.frame, f.kind, f.label.rsplit(" / ", 1)[-1], f.slot)
    return (f.frame, f.kind, f.label[:120], (f.frame_identity+':'+f.identity) if f.identity else f.section)


class PlannerFailed(RuntimeError):
    """The answer planner raised: nothing on the page could be answered. The fields found are still recorded (outcome
    `unplanned`), and the run ends `blocked`, never in review."""


class FormNotReady(RuntimeError):
    """Startup exhausted its loading wait without finding an application or an opening control."""


class RateLimited(FormNotReady):
    """An empty application answered HTTP 429; wait rather than invent a challenge."""
    def __init__(self, url, retry_after=''):
        self.retry_after=str(retry_after or '')[:160].replace('\n',' ').replace('\r',' ')
        super().__init__(f'The portal returned HTTP 429 at {challenge.safe_url(url)}; retry later.'+
                         (f' Server Retry-After: {self.retry_after}.' if self.retry_after else '')+
                         ' No human-verification challenge was inferred.')


def _check_start_rate_limit(page, response):
    """Read an actual navigation status without issuing another network request."""
    status=getattr(response,'status',None)
    if status!=429:
        try:
            observed=page.evaluate("() => performance.getEntriesByType('navigation')[0]?.responseStatus || 0")
            status=observed if type(observed) is int else status
        except Exception:
            pass  # older browsers and a navigation in progress may not expose this timing
    if status==429:
        headers=getattr(response,'headers',{}) or {}
        raise RateLimited(page.url,headers.get('retry-after','') if isinstance(headers,dict) else '')


# Exit codes of `jobagent apply` / `submit` (what shell chains and the queue see). 3 is "the posting is unavailable"
# (tools/availability.EXIT_UNAVAILABLE).
EXIT_OK, EXIT_FAILED, EXIT_BLOCKED, EXIT_NOT_READY = 0, 1, 4, 5
# 6: a submission may have gone out and is not proven either way (F04): look before anything is sent again
EXIT_UNCERTAIN = 6


def exit_code(result: dict) -> int:
    """0: on the review screen and ready; 5: on the review screen but not ready (blockers listed); 4: blocked (a bot
    check, the planner, a page that keeps refusing Next) and a human is needed; 1: failed or stuck."""
    state = result.get("state")
    if state == "review":
        return EXIT_OK if result.get("ready_to_submit") else EXIT_NOT_READY
    if state == "blocked":
        return EXIT_BLOCKED
    return EXIT_FAILED


def _candidate_types_passwords(page: Page, view, env: dict, log) -> bool:
    """Complete a new-account pair through the vault callback, otherwise hand unknown credentials to the candidate.

    Passwords never enter planning or chat. Returns True once the fields hold a
    value; False if another field blocks, no human channel exists or time expires.
    """
    blockers = env.get('_experimental_blockers') or []
    hitl = env.get('hitl')
    fields = [f for f in view.fields if f.kind == 'password']
    if not fields or not blockers or not all('password' in str(b).lower() for b in blockers):
        return False
    credentials = env.get('registration_credentials')
    if credentials is not None and credentials(view):
        return True
    if not hitl:
        return False
    if env.get('_password_handoffs', 0) >= 2:
        return False
    env['_password_handoffs'] = env.get('_password_handoffs', 0) + 1

    def filled() -> bool:
        try:
            return all(forms.has_value(f) for f in forms.read_page(page).fields if f.kind == 'password')
        except Exception:
            return False
    labels = ", ".join(sorted({f.label for f in fields}))
    log(f"apply: only the password field(s) are left ({labels}); waiting for the candidate to type them")
    try:
        hitl.ask(f"The page needs account credentials that could not be completed from the vault: {labels}. Type them only in the browser window "
                 "(noVNC http://localhost:6080/vnc.html), never in chat. It continues by itself when the "
                 "field(s) hold a value; answer `done` to make it check now.", done_when=filled, timeout_s=env.get('ask_s') or 1500)
    except Exception as exc:
        log(f"apply: the password hand-off ended ({type(exc).__name__}): {str(exc)[:100]}")
    return filled()


def _email_gate(page: Page, env: dict, log, posting_url: str) -> bool:
    """A page with no fields that says a link was just emailed: fetch the portal's mail and open the link (at most twice a run)."""
    from jobagent.tools import email_gate
    count = env.get('_email_gate_count', 0)
    if count >= email_gate.MAX_FOLLOWS:
        return False
    since = env.get('_advance_at') or (datetime.now(timezone.utc) - timedelta(minutes=5))
    opened = email_gate.follow(page, log, since, posting_url)
    if opened:
        env['_email_gate_count'] = count + 1
    return opened


WITHHELD_FLAG = ("withheld: a self-identification question was left blank because no explicit nondisclosure option was offered; "
                 "this is not an answer of No")


def withheld_flag(entry: dict, f, known_blank: bool) -> str:
    """The review flag for an intentional blank on a self-identification choice question, else ''.

    Args:
        entry: The filler's record for the field (its `source` names the owner fact).
        f: The page field.
        known_blank: The field was left empty on purpose and verified empty.

    Returns:
        WITHHELD_FLAG when a choice question about gender/race/veteran/disability/orientation is blank by policy, so the reviewer
        sees it was withheld rather than answered; the outcome vocabulary and readiness are unchanged.
    """
    if not known_blank or getattr(f, 'kind', '') not in ('radio', 'select', 'combobox', 'checkboxes', 'buttons'):
        return ''
    return WITHHELD_FLAG if 'self_identification' in str(entry.get('source', '')) else ''


def outcome_of(e: dict, f) -> str:
    """What happened to one field, as the page shows it now (`f`, None if it is gone): verified | mismatch | failed |
    gone | unplanned | unplanned (optional) | unanswered (required) | left empty (optional)."""
    want = e["filled"] or e["answer"]
    if e.get("planner_failed"):
        return "unplanned"
    if want:
        if e["verified"]:
            return "verified"
        if e.get("error"):
            return "failed"
        return "gone" if f is None else "mismatch"
    if f is None:
        return "gone"
    if e.get("clear"):
        return "verified" if e["verified"] else "failed"
    if getattr(f, "kind", "") == "password" and forms.has_value(f):
        return "verified"        # presence only: readers never expose the credential itself
    if forms.has_value(f):
        return "verified" if e.get('verified') else "unverified prefill"
    if not e.get("answered", True):
        return "unplanned" if e["required"] else "unplanned (optional)"
    return "unanswered (required)" if e["required"] else "left empty (optional)"


BLOCKING = {"unplanned": "no answer was planned", "unanswered (required)": "left empty", "failed": "could not be filled",
            "mismatch": "the page shows a different value", "unverified prefill": "prefilled value has no verification"}


def blockers_of(record: list[dict]) -> list[str]:
    """Why the application is not ready to send: required fields without a verified answer."""
    out = []
    for e in record:
        reason = BLOCKING.get(e.get("outcome", ""))
        if reason and e.get("required") and e.get("kind") == "password":
            reason = "account credential could not be completed from the vault; type it only in the browser window"
        if reason and e.get("required"):
            detail = f": {e['error']}" if e.get("error") else ""
            out.append(f"{e['label'][:60]} (page {e['page']}): required, {reason}{detail}")
    return out


def coverage_blockers(pages: list[dict]) -> list[str]:
    """F17: a page whose frames or regions could not all be read is not known to be fully filled, whatever the fields that
    WERE found say. Each unread part is a reason the application is not ready to send."""
    out = []
    for p in pages:
        for problem in (p.get("extraction") or {}).get("problems", []):
            out.append(f"page {p['page']}: the form was not fully read: {problem}")
    return out


def _blank_entry(f, page_no: int, flag: str) -> dict:
    """A record for a field nobody answered (the planner failed)."""
    return {"page": page_no, "section": f.section, "label": f.label, "kind": f.kind, "required": f.required,
            "options": f.options[:60], "before": f.value, "answer": "", "why": "", "source": "none", "flag": flag,
            "filled": "", "error": "", "answered": False, "planner_failed": True, "frame": f.frame, "slot": f.slot}



def _reconcile_unlisted_school(page,view,ctx,done,page_no,files,log):
    """Evaluate this dependency after all school choices, including added rows."""
    from jobagent.filling.facts import compile_facts
    from jobagent.filling.routing import unlisted_school
    conditional=[f for f in view.fields if re.search(r'(?i)did not see.*(?:university|school)|school (?:is )?not listed',f.label)]
    if not conditional:return view
    facts=compile_facts(ctx.get('_applicant') or {},ctx.get('_jd_text',''),ctx.get('TODAY',''))
    changed=False
    for f in conditional:
        decision=unlisted_school(f,view,facts)
        if decision is None or decision.value is None:continue
        entry=done.setdefault(_key(f),_blank_entry(f,page_no,''))
        entry.update(answer=decision.value,source='applicant',why=decision.reason,identity=f.identity,
                     clear=decision.value=='' and not f.required,answered=True,planner_failed=False,flag='')
        try:
            if decision.value!=f.value:
                entry['filled']=forms.fill_field(page,view,f,decision.value,files)
                changed=True
                log(f"  [{f.kind}] {f.label[:60]!r} <- {decision.value[:60]!r} (school condition)")
            else:entry['filled']=decision.value
            entry['error']=''
        except challenge.Blocked:raise
        except Exception as exc:
            entry.update(error=f'{type(exc).__name__}: {str(exc)[:160]}',answered=False)
    return forms.read_page(page) if changed else view


def fill_page(page: Page, ctx: dict, files: dict, model, log, record: list, page_no: int, env: dict | None = None, known: dict | None = None, errors: list[str] = ()) -> tuple:
    """Plan and fill every field on the current page, then read it all back. Repeats for fields that appear
    after answers (conditional questions), at most 3 rounds. `known`: this page's fields from an attempt the site
    refused; only those its errors name (or that didn't read back) are planned again, nothing is asked twice."""
    from jobagent.filling.facts import key as fact_key
    err = " ".join(errors).lower()
    done: dict[tuple, dict] = {k: e for k, e in (known or {}).items() if not ((e["filled"] or e["answer"] or e.get("clear")) and (not e.get("verified") or e["label"][:25].lower().strip(" *") in err))}
    tie = _tie_break(model, log)
    feedback = ""
    planner_error = None

    def unplanned(todo_now: list, why: str) -> None:
        """The model behind the answers is unusable: every control found still gets a record (outcome unplanned)."""
        nonlocal planner_error
        planner_error = why
        for g in todo_now:
            done[_key(g)] = _blank_entry(g, page_no, f"the planner failed ({why}); nothing was answered")

    for rnd in range(4):
        view = forms.read_page(page)
        from jobagent.filling import oracle_records
        if unsupported := oracle_records.blockers(view):
            # An import can reveal saved cards during this fill. Their absence
            # from editable-field counts is not permission to click Add.
            raise PlannerFailed('; '.join(unsupported))
        from jobagent.filling.oracle_flow import managed_add
        view.adds = [button for button in view.adds if not managed_add(view, button)]
        todo = [f for f in view.fields if _key(f) not in done]
        if not todo:
            break
        if env and env.get('out_dir') and not ctx.get('_application_address'):
            from jobagent.filling import locality
            matched = match_entries(todo, ctx.get('_jd', {}).get('company', ''), ctx.get('_applicant') or {})
            if any(entry.get('question') in {'Current address', 'Current location (city)'}
                   for _, entry in matched.values()) or (locality.enabled(ctx) and any(locality.applies(f) for f in todo)):
                try:
                    application_address.prepare(ctx, env['out_dir'], model, log)
                except application_address.NoUsLocation as e:   # a region or remote posting: go on without a prepared address
                    log(f"apply: address not prepared ({str(e)[:120]}); the fields that need it use the recorded facts or are asked")
                except Exception as e:  # the model / search behind the address choice is down: the planner cannot answer either
                    log(f"apply: address preparation failed ({type(e).__name__}: {str(e)[:120]})")
                    unplanned(todo, f"address preparation failed: {type(e).__name__}: {str(e)[:140]}")
                    break
        forms.discover_options(page, view, log)
        try:
            answers, add = plan(todo, ctx, model, log, feedback, view.adds if rnd == 0 and not known else (),
                                [f for f in view.fields if _key(f) in done])
        except Exception as e:
            log(f"apply: planning failed ({type(e).__name__}: {str(e)[:120]})")
            unplanned(todo, f"{type(e).__name__}: {str(e)[:160]}")  # every control found gets a record
            break
        missed = [f for f in todo if f.id not in answers and f.kind != "file"]
        if missed:  # long forms: the model sometimes skips a few fields; ask again for just those
            log(f"  planning again for {len(missed)} field(s) the plan skipped")
            try:
                answers.update(plan(missed, ctx, model, log, feedback,
                                    filled=[f for f in view.fields if f not in missed])[0])
            except Exception as e:
                log(f"apply: second planning failed ({type(e).__name__})")
        room = entry_room(view, ctx)
        if rnd == 0 and not known:
            # one entry per resume role / degree on file, whatever the plan asked for: code clicks "Add" for them
            for kind, pat in ENTRY_KINDS.items():
                btn = next((a for a in view.adds if pat.search(a["section"] + " " + a["text"])), None)
                for _ in range(max(0, room.get(kind, 0))):
                    if btn is None:
                        break
                    view.frames[btn["frame"]].locator(f'[data-jf-add="{btn["id"]}"]').first.click(timeout=8000)
                    page.wait_for_timeout(1500)
                    log(f"  added a {kind} entry ({btn['section'][:40]})")
                room[kind] = 0
        for i in add[:8]:  # more entries (other sections the plan asked for): their blank fields come next round
            a = next((x for x in view.adds if x["id"] == i), None)
            kind = next((k for k, pat in ENTRY_KINDS.items() if a and pat.search(a["section"] + " " + a["text"])), None)
            if a and kind and room.get(kind, 0) <= 0:
                log(f"  not adding another {kind} entry: the form already has one per {kind} on file")
                continue
            if kind:
                room[kind] -= 1
            if a and not ENTRY_OK.search(a["section"] + " " + a["text"]) and not _has_data(ctx, a["section"]):
                log(f"  not adding an entry under {a['section'][:40]!r}: nothing for it in applicant.yaml")
                continue
            if a:
                view.frames[a["frame"]].locator(f'[data-jf-add="{i}"]').first.click(timeout=8000)
                page.wait_for_timeout(1500)
                log(f"  added an entry: {a['text']} ({a['section'][:40]})")
        enforce(todo, answers, ctx, log)
        check(todo, answers, ctx, model, log)
        apply_variants(todo, answers, ctx, log)
        enforce(todo, answers, ctx, log)
        for f in todo:  # uploads are decided by their caption, not by the model
            if f.kind == "file" and re.search(r"(?i)autofill|auto-fill|parse your resume", f.label):
                answers[f.id] = Answer(id=f.id, why="an autofill box would overwrite filled answers", value="",
                                       source="applicant")
            elif f.kind == "file":
                kind = upload_role(f.label, f.section)
                if kind:
                    answers[f.id] = Answer(id=f.id, why="upload by its caption", value=kind, source="applicant")
        deferred: list[forms.Field] = []
        resolve(todo, answers, ctx, model, env or {}, log, deferred)
        for f in todo:
            a = answers.get(f.id)
            entry = {"page": page_no, "section": f.section, "label": f.label, "kind": f.kind, "required": f.required,
                     "options": f.options[:60], "before": f.value, "answer": a.value if a else "",
                     "why": a.why if a else "",
                     "source": a.source if a else "none", "flag": a.flag if a else "not answered by the planner",
                     "filled": "", "error": "", "answered": a is not None, "frame": f.frame, "slot": f.slot,"identity":f.identity,
                     "field_key": list(fact_key(f))}
            clear_line2 = bool(
                a
                and ctx.get("_application_address")
                and a.source == "lookup"
                and not a.value
                and f.kind in ("text", "textarea")
                and re.search(
                    r"line\s*2|address\s*2|apartment|suite|\bunit\b",
                    f.label,
                    re.I,
                )
                and match_entries(
                    [f],
                    ctx.get("_jd", {}).get("company", ""),
                    ctx["_applicant"],
                ).get(f.id, ("", {}))[1].get("question") == "Current address"
            )

            entry["clear"] = clear_line2
            done[_key(f)] = entry

            if a and forms.unexpected_controls(a.value):
                copy = recover_letter_text(f, a.value, ctx.get('COVER_LETTER', ''))
                if copy != a.value:
                    log(f"  [{f.kind}] {f.label[:60]!r}: control characters in the planned text; used the current letter verbatim")
                    a = a.model_copy(update={'value': copy})
                # otherwise fill_field refuses the text (FillError) and the field is reported failed, never verified

            if not a or (not a.value and not clear_line2) or (f.value and forms.already_shows(a.value, f.value, f.kind)):
                continue
            if f.kind == "file" and a.value not in files:
                entry["flag"] = entry["flag"] or f"no {a.value} file in the job folder"
                continue
            try:
                if env and env.get('checkpoint'):
                    env['checkpoint'](list(done.values()))
                try:
                    entry["filled"] = forms.fill_field(page, view, f, a.value, files, tie)
                except (forms.FillError, challenge.Blocked):
                    raise
                except Exception:  # a click that timed out (an option list closed under it): once more
                    page.keyboard.press("Escape")
                    page.wait_for_timeout(800)
                    entry["filled"] = forms.fill_field(page, view, f, a.value, files, tie)
                log(f"  [{f.kind}] {f.label[:60]!r} <- {entry['filled'][:60]!r} ({a.source})")
            except challenge.Blocked:
                raise
            except Exception as e:
                entry["error"] = f"{type(e).__name__}: {str(e)[:200]}"
                page.keyboard.press("Escape")  # leave no option list open over the next field
                log(f"  [{f.kind}] {f.label[:60]!r}: fill failed: {entry['error'][:160]}")
        page.wait_for_timeout(1200)
        if deferred and env and env.get("hitl"):
            now_view = forms.read_page(page)
            now_shown = {_key(g): g for g in now_view.fields}
            for f in deferred:
                g = now_shown.get(_key(f))
                if g is None or g.value:
                    continue  # gone or filled by the page itself once the rest was answered
                kind, ans = ask_human(env["hitl"], g, env["company"], env["host"], log, env.get("ask_s", 1800))
                entry = done.get(_key(f))
                if kind == "rule" and ans:
                    try:
                        again, _ = plan([g], ctx, model, log, f"RULE FROM THE CANDIDATE for this question: {ans}")
                        ans = again[g.id].value if again.get(g.id) else ""
                    except Exception:
                        ans = ""
                if not ans or entry is None:
                    continue
                entry.update(answer=ans, source="human", flag="")
                try:
                    entry["filled"] = forms.fill_field(page, now_view, g, ans, files, tie)
                except challenge.Blocked:
                    raise
                except Exception as e:
                    entry["error"] = f"{type(e).__name__}: {str(e)[:200]}"
                    page.keyboard.press("Escape")
    # one repair pass: a field that doesn't show its answer now (a section the page rebuilt after an earlier answer,
    # e.g. the address after the country changed) is filled once more
    view = forms.read_page(page)
    now_shown = {_key(g): g for g in view.fields}
    # The source may have changed after this page's plan was made. Its optional
    # Other-only explanation is no longer applicable, even when prefilled.
    contact=ctx.get('REFERRAL')
    contact=contact if isinstance(contact,dict) else {}
    for field in view.fields:
        policy=referrals.answer_for(field,contact,ctx.get('_jd',{}).get('company',''))
        if policy and policy.get('clear') and not field.required and field.kind in ('text','textarea'):
            entry=done.setdefault(_key(field),_blank_entry(field,page_no,field.value))
            entry.update(answer='',filled='',source='lookup',why=policy['why'],clear=True,answered=True,flag='',error='')
    for key, e in done.items():
        g = now_shown.get(key)
        want = "" if e.get("clear") else e["filled"] or e["answer"]
        if g is None or e["kind"] == "file":
            continue
        if e.get("clear"):
            if not g.value:
                continue
        elif not want or forms.already_shows(want, g.value, g.kind):
            continue
        try:
            e["filled"] = forms.fill_field(page, view, g, want, files, tie)
            log(f"  [{g.kind}] {g.label[:60]!r} <- {str(e['filled'])[:60]!r} (repair pass)")
        except challenge.Blocked:
            raise
        except Exception as err:
            e["error"] = f"{type(err).__name__}: {str(err)[:200]}"
            page.keyboard.press("Escape")
    # read-back: every field as the page shows it now
    view = _reconcile_unlisted_school(page,forms.read_page(page),ctx,done,page_no,files,log)
    shown = {_key(f): f for f in view.fields}
    by_label: dict[tuple, list] = {}
    for g in view.fields:
        by_label.setdefault(_key(g)[:3], []).append(g)
    for key, e in done.items():
        f = shown.get(key)
        if f is None and not e.get('identity') and len(by_label.get(key[:3], [])) == 1:
            f = by_label[key[:3]][0]  # the same field; only the heading above it changed
        e["readback"] = f.value if f else "(field gone)"
        if e["kind"] == "file" and e["filled"] and not (f and f.value and Path(e["filled"]).name in f.value):
            # the upload box is replaced by the file's name once attached
            name = Path(e["filled"]).name
            e["readback"] = name if any(name in fr.locator("body").inner_text() for fr in view.frames.values()) \
                else "(no file shown)"
            f = f or forms.Field(id=-1, kind="file", label=e["label"], value=e["readback"])
            f.value = e["readback"]
        want = e["filled"] or e["answer"]
        if f is None:
            e["verified"] = False
        elif e.get("clear"):
            e["verified"] = not f.value and not e["required"]
        elif not want:
            e["verified"] = False  # a nonempty prefill alone is not source verification
        else:
            e["verified"] = forms.same_value(want, f.value, e["kind"],f.label)
        if e['kind']=='file' and e.get('filled'):
            proofs=[proof for proof in getattr(page,'_jobagent_upload_proofs',[]) if proof.identity==e.get('identity')]
            proof=next((proof for proof in reversed(proofs) if proof.verify()),None)
            e['verified']=bool(proof)
            if proof:e.update(readback=proof.name,held_file_sha256=proof.expected,upload_verification=proof.method,
                              replaced_attachment_count=proof.replaced_count)
        e["outcome"] = outcome_of(e, f)
        if f is not None and f.kind == 'checkbox' and e.get('answer'):
            from jobagent.tools import checkbox_answer
            boxes = forms.checkbox_boxes(view)
            box = boxes.get(f.id) or checkbox_answer.Box(f.label, required=f.required)
            intent = checkbox_answer.interpret(e['answer'], box, list(boxes.values()))
            if intent.action == checkbox_answer.DECLINED:
                blank = not forms.has_value(f)
                e.update(outcome='declined' if blank else 'mismatch', answered=False, verified=False, filled='',
                         why='optional disclosure left blank by choice',
                         flag='' if blank else 'a box meant to stay blank is ticked')
        record.append(e)
    if planner_error:
        raise PlannerFailed(planner_error)
    return view, done


def _listing_filters_only(view: forms.PageView) -> bool:
    """A careers search is not an application just because it exposes several filters.

    Require a search heading and exclusively optional search controls. Applicant
    inputs, uploads and application navigation deliberately defeat this test.
    """
    heading = re.compile(r"(?i)^(?:(?:find|search|explore|browse)\b.*\b(?:jobs?|careers?|roles?|opportunities)\b|job search\b|search results\b)")
    if not any(heading.search(h.strip()) for h in view.headings):
        return False
    filters = {"work area", "career status", "country region", "country", "region", "location", "locations",
               "department", "job category", "category", "keywords", "keyword", "job type", "employment type"}
    if len(view.fields) < 2 or any(f.required or f.kind not in {"select", "combobox", "text"} or
            re.sub(r"[^a-z0-9]+", " ", f.label.casefold()).strip() not in filters for f in view.fields):
        return False
    return not any(forms.NEXT.search(b) or forms.SUBMIT.search(b) for b in view.buttons)


def _require_application_page(view: forms.PageView) -> None:
    if _listing_filters_only(view):
        raise RuntimeError("Application navigation reached a careers search page containing only search filters; "
                           "no application questions were planned or answered. Verify the posting's application link.")


IDENTITY_FIELD = re.compile(r"(?i)e-?mail|password|first name|last name|middle name|given name|family name|surname|phone|user\s*name|retype|confirm")


def _account_with_application(view: forms.PageView) -> bool:
    """One page that holds the account fields AND the application (SuccessFactors: email, password, address, citizenship,
    conflict-of-interest and eligibility questions, terms, then 'Apply'). It is the application form, filled like any other
    (the candidate types the password; nothing is sent without their approval), not a sign-in for the sign-in agent."""
    if not any(f.kind == "password" for f in view.fields):
        return False
    return len([f for f in view.fields if f.kind not in ("password", "file") and not IDENTITY_FIELD.search(f.label)]) >= 8


SIGN_IN_HEADING = r"\s*(?:(?:log|sign)[\s-]*in(?:\s+(?:or|to|with|using|and)\b.*)?|create\s+(?:(?:an?|your)\s+)?account)[\s.!:]*"
_CODE_HEADING = re.compile(r"(?i)\s*(?:confirm|verify) your (?:identity|e-?mail(?: address)?)[\s.!:]*")
_CODE_ACTION = re.compile(r"(?i)\s*(?:verify(?: (?:the )?(?:code|e-?mail))?|confirm)\s*")
_RESEND_CODE = re.compile(r"(?i)\s*(?:re-?send|send)(?: (?:me )?(?:a )?(?:new )?(?:verification |security )?code| again)?[\s.]*")


def _split_code_screen(view: forms.PageView) -> bool:
    """A sign-in step holding nothing but an emailed code split over one box per digit (Oracle's "Confirm Your Identity"): the
    account agent reads and enters such codes; the application planner must never see the boxes. Every field must be a numbered
    box of one complete group in one frame, under an identity heading with a verify action and no application action."""
    from jobagent.tools import email_code
    if len({f.frame for f in view.fields}) != 1 or any(f.kind not in ("text", "number", "tel") for f in view.fields) \
            or not email_code.complete_group([f.label for f in view.fields]):
        return False
    if not any(_CODE_HEADING.fullmatch(h) or re.fullmatch(SIGN_IN_HEADING, h, re.I) for h in view.headings):
        return False
    if any((forms.SUBMIT.search(b) and not _RESEND_CODE.fullmatch(b)) or any(p.fullmatch(b.strip()) for p in START) for b in view.buttons):
        return False
    return any(_CODE_ACTION.fullmatch(b) for b in view.buttons)


def _authentication_page(view: forms.PageView) -> bool:
    """Recognize credentials before the application planner sees them, including email-first sign-in and a split emailed code."""
    if any(f.kind == "password" for f in view.fields) or _split_code_screen(view):
        return True
    if len(view.fields) != 1:
        return False
    f = view.fields[0]
    credential = f.kind == "email" or (f.kind == "text" and re.search(r"(?i)\b(e-?mail|user\s*name)\b", f.label))
    from jobagent.tools.portal_auth import icims_identifier_route
    frame=view.frames.get(f.frame)
    if (credential and icims_identifier_route(getattr(frame,'url','')) and
            any(h.strip().casefold()=='welcome' for h in view.headings) and
            any(b.strip().casefold()=='continue' for b in view.buttons)):
        return True
    return bool(credential and any(re.fullmatch(SIGN_IN_HEADING, h, re.I) for h in view.headings))


def _resume_authentication(page, view, ensure_signed_in, log, attempted: set, posting: str | None = None) -> bool:
    """Hand a later credential screen back to the same account agent used at startup.

    A tenant can redirect to its identity service only AFTER the email/privacy
    application page. Credentials must never enter the answer planner. Combined
    registration/application forms remain with the filler and its submit guard.
    """
    if not _authentication_page(view) or _account_with_application(view):
        return False
    signature = (challenge.safe_url(page.url), tuple(view.headings),
                 tuple((f.kind, f.label) for f in view.fields))
    if signature in attempted or len(attempted) >= 3:
        raise FormNotReady('The portal returned to an unresolved authentication screen; no further credential attempt was made')
    if ensure_signed_in is None:
        raise FormNotReady('The portal requires authentication but no account agent is available')
    attempted.add(signature)
    log('apply: a later page requires authentication; handing it to the account agent')
    requested = page.url
    auth = ensure_signed_in(requested)
    if getattr(auth, 'signed_in', True) is False and not _application_left_open(page, auth, requested, posting, log):
        raise FormNotReady('Portal account setup/sign-in did not complete; application filling stopped')
    return True


def _application_left_open(page, auth, requested: str, posting: str | None = None, log=print) -> bool:
    """The account agent did not prove a sign-in but ended inside the requested posting's application. Accepted only on its typed
    outcome AND the same facts judged again now; the open form is kept as it is (a reload can demand another code)."""
    if getattr(auth, 'application_ready', False) is not True:
        return False
    from jobagent.tools import application_handoff
    found, why = application_handoff.open_application(page, requested, posting)
    if not found or _authentication_page(forms.read_page(page)):
        log(f'apply: the application reported open could not be confirmed ({why})')
        return False
    log('apply: continuing in the open application; account sign-in is not confirmed')
    return True


def _temporary_form_error(page: Page, view: forms.PageView) -> bool:
    """A fieldless application error offers a reload, distinct from a verification step."""
    if view.fields or not view.coverage.complete or not any(
            re.fullmatch(r'(?i)reload|try again|retry', b.strip()) for b in view.buttons):
        return False
    try:
        text = page.evaluate(r'''() => {
          const roots = [document];
          for (let i = 0; i < roots.length; i++) for (const e of roots[i].querySelectorAll('*')) {
            const root = e.shadowRoot || window.__jobagentClosedRoots?.get(e);
            if (root) roots.push(root);
          }
          return roots.flatMap(root => [...root.children].filter(e => {
            const box = e.getBoundingClientRect(), style = getComputedStyle(e);
            return box.width && box.height && style.display !== 'none' && style.visibility !== 'hidden';
          }).map(e => e.innerText || '')).join('\n');
        }''')
    except Exception:
        return False
    return bool(re.search(r'(?is)\bapplication form\b.{0,80}\btemporarily unavailable\b', text))


def _start(page: Page, url: str, ensure_signed_in, log, fallback: str | None = None, hitl=None,
           already_open: bool = False) -> forms.PageView:
    """Open the posting and get to the application form: click Apply / Apply Manually, sign in when asked.

    A page saying the job is closed, expired, gone or already applied to raises `availability.Unavailable`. When
    that page is the scraped apply link, the posting itself (`fallback`) is tried first: an apply link can be stale
    while the posting's own Apply button still works (GoDaddy, 2026-11-07)."""
    asked_posting = fallback or url         # the job that was asked for, before any fallback or redirect changes where we are
    response = None if already_open else page.goto(url, wait_until="domcontentloaded")
    signed, empty, reloaded_error = False, 0, False
    email_entry_opened, email_entry_waits = False, 0
    for _ in range(28 if fallback and fallback != url else 18):
        page.wait_for_timeout(4000)
        view = forms.read_page(page)
        policy = getattr(page.context, 'jobagent_policy', None)
        if policy:
            policy(page)
        block = challenge.detect(page)
        if not view.fields and (block is None or block.kind=='unknown'):
            _check_start_rate_limit(page,response)
        if block:
            # a bot check (Cloudflare "Verify you are human", a CAPTCHA) is the candidate's to solve in noVNC
            if hitl is None:
                raise challenge.Blocked(f"a {block.kind} check blocks {challenge.safe_url(page.url)}: solve it in noVNC "
                                   "(http://localhost:6080) and run again")
            challenge.wait_for_user(page, block, hitl, log, timeout_s=900)
            empty = 0
            page.wait_for_timeout(5000)  # the page reloads after a passed check
            continue
        if _temporary_form_error(page, view):
            _check_start_rate_limit(page, response)
            if reloaded_error:
                raise FormNotReady('The portal says its application form is temporarily unavailable after one reload; '
                                   'no application fields were filled. Try later.')
            log('apply: application form temporarily unavailable; reloading the fieldless page once')
            response = page.reload(wait_until='domcontentloaded')
            reloaded_error = True
            continue
        if len([f for f in view.fields if f.kind != "file"]) < 3 and (
                gone := availability.check_page(page, response)):
            if fallback and fallback != url:
                log(f"apply: {page.url} says '{gone.reason}'; trying the posting's own Apply button at {fallback}")
                url, fallback, empty = fallback, None, 0
                response = page.goto(url, wait_until="domcontentloaded")
                continue
            raise gone
        response = None  # the status only describes the first load of a URL
        if (not view.fields and any(re.fullmatch(r'(?i)sign[ -]?in', h.strip()) for h in view.headings)
                and any(EMAIL_SIGN_IN.fullmatch(b.strip()) for b in view.buttons)):
            if email_entry_opened:
                email_entry_waits += 1
                if email_entry_waits >= 3:
                    raise FormNotReady('Email sign-in did not open a credential form; the entry action was not retried')
                continue
            if forms.click_open_application(page, view, EMAIL_SIGN_IN, expected_url=url):
                email_entry_opened = True
                log('apply: opened email sign-in; credentials remain with the account agent')
                continue
        pw = any(f.kind == "password" for f in view.fields)
        if _authentication_page(view) and not signed and not _account_with_application(view):
            if not pw and any(any(p.fullmatch(b.strip()) for p in START) or
                              re.search(r"(?i)^(submit|send|finish|complete)\s+((my|your|this)\s+)?application\b", b.strip())
                              for b in view.buttons):
                raise FormNotReady("The email-only screen mixes sign-in with an application action; manual review is required")
            log("apply: the portal asks to sign in")
            requested = page.url
            auth = ensure_signed_in(requested)
            if getattr(auth, "signed_in", True) is False:
                if not _application_left_open(page, auth, requested, asked_posting, log):
                    raise RuntimeError("Portal sign-in did not complete; application filling stopped")
                signed, response = True, None       # keep the open form
                continue
            signed = True
            response = page.goto(url, wait_until="domcontentloaded")  # back to the posting, signed in
            continue
        if getattr(getattr(view,'coverage',None),'collapsed',[]):
            # A listing can contain collapsed search filters or other utility
            # forms. A published application URL needs no disclosure clicks;
            # load its address without executing scripts or bypassing submit guards.
            opened = next((label for pat in START if (label := forms.click_open_application(
                page, view, pat, expected_url=url, navigation_only=True))), None)
            if opened:
                log(f"apply: opened application address from {opened!r}")
                continue
            from jobagent.tools import disclosures
            if disclosures.expand(page,view,log):
                continue
            raise RuntimeError('Application sections remain collapsed and no non-submitting disclosure control is available; '
                               'startup did not click Apply or plan answers')
        _require_application_page(view)
        if not view.fields and any(forms.NEXT.search(b) for b in view.buttons) and any(
                re.fullmatch(r'(?i)(?:(?:job|your|my) )?application(?: progress)?|apply|my progress',h.strip())
                for h in view.headings):
            return view  # Resume an optional application step; startup never clicks its navigation.
        if len([f for f in view.fields if f.kind != "file"]) >= 3 and (not pw or _account_with_application(view)):
            return view
        if forms.decline_cookies(page, view, log):          # a consent banner can sit over the Apply button (Ericsson)
            view = forms.read_page(page)
        for pat in START:
            # navigation only: a bare "Apply" that is the final button of a form with fields is never clicked here
            if (t := forms.click_open_application(page, view, pat, expected_url=url)):
                log(f"apply: clicked {t!r}")
                break
        else:
            if len(view.fields) >= 1:
                return view
            empty += 1  # still loading (clicks don't wait for the next page), or really nothing here
            if empty >= 10:  # a slow portal can show its form's spinner for half a minute
                if fallback and fallback != url:
                    log('apply: the extracted application link exposed no form; trying the original posting once')
                    url, fallback, empty = fallback, None, 0
                    response = page.goto(url, wait_until='domcontentloaded')
                    continue
                screenshot(page, "/app/state/logs/apply-start.png")
                raise FormNotReady(f"no application form and no Apply button on {challenge.safe_url(page.url)} (buttons: "
                                   f"{view.buttons[:12]}; an Apply control that belongs to a form with fields is never "
                                   "clicked at startup; screenshot state/logs/apply-start.png)")
    return forms.read_page(page)


def run(page: Page, job_dir: str | Path, company: str, *args, **kwargs) -> dict:
    from jobagent.filling.metrics import FillingMetrics,RecordedHitl
    metrics=FillingMetrics();kwargs['_filling_metrics']=metrics
    if kwargs.get('hitl') is not None:kwargs['hitl']=RecordedHitl(kwargs['hitl'],metrics)
    try:
        result=_guarded_run(page,job_dir,company,*args,**kwargs)
    except Exception:
        path=Path(job_dir)/'application'/'application.json'
        if path.exists():
            result=json.loads(path.read_text());result['filling_metrics']=metrics.snapshot()
            path.write_text(json.dumps(result,indent=2))
        raise
    result['filling_metrics']=metrics.snapshot()
    (Path(job_dir)/'application'/'application.json').write_text(json.dumps(result,indent=2))
    return result


def _guarded_run(page: Page, job_dir: str | Path, company: str, *args, **kwargs) -> dict:
    out = Path(job_dir) / "application"
    out.mkdir(parents=True, exist_ok=True)

    def ready(p):
        view = forms.read_page(p)
        if len(view.fields) == 1:
            field = view.fields[0]
            identifier = field.kind == 'email' or (field.kind == 'text' and
                re.search(r'(?i)\b(e-?mail|user\s*name)\b', field.label))
            if identifier and field.value.strip() and not field.invalid:
                # A puzzle can expire and leave the filled identifier behind
                # while its continuation is still disabled. Footer links and
                # that old value do not prove the destination is usable.
                return any(control.is_enabled()
                    for label in view.buttons
                    if any(pattern.search(label) for pattern in (*START, forms.NEXT, forms.SUBMIT))
                        or re.match(r'(?i)^\s*(?:log|sign)[\s-]*in\b', label)
                    for control in forms._visible_buttons(view, label))
        return bool(view.fields or any(START_PATTERN.search(b) for START_PATTERN in (*START,EMAIL_SIGN_IN) for b in view.buttons)
                    or _temporary_form_error(p, view))

    with challenge.session(page, kwargs.get('hitl'), ready, out, kwargs.get('log', print),
                           kwargs.pop('browser_policy', None), kwargs.pop('desktop_fallback', False)):
        try:
            from jobagent.filling import select_strategy
            from jobagent.filling.discovery import Discovery
            discovery=Discovery(page) if select_strategy(kwargs.get('filling_strategy'),resume_job=job_dir) in ('experimental','adaptive') else None
            if discovery:page._jobagent_discovery=discovery
            try:
                return _run(page, job_dir, company, *args, **kwargs)
            finally:
                for proof in getattr(page,'_jobagent_upload_proofs',[]):proof.close()
                if hasattr(page,'_jobagent_upload_proofs'):del page._jobagent_upload_proofs
                if discovery:
                    discovery.close()
                    del page._jobagent_discovery
        except availability.Unavailable as exc:
            checkpoint = out / "checkpoint.json"
            result = json.loads(checkpoint.read_text()) if checkpoint.exists() else {"fields": [], "pages": []}
            result.update(state=exc.status, unavailable_kind=exc.kind, reason=str(exc),
                          url=challenge.safe_url(page.url), resumable=False,
                          browser_mode='desktop' if kwargs.get('already_open') else 'docker',
                          verified=sum(bool(f.get('verified')) for f in result['fields']))
            result['flags'] = [f for f in result['fields'] if not f.get('verified')]
            (out / "application.json").write_text(json.dumps(result, indent=2))
            (out / "application.md").write_text(f"# Application unavailable\n\nState: {exc.status}\n\n"
                                                f"{exc}\n\nNothing was submitted.\n")
            raise
        except FormNotReady as exc:
            checkpoint = out / "checkpoint.json"
            result = json.loads(checkpoint.read_text()) if checkpoint.exists() else {"fields": [], "pages": []}
            limited=isinstance(exc,RateLimited)
            result.update(state="blocked", blocked_by="rate_limit" if limited else "page_start", reason=str(exc),
                          url=challenge.safe_url(page.url), ready_to_submit=False, blockers=[str(exc)],
                          resumable=True, desktop_fallback_requested=False,
                          verified=sum(bool(f.get('verified')) for f in result['fields']))
            if limited:result['retry_after']=exc.retry_after
            result['flags'] = [f for f in result['fields'] if not f.get('verified')]
            (out / "application.json").write_text(json.dumps(result, indent=2))
            (out / "application.md").write_text(
                f"# Application blocked at startup\n\n{exc}\n\n"
                "The page did not expose a usable application. The checkpoint was preserved; "
                "inspect the page and retry when it is ready. No bot challenge was inferred. Nothing was submitted.\n")
            return result
        except challenge.Blocked as exc:
            checkpoint = out / "checkpoint.json"
            result = json.loads(checkpoint.read_text()) if checkpoint.exists() else {"fields": [], "pages": []}
            result.update(state="blocked", blocked_by="challenge", reason=str(exc), url=challenge.safe_url(page.url),
                          ready_to_submit=False, blockers=[str(exc)],
                          resumable=True, desktop_fallback_requested=isinstance(exc, challenge.DesktopFallback),
                          verified=sum(bool(f.get('verified')) for f in result['fields']))
            result['flags'] = [f for f in result['fields'] if not f.get('verified')]
            (out / "application.json").write_text(json.dumps(result, indent=2))
            return result
        except Exception as exc:  # unexpected: leave a durable, honest result (never a clean-looking absence), then fail loudly
            checkpoint = out / "checkpoint.json"
            result = json.loads(checkpoint.read_text()) if checkpoint.exists() else {"fields": [], "pages": []}
            result.update(state="failed", reason=f"{type(exc).__name__}: {str(exc)[:300]}", url=challenge.safe_url(page.url),
                          ready_to_submit=False, blockers=[f"the run failed: {type(exc).__name__}"], resumable=True,
                          verified=sum(bool(f.get('verified')) for f in result['fields']))
            result['flags'] = [f for f in result['fields'] if not f.get('verified')]
            (out / "application.json").write_text(json.dumps(result, indent=2))
            (out / "application.md").write_text(f"# Application failed\n\nState: failed\n\n{result['reason']}\n\n"
                                                "Nothing was submitted.\n")
            raise


def recover_desktop_form(page, log=print):
    """Wait for startup, then reload one incomplete careers screen; never retry a challenge."""
    for _ in range(6):
        block = challenge.detect(page)
        if forms.read_page(page).fields or (block and block.kind != 'unknown'):
            return
        _check_start_rate_limit(page,None)
        page.wait_for_timeout(500)
    if challenge.detect(page) is not None:
        return
    text = page.locator('body').inner_text().casefold()
    incomplete = 'apply for this job' in text and 'submit application' in text
    if 'page not found' not in text and not incomplete:
        return
    log('apply: desktop incomplete-page recovery: one cache-bypassing reload')
    connection = page.context.new_cdp_session(page)
    try:
        connection.send('Page.reload', {'ignoreCache': True})
    finally:
        connection.detach()
    for _ in range(20):
        page.wait_for_timeout(1000)
        policy = getattr(page.context, 'jobagent_policy', None)
        if policy:
            policy(page)
        block = challenge.detect(page)
        if forms.read_page(page).fields or (block and block.kind != 'unknown'):
            break


def _run(page: Page, job_dir: str | Path, company: str, ensure_signed_in=None, log=print, model=None,
        hitl=None, ask_s: float = 1800, model_name: str | None = None, at_review=None,
        already_open: bool = False, observe_s: float = 0, filling_strategy: str | None = None,
        _filling_metrics=None, documents_from: str | Path | None = None, registration_credentials=None, account_observer=None) -> dict:
    """Fill the application to its review screen. Never clicks Submit itself: `at_review(page, view, result)` (step 13's
    approval and submission) is called there, in the same browser session, when given."""
    job_dir = Path(job_dir)
    from jobagent.filling import select_strategy
    strategy=select_strategy(filling_strategy,resume_job=job_dir)
    docs_dir = Path(documents_from) if documents_from else job_dir     # borrowed documents: a form test, never a submittable application
    ctx = context(job_dir, company, docs_dir)
    url = ctx["_jd"].get("apply_url") or ctx["_jd"].get("source_url")
    model = model or llm.writer(8000, timeout=300, model=model_name)
    files = {k: str(docs_dir / f"{k}.pdf") for k in ("resume", "cover_letter") if (docs_dir / f"{k}.pdf").exists()}
    out_dir = job_dir / "application"
    out_dir.mkdir(exist_ok=True)
    if hasattr(model, 'callbacks'):
        audit = out_dir / 'planner-calls.jsonl'
        audit.write_text('')
        model.callbacks = list(model.callbacks or []) + [PlannerAudit(audit, getattr(model, 'model_name', 'configured writer'))]
        if _filling_metrics is not None:model.callbacks.append(_filling_metrics)
    if already_open:
        recover_desktop_form(page, log)
        challenge.guard(page)
        if gone := availability.check_page(page):
            raise gone
        # Listing pages can have utility controls (for example a language picker).
        # Use the same guarded navigation as Docker, even when those fields exist.
        _start(page, url, ensure_signed_in or (lambda u: None), log,
               fallback=ctx['_jd'].get('source_url'), hitl=hitl, already_open=True)
        if not forms.read_page(page).fields:
            challenge.wait_for_user(page, challenge.Challenge('unknown', challenge.safe_url(page.url),
                                    'Desktop application has not loaded'), hitl, log, timeout_s=900)
        if not forms.read_page(page).fields:
            raise challenge.Blocked('The desktop application form is not usable yet')
    record: list[dict] = []
    result = {"url": url, "started": datetime.now().isoformat(timespec="seconds"), "pages": [], "state": "failed"}
    if documents_from:
        result["borrowed_documents"] = str(docs_dir)
    result['planner'] = {'provider': 'Voyager', 'model': getattr(model, 'model_name', model_name or 'configured writer')}
    result['browser_mode'] = 'desktop' if already_open else 'docker'
    result['filling_strategy']=strategy
    ctx['_filling_strategy']=strategy
    result["address_lookup"] = None  # prepared before planning if an address field is actually encountered
    def checkpoint(current=None):
        """Save partial application records and the current address selection for recovery."""
        result['address_lookup'] = ctx.get('_application_address')
        (out_dir / "checkpoint.json").write_text(json.dumps({**result, "fields": record + (current or [])}, indent=2))
    checkpoint()
    if already_open:
        challenge.guard(page)
        view = forms.read_page(page)
    else:
        view = _start(page, url, ensure_signed_in or (lambda u: None), log, fallback=ctx["_jd"].get("source_url"), hitl=hitl)
    same = 0
    env = {"hitl": hitl, "company": company, "host": urlparse(url).netloc, "ask_s": ask_s,
           "checkpoint": checkpoint, 'out_dir': out_dir, 'registration_credentials': registration_credentials}
    known, errors, page_no, start = None, [], 0, 0
    auth_attempted = set()
    if _filling_metrics is not None:_filling_metrics.begin()
    from jobagent.config import get_settings
    for _ in range(get_settings().apply_max_pages + 3):
        challenge.guard(page)
        view = forms.read_page(page)
        if _resume_authentication(page, view, ensure_signed_in, log, auth_attempted,
                                  ctx["_jd"].get("source_url") or url):
            known, errors, same = None, [], 0
            checkpoint()
            continue
        from jobagent.tools import disclosures
        for _section in range(24):
            if not disclosures.expand(page, view, log):
                break
            view = forms.read_page(page)
        _require_application_page(view)
        if account_observer is not None:account_observer()
        if known is None:  # a new page (not a retry of a refused one)
            page_no += 1
            start = len(record)
            from jobagent.log import progress
            progress(log, "apply", "running", "Form page", page_no, detail=" / ".join(view.headings[:2])[:80])
        else:
            del record[start:]  # the retry records this page's fields again
        heads = " / ".join(view.headings[:3])
        log(f"apply: page {page_no}{' (again: ' + '; '.join(errors)[:120] + ')' if known else ''}: {heads[:100]} "
            f"({len(view.fields)} fields)")
        from jobagent.tools import notices            # dialogs that gate the form, whichever filler runs (Dayforce: cookie + privacy dialogs)
        if notices.resolve_blocking_dialogs(page, privacy_ok=_privacy_acknowledgement_allowed(ctx), log=log, sms_ok=_sms_consent_answer(ctx), sms_phone=_sms_phone(ctx)):
            view = forms.read_page(page)
        if registration_credentials is not None and _account_with_application(view) and registration_credentials(view):
            view = forms.read_page(page)
        from jobagent.filling import oracle_records
        if oracle_records.unverified_sections(view):
            from jobagent.filling import oracle_flow
            try:
                collections = oracle_flow.fill(page, ctx, files, env, log)
            except challenge.Blocked:
                raise
            except Exception as exc:
                collections = {'state': 'blocked', 'reason': 'Oracle collection filling failed: ' + type(exc).__name__}
            result.setdefault('oracle_collections', []).append(collections)
            view = forms.read_page(page)
            if collections and collections.get('state') != 'verified':
                result.update(state='blocked', blocked_by='page', resumable=True, reason=collections['reason'],
                              saved_record_sections=oracle_records.unverified_sections(view))
                log('apply: ' + result['reason'])
                checkpoint()
                break
        if saved := oracle_records.unverified_sections(view):
            # Stop BEFORE a filler counts editable rows or queues Add. Existing
            # saved cards are not represented by those counts, and the later
            # pre-Next gate alone would allow an unbound duplicate editor.
            result.update(state='blocked', blocked_by='page', resumable=True,
                          reason='; '.join(dict.fromkeys(s['reason'] for s in saved)), saved_record_sections=saved)
            result['pages'].append({'page': page_no, 'headings': view.headings[:4], 'errors': view.errors,
                                    'buttons': view.buttons, 'extraction': view.coverage.summary()})
            log('apply: ' + result['reason'])
            checkpoint()
            break
        starting_questions={(f.frame,f.kind,f.label,f.section) for f in view.fields}
        try:
            if strategy in ('experimental','adaptive'):
                from jobagent.filling.adapter import fill_page as planned_page
                view,done=planned_page(page,ctx,files,model,log,record,page_no,env,known,errors)
                if env.get('_experimental_blockers') and _candidate_types_passwords(page, view, env, log):
                    env['_experimental_blockers']=[];known, errors, same = None, [], 0
                    continue        # the candidate typed the password field(s) in the browser window: read the page again
                if env.get('_experimental_blockers') and not view.fields and _email_gate(page, env, log, ctx.get('_jd', {}).get('source_url') or url):
                    env['_experimental_blockers']=[];known, errors, same = None, [], 0
                    continue        # the portal's emailed link was opened: read the page it led to
                if env.get('_experimental_blockers'):
                    result.update(state='blocked',blocked_by='filling',reason='; '.join(env['_experimental_blockers']),resumable=True)
                    result['pages'].append({'page':page_no,'headings':view.headings[:4],'errors':view.errors,
                                            'buttons':view.buttons,'extraction':view.coverage.summary()})
                    checkpoint();break
            else:
                view, done = fill_page(page, ctx, files, model, log, record, page_no, env, known, errors)
        except PlannerFailed as exc:
            # the fields found are recorded (outcome unplanned); the form is not advanced, and no review is offered
            result.update(state="blocked", blocked_by="planner", reason=f"the answer planner failed on page {page_no}: {exc}",
                          resumable=True)
            log(f"apply: blocked: {result['reason']}")
            view = forms.read_page(page)
            checkpoint()
            break
        checkpoint()
        verified_questions={(e.get('frame',0),e['kind'],e['label'],e.get('section',''))
                            for e in done.values() if e.get('verified')}
        late_required=[f for f in view.fields if f.required
                       and (f.frame,f.kind,f.label,f.section) not in starting_questions
                       and (f.frame,f.kind,f.label,f.section) not in verified_questions]
        if late_required:
            # A render can arrive between the filler declaring completion and
            # the adapter's final inventory. Plan those controls on this same
            # logical page before sending an avoidable invalid Next request.
            known,errors,same=done,[],0
            log(f"apply: {len(late_required)} new required follow-up(s); filling before Next")
            continue
        before = wizard.state_of(page, view)          # F16: address, step marker, field schema - not just headings
        shot = out_dir / f"page-{page_no}.png"
        screenshot(page, str(shot))
        result["pages"].append({"page": page_no, "headings": view.headings[:4], "screenshot": shot.name,
                                "errors": view.errors, "buttons": view.buttons,
                                "extraction": view.coverage.summary()})           # F17: what the reader could and could not see
        if portal_step := wizard.icims_step(page):
            result['portal_stage'] = portal_step
            result['pages'][-1]['portal_stage'] = portal_step
        from jobagent.filling import oracle_records, privacy
        if invalid := forms.native_blockers(view) + privacy.declined_blockers(view, record):
            result.update(state='blocked', blocked_by='page', resumable=True, reason=invalid[0])
            log('apply: ' + result['reason'])
            break
        if saved := oracle_records.unverified_sections(view):      # records nothing here can verify: no Next, no review
            result.update(state='blocked', blocked_by='page', resumable=True,
                          reason='; '.join(dict.fromkeys(s['reason'] for s in saved)), saved_record_sections=saved)
            log('apply: ' + result['reason'])
            break
        env['_advance_at'] = datetime.now(timezone.utc)      # an emailed link must be newer than this click
        if forms.advance(page, view) is None:
            if _email_gate(page, env, log, ctx.get('_jd', {}).get('source_url') or url):
                known, errors, same = None, [], 0
                continue
            if challenge.guard(page):        # a verification widget is why no button works (UKG's sign-up Turnstile): the candidate's to pass
                known, errors, same = None, [], 0
                continue
            human = forms.human_check(page)
            if human:
                result["human_check"] = human  # the candidate ticks it in noVNC; then Submit shows
            held = wizard.icims_declined_outcome(page, view)
            if held and held[0] == 'blocked':
                result.update(state='blocked', blocked_by='page', resumable=True, reason=held[1])
                log('apply: ' + result['reason'])
            elif held or any(forms.SUBMIT.search(b) for b in view.buttons) or human or forms.has_submit_input(page):
                result["state"] = "review"  # only Submit is left: the review screen; the user submits (step 13)
                log("apply: reached the review screen (Submit not clicked)")
            else:
                result["state"] = "stuck"
                log(f"apply: no Next or Submit button; buttons: {view.buttons[:15]}")
            break
        verdict, view, _after, why = wizard.wait_for_progress(page, before)       # the next page loads in steps
        if verdict == "same" and _email_gate(page, env, log, ctx.get('_jd', {}).get('source_url') or url):
            known, errors, same = None, [], 0       # the page did not move because it is waiting for a link sent by email
            continue
        if verdict == "same":
            # the site refused Next on this page (its error banner may be out of view: the page just didn't move)
            # A server can reveal the next required follow-up only after Next.
            # Keep it on this logical page, replacing its earlier records, but
            # count a refusal only when the retained question schema is stable.
            changing = bool(before.fields & _after.fields) and before.fields != _after.fields
            same = 0 if changing else same + 1
            if same >= 2:
                result["state"] = "blocked"
                result["blocked_by"] = "page"
                result["reason"] = f"the page keeps refusing Next: {view.errors[:5]}"
                log(f"apply: the page keeps refusing Next: {view.errors[:5]}")
                break
            known, errors = done, view.errors or ["the page did not move on after Next / Save and Continue"]
        else:
            log(f"apply: moved on ({why})")
            known, errors, same = None, [], 0
    if _filling_metrics is not None:_filling_metrics.finish()
    if observe_s:
        deadline = time.monotonic() + observe_s
        while time.monotonic() < deadline:
            challenge.guard(page)
            page.wait_for_timeout(2000)
        result['observed_seconds'] = observe_s
    result["fields"] = record
    if _filling_metrics is not None:
        _filling_metrics.finish();result['filling_metrics']=_filling_metrics.snapshot()
    if strategy in ('experimental','adaptive'):
        result['experimental_pages']=ctx.get('_experimental_pages',[])
        filler=ctx.get('_experimental_filler')
        result['experimental_questions']=filler.questions if filler else 0
        result['experimental_question_batches']=filler.batches if filler else 0
        _require_deferred_documents(result, filler, record, files, log)
    # "verified" means read back as the answer we put there (or a value the page already had); an optional field nobody
    # answered is not "verified", it is counted under its own outcome
    result["verified"] = sum(1 for e in record if e.get("outcome", "verified" if e.get("verified") else "") == "verified")
    result["outcomes"] = {k: sum(1 for e in record if e.get("outcome") == k) for k in sorted({e.get("outcome") for e in record} - {None})}
    result["flags"] = [e for e in record if e["flag"] or e["error"] or not e.get("verified")]
    # reaching the review screen is not being ready to send: required fields, uploads and page errors decide that
    blockers = blockers_of(record) + coverage_blockers(result["pages"])
    if result['state'] == 'review':
        # A rerender or observation interval can change an optional disclosure
        # after the filler's readback, before the approval payload is frozen.
        from jobagent.filling import oracle_records, privacy
        view = forms.read_page(page)
        blockers += privacy.declined_blockers(view, record) + oracle_records.blockers(view)
    from jobagent.tools import eligibility
    eligibility_verdict=eligibility.assess_job(job_dir)
    eligibility_blockers=eligibility.review_blockers(job_dir,eligibility_verdict)
    result['eligibility']={'level':eligibility_verdict.level,'reasons':eligibility_verdict.reasons,'mode':eligibility.mode(),
                           'override_applied':eligibility.mode()=='stop' and eligibility_verdict.level!='ok' and not eligibility_blockers}
    blockers += eligibility_blockers
    result["extraction_complete"] = all(p.get("extraction", {}).get("complete", True) for p in result["pages"])
    if result["state"] == "blocked":
        blockers.insert(0, result.get("reason", "the run is blocked"))
    if result["state"] == "review" and view.errors:
        blockers.append("the page shows errors: " + "; ".join(view.errors[:3])[:200])
    if result.get("borrowed_documents"):
        blockers.append(f"test run with the resume and cover letter of {result['borrowed_documents']}: not this posting's documents, never submittable")
    result["blockers"] = blockers
    result["ready_to_submit"] = result["state"] == "review" and not blockers
    (out_dir / "application.json").write_text(json.dumps(result, indent=2))
    (out_dir / "application.md").write_text(report(result, ctx["_jd"]))
    if at_review is not None and result["state"] == "review":
        result["submission"] = at_review(page, view, result)
        (out_dir / "application.json").write_text(json.dumps(result, indent=2))
    return result


def _require_deferred_documents(result: dict, filler, record: list, files: dict, log=print) -> None:
    """A document whose optional profile importer was skipped must be attached and byte-verified in its own slot before anything is
    offered as a review. Only a final review is judged: earlier steps may still lead to that slot."""
    from jobagent.filling import profile_imports
    if not getattr(filler, 'deferred_document_roles', None):
        return
    result['deferred_document_roles'] = filler.deferred_document_roles
    if result['state'] != 'review':
        return
    if missing := profile_imports.missing_deferred(filler, record, files):
        result.update(state='blocked', blocked_by='documents', reason='; '.join(missing), resumable=True)
        log('apply: ' + result['reason'])


def report(result: dict, jd: dict) -> str:
    lines = [f"# Application: {jd.get('company', '')} - {jd.get('title', '')}", "",
             f"- URL: {result['url']}", f"- State: **{result['state']}** (never submitted)"]
    if result["state"] == "blocked":
        lines.append(f"- **Blocked** ({result.get('blocked_by', '')}): {result.get('reason', '')}")
    if result.get("borrowed_documents"):
        lines.append(f"- **TEST RUN**: the resume and cover letter come from `{result['borrowed_documents']}`; this is not an application and cannot be submitted")
    eligibility_info=result.get('eligibility') or {}
    if eligibility_info.get('level','ok')!='ok':
        lines += ['', '## Eligibility', '',
                  f"- Result: **{eligibility_info['level']}**" +
                  (' (explicit override for this posting)' if eligibility_info.get('override_applied') else '') +
                  (' (warning only: it does not stop or block anything; set eligibility_mode: stop in config/queue.yaml to enforce it)' if eligibility_info.get('mode', 'stop') == 'warn' else '')]
        lines += [f"- {x['requirement']}: {x['why']} — {x['quote']}" for x in eligibility_info.get('reasons',[])]
    lines.append("- Ready to submit: **yes**" if result.get("ready_to_submit") else "- Ready to submit: **NOT ready**")
    lines += [f"  - {b}" for b in result.get("blockers", [])]
    others = ", ".join(f"{n} {k}" for k, n in result.get("outcomes", {}).items() if k != "verified")
    lines += [f"- Fields: {len(result['fields'])}, read back and verified: {result['verified']}" + (f" ({others})" if others else ""),
              f"- Flags for review: {len(result['flags'])}", "", "| Page | Field | Answer (as the page shows it) | Source | Outcome | OK | Flag |",
              "|---|---|---|---|---|---|---|"]
    for e in result["fields"]:
        cell = lambda s: str(s).replace("|", "/").replace("\n", " ")[:120]
        lines.append(f"| {e['page']} | {cell(e['label'][:80])} | {cell(e.get('readback', ''))} | {e['source']} | "
                     f"{e.get('outcome', '')} | {'yes' if e.get('verified') else '**no**'} | {cell(e['flag'] or e['error'])} |")
    return "\n".join(lines) + "\n"
