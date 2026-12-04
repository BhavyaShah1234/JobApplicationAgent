"""Bind the REST backend an Oracle Candidate Experience page itself declares, in the very document that is open.

The application document names its backend in its one ``<base>`` element (``data-apibaseurl``): another origin for a vanity site, or
its own origin in the default layout, which leaves the service host and site address empty. That declaration,
read from the live document and tied to the requested posting, is the only authority used here: no host list, no address seen in
network traffic, no saved copy of a page. It reads the DOM and nothing else. It says which origin the page declares; it proves nothing
about any request, response or account.
"""
import re
from urllib.parse import urlsplit

from jobagent.tools import application_handoff

_DECLARED = ("data-apibaseurl", "data-fahosturl", "data-vanitybaseurl")
_SUFFIX = re.compile(r"(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+oraclecloud\.com")
_READ = r"""() => {
  const bases = [...Document.prototype.querySelectorAll.call(document, 'base')];
  const head = Object.getOwnPropertyDescriptor(Document.prototype, 'head').get.call(document);
  const parent = Object.getOwnPropertyDescriptor(Node.prototype, 'parentElement').get;
  const attr = (e, n) => Element.prototype.getAttribute.call(e, n);
  return {url: location.href, count: bases.length, bases: bases.map(b => ({
    direct: !!head && parent.call(b) === head, href: attr(b, 'href'),
    resolved: b instanceof HTMLBaseElement ? Object.getOwnPropertyDescriptor(HTMLBaseElement.prototype, 'href').get.call(b) : null,
    api: attr(b, 'data-apibaseurl'), fa: attr(b, 'data-fahosturl'), vanity: attr(b, 'data-vanitybaseurl')}))};
}"""
_SAME = r"""([owner, base]) => {
  const bases = [...Document.prototype.querySelectorAll.call(document, 'base')];
  return owner === document && bases.length === 1 && bases[0] === base && base.isConnected;
}"""


class Error(ValueError):
    """A backend declaration is present but cannot be bound: nothing may be recognised from it."""


def _origin(value, what: str) -> str:
    """The canonical origin of a pure https origin string (default port written without a number)."""
    if not isinstance(value, str) or not value or re.search(r"[\s\\?#\x00-\x1f]", value):
        raise Error(f"the declared {what} is not a pure https origin")
    try:
        parts = urlsplit(value)
        host, port = parts.hostname or "", parts.port
    except ValueError:
        raise Error(f"the declared {what} is not a pure https origin")
    written = host if port is None else f"{host}:{port}"
    if (parts.scheme != "https" or not host or parts.username is not None or parts.password is not None or
            parts.netloc.lower() != written or parts.path not in ("", "/")):
        raise Error(f"the declared {what} is not a pure https origin")
    return f"https://{host}" if port in (None, 443) else f"https://{host}:{port}"


def _page_origin(url: str) -> str:
    parts = urlsplit(url)
    return _origin(f"{parts.scheme}://{parts.netloc}", "page address")


def _judge(found: dict, frame_url: str, posting: str) -> str | None:
    """The declared backend origin of one reading; None when nothing is declared; Error for anything unclear."""
    bases = found["bases"]
    if not any(b[name] is not None for b in bases for name in ("api", "fa", "vanity")):
        return None
    if found["count"] != 1 or not bases[0]["direct"]:
        raise Error("the declaration is not the one BASE element of the document head")
    base = bases[0]
    if found["url"] != frame_url or not application_handoff.same_application(frame_url, frame_url, posting):
        raise Error("the open document is not an application route of the requested posting")
    api = _origin(base["api"], "API base")
    if not _SUFFIX.fullmatch(api[len("https://"):].split(":")[0]):
        raise Error("the declared API base is not an Oracle Cloud tenant")
    page = _page_origin(frame_url)
    if _page_origin(posting) != page:
        raise Error("the requested posting is not on the origin of this application")
    if base["fa"] == "" and base["vanity"] == "":
        # The default layout leaves both explicitly empty: only where the declared API is this very application's own origin.
        if api != page:
            raise Error("the service host and site address are empty although the API base is another origin")
    else:
        if _origin(base["fa"], "service host") != api:
            raise Error("the declared API base and service host differ")
        if _origin(base["vanity"], "site address") != page:
            raise Error("the declared site address is not the origin of this application")
    href = base["href"]
    if (not href or re.search(r"[\s\\?#\x00-\x1f]|\.\.|(?i:%2e|%2f|%5c)", href) or
            not (href.startswith("/") and not href.startswith("//") or href.startswith("https://"))):
        raise Error("the BASE address is not a plain path of this site")
    resolved = urlsplit(base["resolved"] or "")
    space = resolved.path.rstrip("/")
    if (_page_origin(base["resolved"] or "") != page or not space or
            any(not (path == space or path.startswith(space + "/")) for path in (urlsplit(frame_url).path, urlsplit(posting).path))):
        raise Error("the BASE address is not the namespace of the requested posting")
    return api


class Binding:
    """The backend origin one live document declared. ``valid()`` is checked afresh each time; ``close()`` ends it."""

    def __init__(self, frame, posting: str, origin: str, reading: dict, owner, base):
        self.origin = origin
        self._frame, self._posting, self._reading, self._owner, self._base = frame, posting, reading, owner, base
        self._closed = False

    def valid(self) -> bool:
        """The same frame, document, address and BASE element, with an unchanged and still bindable declaration."""
        if self._closed:
            return False
        try:
            if not self._frame.evaluate(_SAME, [self._owner, self._base]):
                return False
            now = self._frame.evaluate(_READ)
            return now == self._reading and _judge(now, self._frame.url, self._posting) == self.origin
        except Exception:                      # detached, navigated, unreadable or no longer bindable
            return False

    def close(self) -> None:
        """Release the held handles; the binding is never valid again."""
        if self._closed:
            return
        self._closed = True
        for handle in (self._base, self._owner):
            try:
                handle.dispose()
            except Exception:
                pass


def bind(frame, posting: str) -> Binding | None:
    """Bind the backend declared by ``frame``'s current document for ``posting``.

    Returns None only when the document declares none. Raises Error when a declaration is present but malformed, conflicting, not
    tied to the posting, or changed while it was bound.
    """
    try:
        reading = frame.evaluate(_READ)
    except Exception as exc:
        raise Error(f"the document could not be read ({type(exc).__name__})")
    origin = _judge(reading, frame.url, posting)
    if origin is None:
        return None
    owner = base = None
    try:
        owner = frame.evaluate_handle("() => document")
        base = frame.evaluate_handle("() => Document.prototype.querySelectorAll.call(document, 'base')[0]")
    except Exception as exc:
        if owner is not None:
            owner.dispose()
        raise Error(f"the document changed while it was bound ({type(exc).__name__})")
    binding = Binding(frame, posting, origin, reading, owner, base)
    if not binding.valid():
        binding.close()
        raise Error("the declaration changed while it was bound")
    return binding
