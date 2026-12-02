"""Recognise an address that is, or may be, a posting already filled or sent, for the queue: adding, hand requeue, discovery and the
runner's claim all ask here. Reading only: nothing here writes to or upgrades the database."""

import re
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from jobagent.tools.jobqueue import MAYBE_TRACKING, canonical_url

# an application in one of these states was sent, may have been, or is approved for sending
SENT_STATES = ("approved", "submission_in_progress", "submission_unknown", "submitted", "confirmed")


def url_key(url: str) -> str:
    """The identity of a pasted address: the canonical URL, keeping a fragment that is really a route (`#/job/12`)."""
    fragment = urlsplit(url.strip()).fragment
    return canonical_url(url) + (f"#{fragment}" if "/" in fragment else "")


class Earlier:
    """The postings that were or may have been sent, or are filled, each with every address it is stored under. Used to hold back an
    address that may be one of them: `canonical_url` keeps a numbered `ref` / `source` / `src` / `referrer` because some sites number
    postings that way, so for a posting stored WITHOUT that parameter a new address carrying it is ambiguous."""

    def __init__(self, conn):
        marks = ",".join("?" * (len(SENT_STATES) + 1))
        by_url = {r[1]: r[0] for r in conn.execute("SELECT id, url FROM jobs WHERE url IN (SELECT url FROM applications) "
                                                   "OR id IN (SELECT job_id FROM applications) OR status IN ('applied', 'already_applied', 'filled')")}
        groups: dict = {}
        for jid, url in conn.execute(f"SELECT job_id, url FROM applications WHERE state IN ({marks})", (*SENT_STATES, "filled")):
            key = jid if jid is not None else by_url.get(url, url)
            groups.setdefault(key, set()).add(url)
        for r in conn.execute("SELECT id FROM jobs WHERE status IN ('applied', 'already_applied', 'filled')"):
            groups.setdefault(r[0], set())
        linked: dict[str, set[str]] = {}
        for alias, canonical in conn.execute("SELECT alias, canonical FROM url_aliases"):
            linked.setdefault(alias, set()).add(canonical)
            linked.setdefault(canonical, set()).add(alias)
        self.aliases = linked
        stored: dict = {jid: {url} for url, jid in by_url.items() if jid in groups}
        for jid, url in conn.execute("SELECT job_id, url FROM applications WHERE job_id IS NOT NULL"):
            if jid in groups:
                stored.setdefault(jid, set()).add(url)
        self.groups = []                                        # (job id or None, numbered-capable parameters stored, address keys)
        for key, urls in groups.items():
            urls = urls | stored.get(key, set())
            urls = _linked(linked, urls)
            web = [u for u in urls if u.lower().startswith(("http://", "https://"))]
            carried = {k.lower() for u in web for k, _ in _query(u) if MAYBE_TRACKING.match(k)}
            self.groups.append((key if isinstance(key, int) else None, carried, {url_key(u) for u in web}))

    def match(self, url: str, own: int | None = None) -> str:
        """Why `url` may be an earlier filled or sent posting other than job `own`, or "". Only numbered `ref` / `source` / `src` /
        `referrer` parameters that the earlier posting is not stored with are set aside; every other part must be the same."""
        try:
            numbered = {k.lower() for k, v in _query(url) if MAYBE_TRACKING.match(k) and re.search(r"\d", v)}
            for jid, carried, keys in self.groups:
                if jid is not None and jid == own:
                    continue
                drop = numbered - carried
                if url_key(_without(url, drop)) in keys:
                    which = f" (job {jid})" if jid is not None else ""
                    how = (f"the addresses differ only by a numbered {', '.join(sorted(drop))} parameter, so they may be the same posting"
                           if drop and url_key(url) not in keys else "it is stored under this address")
                    return f"an earlier posting{which} is filled or may have been sent, and {how}; not queued"
        except ValueError:                                      # an unreadable stored address matches nothing
            return ""
        return ""

    def match_job(self, jid: int, url: str) -> str:
        """`match` for the `jobs` row `jid`, under its address and every address recorded as the same one."""
        for address in sorted(_linked(self.aliases, {url})):
            if why := self.match(address, own=jid):
                return why
        return ""


def _query(url: str) -> list[tuple[str, str]]:
    return parse_qsl(urlsplit(url.strip()).query, keep_blank_values=True)


def _without(url: str, names: set[str]) -> str:
    """`url` without the query parameters called one of `names` (lower case)."""
    if not names:
        return url
    p = urlsplit(url.strip())
    return urlunsplit((p.scheme, p.netloc, p.path, urlencode([(k, v) for k, v in _query(url) if k.lower() not in names]), p.fragment))


def _linked(aliases: dict[str, set[str]], urls) -> set[str]:
    """`urls` and every address recorded as an alias of one of them, in either direction."""
    frontier, seen = {u for u in urls if u}, set()
    while frontier:
        u = frontier.pop()
        seen.add(u)
        frontier |= aliases.get(u, set()) - seen
    return seen
