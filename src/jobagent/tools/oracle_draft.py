"""Decode an already-observed Oracle application draft in memory; never fetch or store one.

The public Candidate Experience serializer base64-encodes JSON through UTF-16
code units (CESU-8 for astral characters). This is not compression. The caller
must bind the actual request/response to its application before using this
helper. Decoding grants no verification, persistence or submission authority.
The undefined-value sentinel is preserved and must be treated as unknown by
comparisons. Never log the returned candidate/application data.
"""
import base64
import binascii
import json
import re
from urllib.parse import urlsplit

MAX_DECODED_BYTES = 2 * 1024 * 1024
UNDEFINED = 'draft-json-undefined'


class DraftError(ValueError):
    """An unreadable draft; its message contains only a fixed diagnostic code."""


def decode_content(content: str) -> dict:
    """Decode one bounded, canonical base64/CESU-8 JSON draft, without I/O.

    Args:
        content: The Content string from this application's observed draft.

    Returns:
        Its candidate, application and removedProfileItemsMap dictionaries.
        Undefined markers remain literal strings, not verified source values.

    Raises:
        DraftError: A fixed code for invalid encoding, size, JSON or structure.
    """
    if not isinstance(content, str) or not content:
        raise DraftError('content_type')
    if len(content) > ((MAX_DECODED_BYTES + 2) // 3) * 4:
        raise DraftError('content_too_large')
    if len(content) % 4 or not re.fullmatch(r'[A-Za-z0-9+/]*={0,2}', content):
        raise DraftError('content_base64')
    try:
        raw = base64.b64decode(content, validate=True)
    except (ValueError, binascii.Error):
        raw = None
    if raw is None:
        raise DraftError('content_base64')
    if len(raw) > MAX_DECODED_BYTES:
        raise DraftError('content_too_large')
    if base64.b64encode(raw).decode('ascii') != content:
        raise DraftError('content_base64')
    try:
        text = raw.decode('utf-8', 'surrogatepass').encode('utf-16', 'surrogatepass').decode('utf-16')
    except UnicodeError:
        text = None
    if text is None:
        raise DraftError('content_unicode')

    def pairs(items):
        """Build a JSON object while rejecting repeated keys rather than keeping the last value."""
        value = {}
        for key, item in items:
            if key in value:
                raise ValueError('duplicate key')
            value[key] = item
        return value

    def constant(_):
        """Reject non-JSON numeric constants such as NaN and Infinity."""
        raise ValueError('non-JSON constant')

    invalid_json = False
    try:
        obj = json.loads(text, object_pairs_hook=pairs, parse_constant=constant)
    except (ValueError, RecursionError):
        invalid_json = True
    if invalid_json:
        # Raise outside the handler: JSONDecodeError.doc must not be retained
        # through this diagnostic's exception context.
        raise DraftError('content_json')
    expected = {'candidate', 'application', 'removedProfileItemsMap'}
    if not isinstance(obj, dict) or set(obj) != expected or any(not isinstance(obj[key], dict) for key in expected):
        raise DraftError('content_shape')
    return obj


# The root keys and JSON types of the application draft PATCH as captured. An unset key is dropped by the portal's serialiser, so a
# request with another key set (more or fewer) has not been captured and is not recognised.
_TEXT_KEYS = ('ApplyMode', 'AreaCode', 'Content', 'ContentLanguage', 'CountryCode', 'DraftSource', 'EmailAddress', 'PhoneNumber',
              'PreferredChannel', 'RequisitionNumber', 'SiteNumber')
_NULLABLE_INTS = ('SubmissionId', 'FlowId', 'StepActionUsageId')
CAPTURED_KEYS = frozenset((*_TEXT_KEYS, *_NULLABLE_INTS, 'LegalDescriptionVersionId'))
DRAFT_PATH = re.compile(r'/hcmRestApi/resources/(?:latest|\d{1,3}(?:\.\d{1,3}){1,4})/recruitingCEJobApplicationDrafts/([A-Za-z0-9_-]{1,200})')


def read_draft_request(url, method, resource_type, post_data, *, origin: str, posting_id: str) -> dict | None:
    """The shape and identity of one application-draft PATCH of this posting on this backend origin, else None. Pure.

    Only identity values and a count are returned; the content is decoded in memory and dropped. Recognising the request says
    nothing about whether the server accepted it or what it stored.

    Args:
        url: Observed request URL.
        method: Observed HTTP method.
        resource_type: Browser request resource type.
        post_data: Observed JSON request body; never retained or logged here.
        origin: Exact backend origin bound by the caller.
        posting_id: Job identifier of the caller's pinned posting.

    Returns:
        Draft identity and education count, or None for an unrecognised request.
    """
    try:
        parts = urlsplit(url)
        found = DRAFT_PATH.fullmatch(parts.path)
        if (not found or method != 'PATCH' or resource_type not in ('fetch', 'xhr') or '?' in url or '#' in url or
                parts.username is not None or parts.password is not None or f'{parts.scheme}://{parts.netloc}' != origin):
            return None

        def pairs(items):
            """Reject duplicate request-object keys before checking its exact captured shape."""
            value = dict(items)
            if len(value) != len(items):
                raise ValueError('duplicate key')
            return value
        body = json.loads(post_data, object_pairs_hook=pairs)
        if not isinstance(body, dict) or set(body) != CAPTURED_KEYS:
            return None
        if (any(type(body[k]) is not str for k in _TEXT_KEYS) or type(body['LegalDescriptionVersionId']) is not int or
                any(body[k] is not None and type(body[k]) is not int for k in _NULLABLE_INTS)):
            return None
        if not posting_id or body['RequisitionNumber'] != posting_id or not body['SiteNumber']:
            return None
        education = decode_content(body['Content'])['candidate'].get('education')
        if not isinstance(education, list):
            return None
        return {'item': found[1], 'site': body['SiteNumber'], 'submission': body['SubmissionId'], 'flow': body['FlowId'],
                'education_count': len(education)}
    except Exception:
        return None
