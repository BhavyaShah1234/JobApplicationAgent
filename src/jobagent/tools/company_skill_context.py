"""Advisory employer/role demand from accepted public JDs, never candidate ownership.

A refreshed posting replaces its current contribution while observations remain
append-only. Reads aggregate unique canonical posting IDs. No graph ranking,
ownership file, embedding, model or application answer is changed here.
"""

from contextlib import contextmanager
from datetime import UTC, datetime
import hashlib
import json
import math
import os
from pathlib import Path
import re
import sqlite3
from urllib.parse import urlsplit
from uuid import uuid4

from jobagent.state import JobDescription

MARKER = 'jd.accepted.json'
MAX_BYTES = 1024 * 1024
_TABLE = 'company_skill_observations'
_INDEX = 'company_skill_observation_identity'
_DERIVED = {'locations_resolved', 'locations_resolver_version'}


class ContextError(ValueError):
    """Accepted source or employer provenance cannot be verified."""


def _json(value):
    """Encode deterministic source metadata without executable interpretation."""
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False, allow_nan=False).encode()


def _sha(raw):
    """Fingerprint exact public-source or metadata bytes."""
    return hashlib.sha256(raw).hexdigest()


def _decode(raw):
    """Read bounded strict source JSON with unique keys."""
    if not isinstance(raw, bytes) or not raw or len(raw) > MAX_BYTES:
        raise ContextError('Company context source exceeds its byte bounds')
    def unique(pairs):
        """Reject duplicate field names rather than choosing a shadowed value."""
        result = {}
        for key, value in pairs:
            if key in result:
                raise ContextError('Duplicate company context source field')
            result[key] = value
        return result
    try:
        value = json.loads(raw, object_pairs_hook=unique,
                           parse_constant=lambda _: (_ for _ in ()).throw(ValueError('nonfinite')))
    except (ValueError, UnicodeError, RecursionError) as exc:
        raise ContextError('Company context source JSON is invalid') from exc
    if not isinstance(value, dict):
        raise ContextError('Company context source must be an object')
    return value


def _timestamp(value, label):
    """Normalize an explicit timezone-aware observation/acceptance time."""
    try:
        if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value):
            parsed = datetime.fromtimestamp(value, UTC)
        elif isinstance(value, str):
            parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        else:
            raise ValueError('invalid time')
        if parsed.tzinfo is None:
            raise ValueError('missing timezone')
        return parsed.astimezone(UTC).isoformat(timespec='microseconds').replace('+00:00', 'Z')
    except (ValueError, TypeError, OverflowError, OSError) as exc:
        raise ContextError(label + ' must be an explicit timezone-aware time') from exc


def _url(value):
    """Require a public web locator without URL credentials."""
    try:
        parsed = urlsplit(value)
        if (not isinstance(value, str) or len(value) > 8192 or parsed.scheme not in {'http', 'https'}
                or not parsed.hostname or parsed.username is not None or parsed.password is not None):
            raise ValueError('invalid source URL')
    except (ValueError, TypeError) as exc:
        raise ContextError('Accepted JD needs a credential-free HTTP(S) source URL') from exc
    return value


def _jd(raw):
    """Validate declared JD fields, allowing only the existing location enrichment."""
    data = _decode(raw)
    if set(data) - set(JobDescription.model_fields) - _DERIVED:
        raise ContextError('Accepted JD has unrecognized enrichment fields')
    try:
        jd = JobDescription.model_validate(data)
    except ValueError as exc:
        raise ContextError('Accepted JD does not match the posting schema') from exc
    if jd.missing_core():
        raise ContextError('Incomplete JDs do not contribute company context')
    _url(jd.source_url)
    if jd.apply_url:
        _url(jd.apply_url)
    data = jd.model_dump(mode='json')
    if any(len(data.get(field) or []) > 500 for field in
           ('technical_skills', 'responsibilities', 'basic_qualifications', 'preferred_qualifications')):
        raise ContextError('Accepted JD has too many context items')
    return data


def accepted_observation(jd_raw, source_raw, text_raw, marker_raw) -> dict:
    """Verify a complete extraction marker against receipt-bound source bytes.

    Args:
        jd_raw: Current structured JD bytes, possibly with location enrichment.
        source_raw: Same-capture jd.source.json bytes.
        text_raw: Exact captured posting text bytes.
        marker_raw: Marker staged only after the existing extraction checks pass.

    Returns:
        Validated JD, semantic/raw hashes, source URL and observation time.

    Raises:
        ContextError: A source changed, extraction was incomplete, or metadata is invalid.
    """
    jd, source, marker = _jd(jd_raw), _decode(source_raw), _decode(marker_raw)
    names = {'version', 'kind', 'complete', 'source_url', 'observed_at', 'jd_schema_sha256',
             'extraction_jd_sha256', 'provenance_sha256', 'text_sha256'}
    if (set(marker) != names or type(marker.get('version')) is not int or marker['version'] != 1
            or marker.get('kind') != 'accepted-jd-extraction' or marker.get('complete') is not True):
        raise ContextError('The JD has no complete extraction acceptance marker')
    if (not isinstance(text_raw, bytes) or not text_raw.strip() or len(text_raw) > MAX_BYTES
            or _sha(text_raw) != marker['text_sha256'] or source.get('jd_txt_sha256') != marker['text_sha256']
            or _sha(source_raw) != marker['provenance_sha256']
            or _sha(_json(jd)) != marker['jd_schema_sha256']
            or source.get('source_url') != jd['source_url'] or marker['source_url'] != jd['source_url']):
        raise ContextError('Accepted JD/source/text provenance changed')
    if not isinstance(marker['extraction_jd_sha256'], str) or not re.fullmatch('[0-9a-f]{64}', marker['extraction_jd_sha256']):
        raise ContextError('Original extracted JD fingerprint is invalid')
    observed = _timestamp(source.get('captured_at'), 'Observation time')
    if observed != _timestamp(marker.get('observed_at'), 'Marker observation time'):
        raise ContextError('Acceptance marker observation time differs from its source capture')
    return {'jd': jd, 'semantic_sha256': marker['jd_schema_sha256'], 'jd_sha256': _sha(jd_raw),
            'source_url': jd['source_url'], 'observed_at': observed}


def _local_sources(directory, names):
    """Read bounded regular source files through non-symlink path components."""
    from jobagent.execution import artifacts as A
    try:
        root = A._root(directory)
        result = {}
        for name in names:
            with A._open(root, name) as (stream, info):
                if info.st_size > MAX_BYTES:
                    raise ContextError('Accepted source exceeds its byte bounds')
                result[name] = stream.read(MAX_BYTES + 1)
            if len(result[name]) > MAX_BYTES:
                raise ContextError('Accepted source exceeds its byte bounds')
        return result
    except A.ArtifactError as exc:
        raise ContextError(str(exc)) from exc


def stage_accepted(directory: Path) -> dict:
    """Stage same-capture provenance after the caller's existing checks succeed.

    Args:
        directory: The newly saved posting folder. This writes no canonical ledger.

    Returns:
        A marker binding the full declared JD schema and exact original sources.

    Raises:
        ContextError: Saved source files cannot establish a complete, current extraction.
    """
    directory = Path(directory)
    raw = _local_sources(directory, ('jd.json', 'jd.source.json', 'jd.txt'))
    jd, source = _jd(raw['jd.json']), _decode(raw['jd.source.json'])
    marker = {'version': 1, 'kind': 'accepted-jd-extraction', 'complete': True, 'source_url': jd['source_url'],
              'observed_at': _timestamp(source.get('captured_at'), 'Observation time'),
              'jd_schema_sha256': _sha(_json(jd)), 'extraction_jd_sha256': _sha(raw['jd.json']),
              'provenance_sha256': _sha(raw['jd.source.json']), 'text_sha256': _sha(raw['jd.txt'])}
    accepted_observation(raw['jd.json'], raw['jd.source.json'], raw['jd.txt'], _json(marker))
    target = directory / MARKER
    temporary = directory / ('.' + MARKER + '.' + uuid4().hex)
    try:
        with os.fdopen(os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600), 'wb') as stream:
            stream.write(_json(marker))
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, target)
        descriptor = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
    finally:
        temporary.unlink(missing_ok=True)
    return marker


@contextmanager
def _atomic(conn):
    """Own one writer transaction or a caller-neutral nested savepoint."""
    own, name = not conn.in_transaction, 'company_skills_' + uuid4().hex
    conn.execute('BEGIN IMMEDIATE' if own else 'SAVEPOINT ' + name)
    try:
        yield
    except BaseException:
        if own:
            conn.rollback()
        else:
            conn.execute('ROLLBACK TO ' + name)
            conn.execute('RELEASE ' + name)
        raise
    else:
        conn.commit() if own else conn.execute('RELEASE ' + name)


def ensure_schema(conn: sqlite3.Connection) -> None:
    """Initialize advisory storage explicitly, never through a worker connection.

    Args:
        conn: Canonical Single/coordinator connection with jobs and companies initialized.

    Raises:
        ContextError: A managed worker attempted canonical schema creation.
    """
    from jobagent.execution.context import current
    if current() is not None:
        raise ContextError('Managed workers cannot initialize canonical company context')
    present = {row[0] for row in conn.execute('SELECT name FROM sqlite_master')}
    if {_TABLE, _INDEX} <= present:
        return
    if not {'jobs', 'companies'} <= present:
        raise ContextError('Company context requires canonical posting and employer identities')
    with _atomic(conn):
        conn.execute(f'''CREATE TABLE IF NOT EXISTS {_TABLE}(
            id INTEGER PRIMARY KEY AUTOINCREMENT, observation_key TEXT NOT NULL UNIQUE,
            job_id INTEGER NOT NULL REFERENCES jobs(id) ON DELETE RESTRICT,
            company_id INTEGER NOT NULL REFERENCES companies(id) ON DELETE RESTRICT,
            semantic_sha256 TEXT NOT NULL, jd_sha256 TEXT NOT NULL, source_url TEXT NOT NULL,
            observed_at TEXT NOT NULL, accepted_at TEXT NOT NULL, role_id TEXT,
            role_source TEXT NOT NULL, skills_json TEXT NOT NULL, source_kind TEXT NOT NULL,
            source_ref TEXT NOT NULL, source_sha256 TEXT NOT NULL)''')
        conn.execute(f'CREATE INDEX IF NOT EXISTS {_INDEX} ON {_TABLE}(job_id,observed_at,id)')


def _qualification_kind(field, text, skill):
    """Keep mixed optional/preferred clauses out of unambiguous required support."""
    if field == 'responsibilities':
        return 'duty'
    from jobagent.tools import skillgraph as SG
    clauses = [part for part in re.split(r';|\n|(?<=[.!?])\s+', text) if SG.named_in(part, {'skill': skill})]
    if len(clauses) != 1:
        return 'unspecified'
    clause = clauses[0].strip()
    preferred = re.search(r'(?i)\b(?:preferred|desirable|nice[ -]to[ -]have|a plus|bonus)\b', clause)
    required = re.search(r'(?i)\b(?:required|must|minimum|mandatory)\b', clause)
    if (re.search(r'(?i)\b(?:or|optional|not required|not necessary|not preferred)\b', clause)
            or (preferred and required)):
        return 'unspecified'
    if field == 'preferred_qualifications':
        return 'unspecified' if required else 'preferred'
    if preferred:
        whole = re.fullmatch(r'(?i)(?:(?:experience|knowledge|familiarity|proficiency) (?:with|of|in) )?'
                             + re.escape(skill) + r'(?: experience)?\s+(?:is |would be )?'
                             r'(?:preferred|desirable|a plus|nice[ -]to[ -]have)[.!]?', clause)
        return 'preferred' if re.match(r'(?i)^(?:preferred|desirable|nice[ -]to[ -]have|bonus)\b', clause) or whole else 'unspecified'
    return 'required'


def _quote(text, term):
    """Keep the actual named mention inside a bounded, exact source excerpt."""
    hit = re.search(r'(?<![A-Za-z0-9+#])' + re.escape(term) + r'(?![A-Za-z0-9+#])', text,
                    0 if len(term) <= 3 else re.IGNORECASE)
    start = max(0, hit.start() - 150) if hit else 0
    return text[start:start + max(400, len(term))]


def _evidence(jd):
    """Attribute structured named technologies conservatively to exact JD clauses."""
    from jobagent.tools import skillgraph as SG
    result = []
    fields = ('basic_qualifications', 'preferred_qualifications', 'responsibilities')
    for skill in SG._posting_skills(jd)[:256]:
        grouped = {}
        for field in fields:
            for index, text in enumerate(jd.get(field) or []):
                if SG.named_in(text, {'skill': skill}):
                    kind = _qualification_kind(field, text, skill)
                    bucket = grouped.setdefault(kind, [])
                    if len(bucket) < 4:
                        bucket.append({'field': field, 'index': index, 'kind': kind,
                                       'quote': _quote(text, skill)})
        sources = [values[0] for values in grouped.values()]
        sources += [value for values in grouped.values() for value in values[1:]][:12 - len(sources)]
        for index, text in enumerate(jd.get('technical_skills') or []):
            original = next((part for part in SG.clean_skills([text], SG.posting_places(jd))
                             if SG.norm(SG._posting_skill_name(part, jd)) == SG.norm(skill)), None)
            if original is not None and len(sources) < 13:
                sources.append({'field': 'technical_skills', 'index': index, 'kind': 'unspecified', 'quote': _quote(text, original)})
                break
        result.append({'skill': skill, 'key': SG.norm(skill), 'kinds': sorted(grouped or {'unspecified'}), 'evidence': sources})
    return result


def _assigned(conn, job_id, jd):
    """Check canonical opening and verified employer aliases without creating identities."""
    from jobagent import db
    from jobagent.tools import company_queue
    job = conn.execute('SELECT * FROM jobs WHERE id=?', (job_id,)).fetchone()
    if job is None:
        raise ContextError('Accepted JD has no canonical posting')
    job = dict(job)
    owner = company_queue.resolve_company(conn, jd['company'])
    if owner is None or job['company_id'] != owner['id']:
        raise ContextError('Accepted JD differs from its assigned canonical employer')
    found = False
    for url in dict.fromkeys([jd['source_url'], jd.get('apply_url')]):
        if not url:
            continue
        linked = db.job_for_urls(conn, url)
        if linked is not None and linked['id'] != job_id:
            raise ContextError('Accepted JD URL belongs to another posting')
        found |= linked is not None
    if not found:
        raise ContextError('Accepted JD URL does not identify its assigned posting')
    return job, owner['id']


def record_accepted(conn, *, job_id, jd_raw, source_raw, text_raw, marker_raw, source_kind,
                    source_ref, source_sha256, accepted_at, roles=None, guard=None) -> dict:
    """Record one accepted observation without inferring candidate skill ownership.

    Args:
        conn: Explicitly initialized canonical writer connection.
        job_id: Stable assigned posting ID; imports and aliases share this identity.
        jd_raw: Current accepted JD bytes.
        source_raw: Same-capture provenance bytes.
        text_raw: Exact public posting text bytes.
        marker_raw: Complete extraction acceptance marker bytes.
        source_kind: single or managed, supplied by trusted execution hooks.
        source_ref: Accepted marker/manifest path for an auditable source link.
        source_sha256: Exact marker/manifest fingerprint.
        accepted_at: Explicit acceptance time, distinct from observation time.
        roles: Frozen target-role configuration for deterministic fallback classification.
        guard: Optional coordinator ownership recheck inside the writer transaction.

    Returns:
        Inserted/idempotent outcome and stable observation identity.

    Raises:
        ContextError: Source, identity or acceptance cannot be verified.
    """
    from jobagent.execution.context import current
    if current() is not None:
        raise ContextError('Managed workers cannot publish canonical company context')
    if type(job_id) is not int or job_id < 1 or source_kind not in {'single', 'managed'}:
        raise ContextError('Invalid accepted observation identity')
    if (not isinstance(source_ref, str) or not source_ref or len(source_ref) > 16384
            or not isinstance(source_sha256, str) or not re.fullmatch('[0-9a-f]{64}', source_sha256)):
        raise ContextError('Invalid accepted observation source reference')
    accepted = accepted_observation(jd_raw, source_raw, text_raw, marker_raw)
    stamp = _timestamp(accepted_at, 'Acceptance time')
    if stamp < accepted['observed_at']:
        raise ContextError('Acceptance cannot precede the source observation')
    skills = _evidence(accepted['jd'])
    if (roles is not None and (not isinstance(roles, dict) or not isinstance(roles.get('roles', []), list)
            or any(not isinstance(role, dict) or not isinstance(role.get('id'), str)
                   for role in roles.get('roles', [])))):
        raise ContextError('Role context must contain explicit role identities')
    key = _sha(_json([job_id, accepted['semantic_sha256'], accepted['observed_at']]))
    with _atomic(conn):
        if guard is not None:
            guard()
        job, cid = _assigned(conn, job_id, accepted['jd'])
        rid, role_source = job.get('role_id') or None, 'recorded'
        if not rid:
            from jobagent.tools.matching import regex_stage
            _, matches = regex_stage(accepted['jd']['title'], roles or {'roles': []})
            rid = matches[0]['id'] if len(matches) == 1 else None
            role_source = 'regex' if rid else 'unclassified'
        old = conn.execute(f'SELECT id FROM {_TABLE} WHERE observation_key=?', (key,)).fetchone()
        if old is not None:
            return {'recorded': False, 'idempotent': True, 'observation_id': old['id'], 'job_id': job_id}
        inserted = conn.execute(f'''INSERT INTO {_TABLE}(observation_key,job_id,company_id,semantic_sha256,jd_sha256,
            source_url,observed_at,accepted_at,role_id,role_source,skills_json,source_kind,source_ref,source_sha256)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)''', (key, job_id, cid, accepted['semantic_sha256'], accepted['jd_sha256'],
            accepted['source_url'], accepted['observed_at'], stamp, rid, role_source, _json(skills).decode(),
            source_kind, source_ref, source_sha256))
        return {'recorded': True, 'idempotent': False, 'observation_id': inserted.lastrowid, 'job_id': job_id}


def record_single(directory: Path, settings=None) -> dict:
    """Publish only the fresh validated Single extraction supplied by its hook.

    Args:
        directory: Just-staged posting folder, never a glob of legacy artifacts.
        settings: Current Single settings when omitted.

    Returns:
        The ledger insertion or idempotent result.
    """
    from jobagent import db
    from jobagent.config import get_settings
    from jobagent.execution.context import current
    from jobagent.tools import matching
    if current() is not None:
        raise ContextError('A managed JD must wait for coordinator acceptance')
    settings = settings or get_settings()
    directory = Path(directory)
    from jobagent.execution import artifacts as A
    try:
        if not A._root(directory).is_relative_to(A._root(settings.outputs_dir)):
            raise ContextError('Single accepted source is outside canonical outputs')
    except A.ArtifactError as exc:
        raise ContextError(str(exc)) from exc
    raw = _local_sources(directory, ('jd.json', 'jd.source.json', 'jd.txt', MARKER))
    accepted = accepted_observation(raw['jd.json'], raw['jd.source.json'], raw['jd.txt'], raw[MARKER])
    roles = matching.load_roles(settings.data_dir / 'target_roles.yaml')
    conn = db.connect(settings.state_dir / 'jobs.sqlite')
    try:
        ensure_schema(conn)
        job = db.job_for_urls(conn, accepted['source_url'])
        if job is None:
            raise ContextError('Single extraction has no canonical posting')
        return record_accepted(conn, job_id=job['id'], jd_raw=raw['jd.json'], source_raw=raw['jd.source.json'],
            text_raw=raw['jd.txt'], marker_raw=raw[MARKER], source_kind='single', source_ref=str(directory / MARKER),
            source_sha256=_sha(raw[MARKER]), accepted_at=datetime.now(UTC).isoformat(), roles=roles)
    finally:
        conn.close()


def summary(conn, company_id, *, role_id=None, limit=50, source_limit=20) -> dict:
    """Read advisory requirements from each posting's latest accepted observation.

    Args:
        conn: Canonical reader, including a read-only or unmigrated connection.
        company_id: Stable employer ID.
        role_id: Optional recorded role-family filter; None includes unclassified jobs.
        limit: Maximum displayed skills, from one through five hundred.
        source_limit: Maximum displayed posting sources per skill, from one through one hundred.

    Returns:
        Unique posting counts, required/preferred/duty/unspecified support and provenance.

    Raises:
        ContextError: Identifiers or display bounds are invalid.
    """
    if (type(company_id) is not int or company_id < 1 or type(limit) is not int or not 1 <= limit <= 500
            or type(source_limit) is not int or not 1 <= source_limit <= 100
            or (role_id is not None and (not isinstance(role_id, str) or len(role_id) > 256))):
        raise ContextError('Invalid company context filter or display bounds')
    result = {'available': False, 'company_id': company_id, 'role_id': role_id, 'unique_postings': 0,
              'observation_range': None, 'role_families': [], 'skills': [], 'skills_total': 0,
              'candidate_ownership_inferred': False, 'automatic_reranking': False}
    if conn.execute('SELECT 1 FROM sqlite_master WHERE type=\'table\' AND name=?', (_TABLE,)).fetchone() is None:
        result['note'] = 'No accepted company-context evidence has been recorded; legacy outputs are not backfilled.'
        return result
    query = f'''WITH latest AS (SELECT *,ROW_NUMBER() OVER(PARTITION BY job_id ORDER BY observed_at DESC,id DESC) AS choice
        FROM {_TABLE}) SELECT * FROM latest WHERE choice=1 AND company_id=?'''
    args = [company_id]
    if role_id is not None:
        query += ' AND role_id=?'
        args.append(role_id)
    rows = [dict(row) for row in conn.execute(query + ' ORDER BY job_id', args)]
    result['available'], result['unique_postings'] = bool(rows), len(rows)
    if not rows:
        result['note'] = 'No accepted postings match this company and role; cached or private JDs do not establish evidence.'
        return result
    result['observation_range'] = {'first': min(row['observed_at'] for row in rows), 'last': max(row['observed_at'] for row in rows)}
    families, skills = {}, {}
    for row in rows:
        families[row['role_id']] = families.get(row['role_id'], 0) + 1
        for item in json.loads(row['skills_json']):
            skill = skills.setdefault(item['key'], {'skill': item['skill'], 'posting_count': 0, 'required_count': 0,
                'preferred_count': 0, 'duty_count': 0, 'unspecified_count': 0, 'sources': []})
            skill['posting_count'] += 1
            for kind in item['kinds']:
                skill[kind + '_count'] += 1
            if len(skill['sources']) < source_limit:
                skill['sources'].append({'job_id': row['job_id'], 'source_url': row['source_url'], 'observed_at': row['observed_at'],
                    'accepted_at': row['accepted_at'], 'role_id': row['role_id'], 'role_source': row['role_source'],
                    'jd_sha256': row['jd_sha256'], 'source_ref': row['source_ref'], 'source_sha256': row['source_sha256'],
                    'kinds': item['kinds'], 'evidence': item['evidence']})
    result['role_families'] = [{'role_id': rid, 'unique_postings': count} for rid, count in sorted(families.items(), key=lambda pair: pair[0] or '')]
    ordered = sorted(skills.values(), key=lambda skill: (-skill['posting_count'], skill['skill'].casefold()))
    result['skills_total'], result['skills'] = len(ordered), ordered[:limit]
    for skill in result['skills']:
        skill['sources_truncated'] = skill['posting_count'] > len(skill['sources'])
    result['truncated'] = len(ordered) > limit
    return result
