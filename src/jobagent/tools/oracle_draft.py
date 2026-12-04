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
        value = {}
        for key, item in items:
            if key in value:
                raise ValueError('duplicate key')
            value[key] = item
        return value

    def constant(_):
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
