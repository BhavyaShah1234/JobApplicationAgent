"""Sign-in ended inside the requested posting's own application: it may be filled, without claiming an authenticated account.

Some portals (Oracle) confirm an emailed code and drop the candidate straight into the application. The account agent has no authority
to press anything there, so it stops; nothing proves a signed-in account, and no verification mail may be consumed on that basis. This
module answers only "is the open page that application form?", from the address and the form's own structure.
"""
import re
from urllib.parse import urlsplit

from jobagent.tools import guest_application

# A posting's namespace ".../job/<id>", and the application routes below it, inside which an application moves between its own steps.
_PREFIX = r"^(?P<posting>(?:/[^/]+)*?/job/[A-Za-z0-9_-]*\d[A-Za-z0-9_-]*)"
_APPLICATION = re.compile(_PREFIX + r"/apply(?:/|$)")
_POSTING = re.compile(_PREFIX + r"(?:/|$)")


def _posting(url, shape=_APPLICATION) -> tuple | None:
    try:
        parts = urlsplit(url)
        found = shape.match(parts.path)
        if parts.scheme != "https" or not parts.hostname or parts.username or parts.password or not found:
            return None
        return parts.hostname, parts.port or 443, found["posting"]
    except (ValueError, TypeError, AttributeError):
        return None


def same_application(requested: str, current: str, posting: str | None = None) -> bool:
    """Both addresses are application routes of one posting on one origin. ``posting`` is the authoritative address of the job that
    was asked for (its description page or any route of it): when known, both must lie under it, so a redirect to another job before
    the sign-in cannot bind that job to itself. An address that names no job (a careers root) binds nothing."""
    wanted = _posting(requested)
    if wanted is None or wanted != _posting(current):
        return False
    return not posting or _posting(posting, _POSTING) == wanted


def open_application(page, requested: str, posting: str | None = None) -> tuple[bool, str]:
    """(open, reason), judged freshly: the requested posting's application, with one form owning name, email and a document slot."""
    if not same_application(requested, page.url, posting):
        return False, "the open page is not an application route of the requested posting"
    found, why = guest_application.application_evidence(page, require_document=True)
    if found and not same_application(requested, page.url, posting):
        return False, "the page left the requested application while it was read"
    return found, why
