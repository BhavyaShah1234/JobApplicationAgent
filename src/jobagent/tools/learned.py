"""What the candidate taught the agent on the spot: `data/learned.yaml`, kept apart from `applicant.yaml` (which only
the candidate edits). The planner never sees this file as a whole: when a form asks something applicant.yaml doesn't
answer, the few entries closest to that question are looked up (`relevant`) and only those are shown.

Entries: {question, seen, answer, instructions, company, ...}. A rule (`instructions`, `company: any`) says how to
answer questions like this one; a plain answer belongs to the company it was given for. Writes are locked, backed up
first (state/backups/learned-*.yaml, last 20 kept) and checked to still parse.
"""

import fcntl
import hashlib
import json
import math
import re
import shutil
import os
import tempfile
from contextlib import contextmanager
from pathlib import Path

import yaml
from rapidfuzz import fuzz

from jobagent.clock import now
from jobagent.config import get_settings

HEAD = """# What you taught the agent while it filled forms (`jobagent hitl`). The agent appends here; applicant.yaml is
# never written by code. It looks here only for questions applicant.yaml doesn't answer, and then only at the few
# entries closest to that question.
# Reply "rule: <how to answer questions like this>" to save an instruction for every company (company: any);
# a plain reply is saved as that company's answer. Edit or delete entries freely (`jobagent learned` lists them).
# A literal confirmation of the posting's qualifications is application-specific, never reusable across roles.
"""


def path(data_root: Path | None = None) -> Path:
    """Locate private or explicitly selected canonical learned answers."""
    return (Path(data_root) if data_root is not None else get_settings().data_dir) / "learned.yaml"


def _backups(state_root: Path | None = None) -> Path:
    return (Path(state_root) if state_root is not None else get_settings().state_dir) / "backups"


def load(data_root: Path | None = None) -> list[dict]:
    p = path(data_root) if data_root is not None else path()
    data = yaml.safe_load(p.read_text()) if p.exists() else None
    return [e for e in (data or []) if isinstance(e, dict) and e.get("question")]


@contextmanager
def _locked(data_root: Path | None = None):
    lock = (path(data_root) if data_root is not None else path()).with_suffix(".lock")
    with open(lock, "w") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(fh, fcntl.LOCK_UN)


def _write(entries: list[dict], *, data_root: Path | None = None, state_root: Path | None = None) -> None:
    """Back up, write, and check the result still parses (else put the backup back)."""
    p = path(data_root) if data_root is not None else path()
    backups = _backups(state_root) if state_root is not None else _backups()
    backup = None
    if p.exists():
        backups.mkdir(parents=True, exist_ok=True)
        backup = backups / f"learned-{now():%Y%m%d-%H%M%S-%f}.yaml"
        shutil.copy2(p, backup)
        for old in sorted(backups.glob("learned-*.yaml"))[:-20]:
            old.unlink(missing_ok=True)
    content = HEAD + "\n" + yaml.safe_dump(entries, sort_keys=False, allow_unicode=True, width=120)
    if data_root is not None:
        # Coordinator promotion must survive a crash without tearing shared YAML.
        yaml.safe_load(content)
        descriptor, temporary = tempfile.mkstemp(dir=p.parent, prefix='.learned-')
        try:
            with os.fdopen(descriptor, 'w') as stream:
                stream.write(content)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, p)
            directory = os.open(p.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
        finally:
            Path(temporary).unlink(missing_ok=True)
    else:
        p.write_text(content)
    try:
        yaml.safe_load(p.read_text())
    except yaml.YAMLError:
        if backup:
            shutil.copy2(backup, p)
        raise


def application_only(question: str) -> bool:
    """A yes/no attestation about unstated requirements depends on the current JD."""
    return bool(re.search(r'(?i)\b(?:meet|meets|satisfy|satisfies|fulfill|fulfil)\b', question) and
                re.search(r'(?i)\b(?:qualifications?|requirements?|criteria)\b', question))


def reusable(entry: dict, question: str = '') -> bool:
    """Explicit instructions can evaluate each JD; an old aggregate literal cannot."""
    return bool(entry.get('instructions')) or not any(application_only(q) or _clean(q) in {'type','number'} for q in
        [question, entry['question'], *(entry.get('seen') or [])])


def apply_event(entries: list[dict], arguments: dict, *, learned_on: str | None = None) -> tuple[list[dict], dict]:
    """Apply the same candidate-answer semantics privately or during promotion.

    The date is captured once by the original write so replay does not invent a
    new learning date. Application-only attestations never enter persistent data.
    """
    question, options, answer, company, portal = (arguments[key] for key in
        ('question', 'options', 'answer', 'company', 'portal'))
    rule, policy_context = arguments.get('rule', ''), arguments.get('policy_context', '')
    day = learned_on or now().strftime('%Y-%m-%d')
    if rule:
        item = {"question": question, "seen": [question], "answer": "", "instructions": rule, "company": "any",
                "learned_from": f"{company} ({portal}), {day}"}
    else:
        item = {"question": question, "seen": [question], "answer": answer, "options": options[:30] or None,
                "company": company, "portal": portal, "date": day}
        if policy_context:
            item['policy_context'] = policy_context
        if application_only(question) or _clean(question) in {'type', 'number'}:
            return list(entries), {**item, 'scope': 'current_application', 'stored': False}
    return [e for e in entries if not (e['question'] == question and e.get('company') == item['company'])] + [item], item


def add(question: str, options: list[str], answer: str, company: str, portal: str, rule: str = "", *, policy_context: str = "") -> dict:
    """Keep a candidate reply; managed writes also emit a receipt-bound delta."""
    arguments = dict(question=question, options=options, answer=answer, company=company,
                     portal=portal, rule=rule, policy_context=policy_context)
    from jobagent.execution.learning import authentication_material
    if authentication_material(arguments):
        # Authentication can continue with the caller's answer, but neither
        # private learning YAML nor receipt events may retain the credential.
        return {'question': question, 'scope': 'authentication', 'stored': False}
    day = now().strftime('%Y-%m-%d')
    _, item = apply_event([], arguments, learned_on=day)
    if item.get('stored') is False:
        return item
    with _locked():
        entries, item = apply_event(load(), arguments, learned_on=day)
        _write(entries)
    from jobagent.execution.context import current
    scope = current()
    if scope is not None:
        from jobagent.execution.learning import record_event
        record_event(scope, arguments, learned_on=day)
    return item


# --- retrieval -------------------------------------------------------------------------------------------------

def _clean(label: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[*✱]", "", label)).strip(" :?").lower()


def _vectors(texts: list[str]) -> list[list[float]] | None:
    """Embeddings of the texts, cached in state/learned_vectors.json (by the embedding model and text)."""
    from jobagent import llm
    s = get_settings()
    cache_p = s.state_dir / "learned_vectors.json"
    try:
        cache = json.loads(cache_p.read_text()) if cache_p.exists() else {}
    except json.JSONDecodeError:
        cache = {}
    key = lambda t: hashlib.sha1(f"{s.model_embed}|{t}".encode()).hexdigest()  # noqa: E731
    missing = [t for t in dict.fromkeys(texts) if key(t) not in cache]
    if missing:
        emb = llm.embeddings()
        try:
            vecs = emb.embed_documents(missing)
        except Exception:
            return None
        if emb.used_fallback:  # another model's vectors: use them this once, don't mix them into the cache
            got = dict(zip(missing, vecs))
            return [got.get(t) or cache.get(key(t)) for t in texts]
        cache.update({key(t): v for t, v in zip(missing, vecs)})
        cache_p.write_text(json.dumps(cache))
    return [cache[key(t)] for t in texts]


def _cos(a: list[float], b: list[float]) -> float:
    na, nb = math.sqrt(sum(x * x for x in a)), math.sqrt(sum(x * x for x in b))
    return sum(x * y for x, y in zip(a, b)) / (na * nb) if na and nb else 0.0


def relevant(label: str, company: str, k: int = 3, entries: list[dict] | None = None, vector_bank: dict | None = None) -> list[dict]:
    """The learned entries closest to a form question: wording match and meaning (embeddings), at most k, only those
    reasonably close. A plain answer from another company is kept only when it is a near-exact wording match (the
    planner is told it was given elsewhere)."""
    entries = [e for e in (load() if entries is None else entries) if reusable(e, label)]
    if not entries:
        return []
    q = _clean(label)
    texts = [[_clean(t) for t in [e["question"], *(e.get("seen") or [])]] for e in entries]
    flat = [t for ts in texts for t in ts]
    vecs = ([vector_bank.get(t) for t in [q,*flat]] if vector_bank and all(t in vector_bank for t in [q,*flat]) else None) if vector_bank is not None else _vectors([q,*flat])
    qv, lookup = (vecs[0], dict(zip(flat, vecs[1:]))) if vecs else (None, {})
    scored = []
    for e, ts in zip(entries, texts):
        # the same words in another order, or the learned wording inside a longer label ("... (Select both if appropriate)")
        word = max(max(fuzz.token_sort_ratio(q, t),
                       fuzz.partial_ratio(q, t) if len(t.split()) >= 4 and len(q) > len(t) else 0) for t in ts) / 100
        meaning = max(_cos(qv, lookup[t]) for t in ts) if qv is not None else 0.0
        score = max(word, meaning)
        if e.get("company") not in ("any", company.lower()) and not e.get("instructions") and word < 0.9:
            continue  # another company's literal answer to a different-sounding question
        if score >= 0.75:
            scored.append((score, e))
    return [e for _, e in sorted(scored, key=lambda x: -x[0])[:k]]
