"""Read Oracle Candidate Experience's answer to an EDUCATION validation call. Pure: it sees three values and nothing else.

In validation mode (request header ``Ora-Irc-Validation-Mode: Y``) the education endpoint answers a passing check with status 400 and a
fixed marker as its body; the portal's own script treats that as success. It means the entry passed validation. It does not mean that
anything was created, updated or stored.

The caller must already have bound the request (its origin, endpoint, method, phase and source) and must pass the header value, status
and body of that same request and its own response. This compares more strictly than the portal's script, which accepts any body that
merely contains the marker: here the body must be the marker and nothing else.
"""

EDUCATION_MARKER = "IRC-Education Validation Successful (IRC--1)"
PASSED, REJECTED, UNKNOWN = "validation_passed", "rejected", "unknown"


def classify_education(mode, status, text) -> str:
    """``validation_passed`` only for mode exactly "Y", status exactly 400 and a body exactly equal to the marker.

    ``rejected``: a validation call answered 400 with any other readable text (blank, another message or language, the marker with
    anything added). ``unknown``: no or another mode, any other status, or a body that could not be read as text.
    """
    if mode != "Y" or type(status) is not int or status != 400 or not isinstance(text, str):
        return UNKNOWN
    return PASSED if text == EDUCATION_MARKER else REJECTED


EXPERIENCE_MARKER = "IRC-PreviousExp Validation Successful (IRC--1)"


def classify_experience(mode, status, text) -> str:
    """An Experience validation reply, under the same strict mode/status/body contract as education. Never storage proof."""
    if mode != "Y" or type(status) is not int or status != 400 or not isinstance(text, str):
        return UNKNOWN
    return PASSED if text == EXPERIENCE_MARKER else REJECTED


SKILL_MARKER = "IRC-Skill Validation Successful (IRC--1)"


def classify_skill(mode, status, text) -> str:
    """A skill validation reply, bound by the caller to its own completed request. Never storage proof."""
    if mode != "Y" or type(status) is not int or status != 400 or not isinstance(text, str):
        return UNKNOWN
    return PASSED if text == SKILL_MARKER else REJECTED
