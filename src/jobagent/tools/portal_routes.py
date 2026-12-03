"""Credential boundaries between employer portals and separate social accounts."""
from urllib.parse import urlsplit


def shared_credential_refusal(url: str) -> str | None:
    """LinkedIn needs its own account flow, never an employer's shared password."""
    host = (urlsplit(url).hostname or '').lower()
    if host == 'linkedin.com' or host.endswith('.linkedin.com'):
        return ('LinkedIn sign-in is outside the employer-account flow; no shared portal credential was entered. '
                'Return to the employer application.')
    return None
